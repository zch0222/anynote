"""检索层评测运行器：以各身份执行知识工具，统计前十召回率与权限泄漏，不调用对话模型。

用法（在 compose 网络内、索引已包含种子数据后执行）::

    python -m evals.run_retrieval --seed evals/output/seed.json --dataset evals/datasets/retrieval_v2.jsonl --report evals/output/report.json

@author 称霸幼儿园
"""

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

import httpx

from clients.file import FileClient
from clients.knowledge import KnowledgeClient
from clients.model_provider import ModelProviderClient
from core.config import HarnessRuntimeSettings, IndexerRuntimeSettings, get_settings
from evals.metrics import CaseResult, summarize
from evals.seed import login
from harness.action.plane import ActionPlane, FatalActionError
from harness.action.registry import ToolRegistry
from harness.models import AgentDefinition, RunContext, RunRequest, RunScope, ToolCall
from indexing.es_store import build_es_client
from models.catalog import ModelCatalogSnapshot
from models.openai_compatible import OpenAICompatibleAdapter
from retrieval.index_reader import KnowledgeIndexReader
from retrieval.search import HybridSearcher
from retrieval.session import RetrievalSessionStore
from retrieval.settings import RetrievalSettings
from tools.knowledge import KNOWLEDGE_TOOL_NAMES, register_knowledge_tools
from tools.knowledge.common import KnowledgeToolContext

TOP_K = 10


def override_retrieval(snapshot: ModelCatalogSnapshot, overrides: dict[str, Any]) -> ModelCatalogSnapshot:
    """把检索参数覆盖经字段与取值校验合入快照副本。

    :param snapshot: 模型目录快照
    :param overrides: 检索参数覆盖；键必须是 RetrievalSettings 的字段名，拼错、驼峰或越界抛错
    :return: 合入覆盖后的快照副本
    """
    unknown = sorted(key for key in overrides if key not in RetrievalSettings.model_fields)
    if unknown:
        raise ValueError(f"未知的检索参数：{', '.join(unknown)}")
    retrieval = RetrievalSettings.model_validate({**snapshot.retrieval.model_dump(), **overrides})
    return snapshot.model_copy(update={"retrieval": retrieval})


def _resolve_ref(key: str, refs: dict[str, str]) -> str:
    """将语料键解析为实际实体引用，已是规范引用时原样返回。

    :param key: 语料键或规范实体引用
    :param refs: 语料键到实体引用的映射
    :return: 实际实体引用
    """
    return refs.get(key, key)


def resolve_case(case: dict[str, Any], seed: dict[str, Any]) -> tuple[RunScope | None, dict[str, Any]]:
    """把用例里的语料键换成实际的知识库 id 与实体引用。

    :param case: 数据集中的一题
    :param seed: 种子文件内容
    :return: （运行范围, 工具参数）
    """
    kb_ids = seed["kbIds"]
    refs = seed.get("refs", {})
    scope = None
    if case.get("scope"):
        scope = RunScope(
            knowledgeBaseIds=[kb_ids[key] for key in case["scope"].get("knowledgeBaseIds", [])],
            refs=[_resolve_ref(key, refs) for key in case["scope"].get("refs", [])],
        )
    tool = case["tool"]
    if tool == "kb_search":
        arguments: dict[str, Any] = {"query": case["input"], "limit": TOP_K}
        extra = dict(case.get("arguments") or {})
        arguments.update(extra)
    else:
        arguments = dict(case.get("arguments") or {})
    if "kb_ids" in arguments:
        arguments["kb_ids"] = [kb_ids[key] if isinstance(key, str) else key for key in arguments["kb_ids"]]
    if "kb_id" in arguments and isinstance(arguments["kb_id"], str):
        arguments["kb_id"] = kb_ids[arguments["kb_id"]]
    if "ref" in arguments and isinstance(arguments["ref"], str):
        resolved = _resolve_ref(arguments["ref"], refs)
        base_ref, _, subtype = resolved.partition("#")
        arguments["ref"] = base_ref
        if subtype and "subtype" not in arguments:
            arguments["subtype"] = subtype
    return scope, arguments


def _row_item_key(row: dict[str, Any]) -> str | None:
    """从单条工具结果中提取规范条目键。

    :param row: 结果行字典
    :return: ref 或 ref#subtype，缺少引用时返回 None
    """
    ref = row.get("ref")
    if not ref and row.get("kbId") is not None:
        ref = f"kb:{row['kbId']}"
    if not ref:
        return None
    subtype = row.get("subtype")
    return f"{ref}#{subtype}" if subtype else str(ref)


def returned_keys(payload: dict[str, Any], tool: str, ref_to_key: dict[str, str]) -> list[str]:
    """把工具结果里的实体引用映射回语料键，非语料实体保留原引用。

    :param payload: 工具返回的 JSON
    :param tool: 工具名
    :param ref_to_key: 引用到语料键的映射
    :return: 按排名的语料键
    """
    if tool in ("kb_search", "kb_grep"):
        rows = payload.get("results") or []
    elif tool == "kb_query":
        rows = payload.get("rows") or []
    elif tool == "kb_outline":
        rows = payload.get("nodes") or []
    elif tool == "kb_related":
        rows = payload.get("related") or []
    elif tool == "kb_list":
        rows = payload.get("knowledgeBases") or []
    elif tool == "kb_read":
        item_key = _row_item_key(payload)
        return [ref_to_key.get(item_key, item_key)] if item_key else []
    else:
        rows = payload.get("rows") or payload.get("results") or []
    mapped: list[str] = []
    for row in rows:
        item_key = _row_item_key(row)
        if not item_key:
            continue
        if item_key in ref_to_key:
            mapped.append(ref_to_key[item_key])
        else:
            base_ref = item_key.split("#", 1)[0]
            mapped.append(ref_to_key.get(base_ref, item_key))
    return mapped


async def run(
    seed_path: Path,
    dataset_path: Path,
    gateway: str,
    include_semantic: bool = False,
    *,
    retrieval_overrides: dict[str, Any] | None = None,
    only_ids: set[str] | None = None,
) -> dict[str, Any]:
    """执行全部检索层用例并汇总。

    :param seed_path: 种子文件
    :param dataset_path: 数据集文件
    :param gateway: 网关地址（用于以评测身份登录）
    :param include_semantic: 是否执行标记为 semanticRequired 的用例
    :param retrieval_overrides: 可选检索参数覆盖，只在本次进程内的快照副本上生效，供消融实验使用
    :param only_ids: 可选限定执行的用例 ID 集合
    :return: 汇总报告与逐题结果
    """
    settings = get_settings()
    seed = json.loads(seed_path.read_text(encoding="utf-8"))
    cases = [json.loads(line) for line in dataset_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    ref_to_key = {ref: key for key, ref in seed["refs"].items()}
    snapshot = await ModelProviderClient(settings).snapshot()
    if retrieval_overrides:
        snapshot = override_retrieval(snapshot, retrieval_overrides)
    es = build_es_client(settings, IndexerRuntimeSettings())
    store = RetrievalSessionStore(KnowledgeClient(settings), KnowledgeIndexReader(es))
    registry = ToolRegistry()
    register_knowledge_tools(
        registry,
        KnowledgeToolContext(
            store=store,
            searcher=HybridSearcher(OpenAICompatibleAdapter()),
            file_client=FileClient(settings),
        ),
    )
    plane = ActionPlane(registry)
    agent = AgentDefinition(
        name="retrieval-eval",
        version="2",
        goal="检索层评测",
        instructions="",
        tools=list(KNOWLEDGE_TOOL_NAMES),
    )
    tokens: dict[str, str] = {}
    results: list[CaseResult] = []
    skipped_semantic: list[str] = []
    try:
        async with httpx.AsyncClient(base_url=gateway, timeout=30.0) as client:
            for persona, account in seed["personas"].items():
                tokens[persona] = await login(client, account["username"], account["password"])
        for case in cases:
            if case.get("semanticRequired") and not include_semantic:
                skipped_semantic.append(case["id"])
                continue
            if only_ids and case["id"] not in only_ids:
                continue
            scope, arguments = resolve_case(case, seed)
            run_id = f"eval-{case['id']}"
            context = RunContext(
                request=RunRequest(runId=run_id, input=case.get("input") or case["id"], scope=scope),
                agent=agent,
                runtime=HarnessRuntimeSettings(),
                model_snapshot=snapshot,
                access_token=tokens[case["persona"]],
            )
            result = CaseResult(
                case_id=case["id"],
                scenario=case["scenario"],
                returned=[],
                expected=case.get("expected", []),
                forbidden=case.get("forbidden", []),
                expected_count=case.get("expectedCount"),
                semantic_required=bool(case.get("semanticRequired", False)),
            )
            try:
                action = await plane.execute(context, ToolCall(call_id=run_id, name=case["tool"], arguments=arguments))
                if action.error_category is not None:
                    result.error = f"{action.error_category.value}: {action.content}"
                else:
                    payload = json.loads(action.content)
                    result.returned = returned_keys(payload, case["tool"], ref_to_key)
                    result.count = payload.get("count")
            except FatalActionError as error:
                result.error = error.category
            finally:
                store.release(run_id)
            results.append(result)
    finally:
        await es.close()
    report = summarize(results, TOP_K)
    report["semanticChannelEvaluated"] = include_semantic
    report["skippedSemanticCases"] = skipped_semantic
    report["details"] = [result.__dict__ for result in results]
    return report


def main() -> None:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="检索层评测运行器")
    parser.add_argument("--seed", default="evals/output/seed.json")
    parser.add_argument("--dataset", default="evals/datasets/retrieval_v2.jsonl")
    parser.add_argument("--gateway", default="http://anynote-gateway:8080")
    parser.add_argument("--report", default="evals/output/report.json")
    parser.add_argument("--include-semantic", action="store_true", help="包含需要语义通道的用例")
    args = parser.parse_args()
    report = asyncio.run(run(Path(args.seed), Path(args.dataset), args.gateway, include_semantic=args.include_semantic))
    Path(args.report).parent.mkdir(parents=True, exist_ok=True)
    Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "details"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
