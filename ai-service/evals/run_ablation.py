"""消融实验运行器：对可真实调节的检索参数与索引参数逐项取值，记录检索层指标并给出默认值建议。

三种子命令（索引已包含种子数据后执行；query 可在宿主机运行，index 与 ocr 需在带 OCR 依赖的 indexer 镜像内运行）::

    python -m evals.run_ablation query --seed <seed.json> --dataset <retrieval_v2.jsonl> --report <report.json>
    python -m evals.run_ablation index --seed <seed.json> --dataset <dataset.jsonl> --variant chunk-size-chars=300
    python -m evals.run_ablation ocr --seed <seed.json> --dataset <retrieval_v2.jsonl> --variant ocr-render-scale=1.5 --only a,b,c

- query：每次只改一个查询期参数，其余保持默认，直接在真实索引上执行检索数据集，并与默认值对比给出建议
- index：按给定的片段长度在隔离索引里重建评测语料所在的知识库，再执行检索数据集；结束后删除隔离索引并断言主别名不变
- ocr：按给定的 OCR 渲染倍率同上，并记录每份 PDF 的 OCR 耗时、识别文本与原文的相似度和子进程峰值内存

不调用对话模型，Embedding 在隔离重建中显式停用；隔离重建不回写资料的索引状态。

@author 称霸幼儿园
"""

import argparse
import asyncio
import difflib
import json
import re
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import indexing.es_store as es_store_module
import retrieval.index_reader as index_reader_module
from core.config import IndexerRuntimeSettings, RuntimeConfigStore, RuntimeSettings, Settings, get_settings
from evals import run_retrieval
from evals.seed import load_corpus
from evals.verify_indexing import EmbeddingDisabledProbeCatalog, cleanup_prefix_indices
from indexing.es_store import build_es_client
from indexing.models import ALL_ENTITY_TYPES
from worker import build_pipeline

# 查询期参数网格：参数名 -> 取值；每个取值单独与默认值比较
QUERY_GRID: dict[str, list[Any]] = {
    "rrf_k": [20, 60, 200],
    "neighbor_window": [0, 1, 2],
    "keyword_lexical_weight": [1.0, 1.5, 2.5],
    "item_weight": [0.4, 0.8, 1.2],
    "max_chunks_per_entity": [1, 3, 5],
}
CURRENT_DEFAULTS: dict[str, Any] = {
    "rrf_k": 60,
    "neighbor_window": 1,
    "keyword_lexical_weight": 1.5,
    "item_weight": 0.8,
    "max_chunks_per_entity": 3,
    "chunk_size_chars": 600,
    "ocr_render_scale": 2.0,
}
# 建议改默认值的门槛：召回率提升至少 5 个百分点，且没有任何一题退化、没有泄漏
MIN_GAIN = 0.05
# OCR 渲染倍率并列判定：识别相似度与最佳值相差不超过 1 个百分点
SIMILARITY_TOLERANCE = 0.01
# 本机实测 OCR 子进程虚拟地址空间峰值约 5.15GiB，保留余量后使用 6GiB 上限
OCR_MEMORY_MB = 6144
INDEX_ALIASES = ("ITEM_ALIAS", "CHUNK_ALIAS", "META_INDEX")


def parse_variant(text: str) -> tuple[str, Any]:
    """解析 key=value 形式的单个取值，值按 JSON 解析。

    :param text: 形如 chunk-size-chars=300 的文本
    :return: （下划线形式的参数名, 取值）
    """
    key, separator, value = text.partition("=")
    if not separator or not key.strip() or not value.strip():
        raise ValueError(f"取值须写成 key=value：{text}")
    return key.strip().replace("-", "_"), json.loads(value.strip())


def summarize_details(details: list[dict]) -> dict[str, Any]:
    """按逐题结果计算前十召回率、首个期望证据的倒数排名均值与逐题命中。

    只有 expected 非空的题参与召回率与 MRR；返回键先去重再截前十；报错的题记未命中且倒数排名为 0。

    :param details: run_retrieval 报告里的逐题结果
    :return: 指标字典，另含计数题命中 countHits 与报错题 errors
    """
    hits: dict[str, bool] = {}
    count_hits: dict[str, bool] = {}
    errors: list[str] = []
    reciprocal: list[float] = []
    participating = 0
    for item in details:
        expected = item.get("expected") or []
        error = item.get("error")
        if error:
            errors.append(item["case_id"])
        if item.get("expected_count") is not None:
            count_hits[item["case_id"]] = not error and item.get("count") == item.get("expected_count")
        if not expected:
            continue
        participating += 1
        top = list(dict.fromkeys(item.get("returned") or []))[:run_retrieval.TOP_K]
        hit = not error and all(key in top for key in expected)
        hits[item["case_id"]] = hit
        ranks = [top.index(key) + 1 for key in expected if key in top]
        reciprocal.append(1.0 / min(ranks) if ranks and not error else 0.0)
    return {
        "cases": participating,
        "recallAt10": sum(hits.values()) / participating if participating else 0.0,
        "mrr": sum(reciprocal) / participating if participating else 0.0,
        "hits": hits,
        "countHits": count_hits,
        "errors": errors,
    }


def decide_default(name: str, baseline: dict, variant: dict) -> dict:
    """判定某取值是否建议替代现默认值。

    :param name: 参数名
    :param baseline: 默认值下的指标
    :param variant: 该取值下的指标，另含 leaks 与 value
    :return: 是否建议采用、召回率变化、退化的题目与说明
    """
    gain = variant["recallAt10"] - baseline["recallAt10"]
    regressed_hit = {case_id for case_id, hit in baseline.get("hits", {}).items() if hit and not variant.get("hits", {}).get(case_id)}
    regressed_count = {case_id for case_id, hit in baseline.get("countHits", {}).items()
                       if hit and not variant.get("countHits", {}).get(case_id)}
    new_errors = set(variant.get("errors", [])) - set(baseline.get("errors", []))
    regressed = sorted(regressed_hit | regressed_count | new_errors)
    adopt = gain >= MIN_GAIN - 1e-9 and not regressed and variant.get("leaks", 0) == 0
    if adopt:
        reason = "召回率提升达到门槛，且无题目退化与泄漏"
    elif regressed:
        reason = "有题目退化"
    elif gain < MIN_GAIN - 1e-9:
        reason = "召回率提升未达到门槛"
    else:
        reason = "存在泄漏"
    return {"parameter": name, "value": variant.get("value"), "adopt": adopt, "gain": round(gain, 4),
            "regressedCases": regressed, "reason": reason}


def text_similarity(expected: str, actual: str) -> float:
    """去掉全部空白后逐字符比较的相似度；OCR 常丢失词间空格，比较前不保留空白。

    :param expected: 原文
    :param actual: OCR 识别文本
    :return: 0 到 1 的相似度；两边都为空时为 0
    """
    left = re.sub(r"\s+", "", expected)
    right = re.sub(r"\s+", "", actual)
    if not left or not right:
        return 0.0
    return round(difflib.SequenceMatcher(None, left, right).ratio(), 4)


def choose_render_scale(samples: list[dict], current: float) -> dict[str, Any]:
    """挑出可用的最小 OCR 渲染倍率；可用取值视为并列，现默认值也在其中时保持不变。

    可用条件：识别相似度与最佳值相差不超过容差、OCR 题召回不低于最佳值、没有泄漏。

    :param samples: 各倍率的样本，含 value、similarity、recallAt10、leaks
    :param current: 现默认倍率
    :return: 选定倍率、是否变化与依据
    """
    if not samples:
        return {"chosen": None, "changed": False, "reason": "没有样本"}
    clean = [sample for sample in samples if sample.get("leaks", 0) == 0]
    if not clean:
        return {"chosen": None, "changed": False, "reason": "没有满足条件的倍率"}
    best_similarity = max(sample["similarity"] for sample in clean)
    best_recall = max(sample["recallAt10"] for sample in clean)
    qualified = [
        sample for sample in clean
        if sample["similarity"] >= best_similarity - SIMILARITY_TOLERANCE - 1e-9
        and sample["recallAt10"] >= best_recall - 1e-9
    ]
    if not qualified:
        return {"chosen": None, "changed": False, "reason": "没有满足条件的倍率",
                "bestSimilarity": best_similarity, "bestRecall": best_recall}
    values = [sample["value"] for sample in qualified]
    chosen = current if any(abs(value - current) < 1e-9 for value in values) else min(values)
    return {"chosen": chosen, "changed": abs(chosen - current) >= 1e-9, "qualified": sorted(values),
            "bestSimilarity": best_similarity, "bestRecall": best_recall}


def expected_ocr_text(doc_spec: dict) -> str:
    """按页序拼出语料 PDF 里所有图片区域的文字，作为 OCR 识别的对照原文。

    :param doc_spec: 语料中的单条 PDF 定义
    :return: 对照原文
    """
    parts: list[str] = []
    for page in doc_spec.get("pages", []):
        for image in page.get("images", []):
            for line in image.get("lines", []):
                parts.append(line if isinstance(line, str) else str(line["text"]))
            for box in image.get("boxes", []):
                if box.get("label"):
                    parts.append(str(box["label"]))
            for bar in image.get("bars", []):
                if bar.get("label"):
                    parts.append(str(bar["label"]))
    return "\n".join(parts)


async def ocr_texts_by_ref(client, index: str) -> dict[str, str]:
    """从指定片段索引里取出 OCR 片段正文，按资料引用并按片段顺序聚合。

    :param client: Elasticsearch 客户端
    :param index: 片段索引名
    :return: 资料引用到 OCR 文本的映射
    """
    response = await client.search(
        index=index, size=500,
        query={"term": {"extraction_mode": "ocr"}}, _source=["ref", "content", "chunk_index"],
    )
    hits = sorted(
        (hit.get("_source") or {} for hit in response.get("hits", {}).get("hits", [])),
        key=lambda source: (str(source.get("ref")), int(source.get("chunk_index") or 0)),
    )
    texts: dict[str, list[str]] = {}
    for source in hits:
        texts.setdefault(str(source.get("ref")), []).append(str(source.get("content") or ""))
    return {ref: "\n".join(parts) for ref, parts in texts.items()}


def restrict_export(export, kb_ids: list[int]):
    """把适配器的全量导出包装为只导出指定知识库，其余参数原样转发。

    :param export: 适配器原有的 iter_export
    :param kb_ids: 要导出的知识库标识
    :return: 包装后的 iter_export
    """

    async def export_kbs(kb_id=None, page_size: int = 100, entity_types=ALL_ENTITY_TYPES):
        for target in kb_ids:
            async for docs in export(kb_id=target, page_size=page_size, entity_types=entity_types):
                yield docs

    return export_kbs


async def primary_aliases(client) -> dict:
    """读取主索引别名指向的物理索引，用于前后不变断言。"""
    try:
        response = await client.indices.get_alias(name="kn_item,kn_chunk", allow_no_indices=True, ignore_unavailable=True)
    except Exception:  # noqa: BLE001 - 主别名不存在时按空处理
        return {}
    return {name: sorted(info.get("aliases") or {}) for name, info in dict(response).items()}


async def isolated_rebuild(
    settings: Settings,
    kb_ids: list[int],
    overrides: dict[str, Any],
    *,
    retrieval: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """在隔离索引里重建指定知识库的全部实体，并可在清理前执行检索数据集。

    :param settings: 进程配置
    :param kb_ids: 要重建的知识库标识
    :param overrides: 索引运行参数
    :param retrieval: 可选的检索评测参数，含 seed_path、dataset_path、gateway、only_ids
    :return: 重建计数、耗时、逐文档解析耗时、OCR 对照与检索结果
    """
    prefix = f"m164_probe_m168{uuid4().hex[:8]}"
    runtime_store = RuntimeConfigStore(RuntimeSettings(indexer=IndexerRuntimeSettings(**overrides)))
    independent = build_es_client(settings, runtime_store.get().indexer)
    saved_store = tuple(getattr(es_store_module, name) for name in INDEX_ALIASES)
    saved_reader = tuple(getattr(index_reader_module, name) for name in INDEX_ALIASES)
    probe = {"ITEM_ALIAS": f"{prefix}_item", "CHUNK_ALIAS": f"{prefix}_chunk", "META_INDEX": f"{prefix}_meta"}
    for name, value in probe.items():
        setattr(es_store_module, name, value)
        setattr(index_reader_module, name, value)
    result: dict[str, Any] = {"prefix": prefix, "overrides": overrides, "extractions": []}
    store = None
    primary_before: dict = {}
    try:
        primary_before = await primary_aliases(independent)
        pipeline, store = await build_pipeline(settings, runtime_store)
        pipeline._model_providers = EmbeddingDisabledProbeCatalog()

        async def skip_status(*_args, **_kwargs) -> None:
            return None

        pipeline._knowledge.update_doc_index_status = skip_status
        pipeline._adapter.iter_export = restrict_export(pipeline._adapter.iter_export, kb_ids)
        original_extract = pipeline._adapter.extract_document

        async def timed_extract(document, runtime):
            started = time.monotonic()
            parsed = await original_extract(document, runtime)
            result["extractions"].append({
                "ref": document.canonical_key, "seconds": round(time.monotonic() - started, 3),
                "pages": parsed.page_count, "contentMode": parsed.content_mode, "unextractable": parsed.unextractable,
            })
            return parsed

        pipeline._adapter.extract_document = timed_extract
        started = time.monotonic()
        result["rebuiltDocuments"] = await pipeline.run_rebuild()
        result["rebuildSeconds"] = round(time.monotonic() - started, 3)
        active = await store.get_active_meta()
        result["items"] = int((await independent.count(index=active["item_index"]))["count"])
        result["chunks"] = int((await independent.count(index=active["chunk_index"]))["count"])
        result["ocrTexts"] = await ocr_texts_by_ref(independent, active["chunk_index"])
        if retrieval is not None:
            report = await run_retrieval.run(
                Path(retrieval["seed_path"]), Path(retrieval["dataset_path"]), retrieval["gateway"],
                False, only_ids=set(retrieval.get("only_ids") or []) or None,
            )
            summary = summarize_details(report["details"])
            summary["leaks"] = report.get("leakCount", 0)
            result["retrieval"] = summary
    finally:
        try:
            result["cleanup"] = await cleanup_prefix_indices(independent, prefix)
            result["primaryAliasesUnchanged"] = await primary_aliases(independent) == primary_before
        finally:
            for module, saved in ((es_store_module, saved_store), (index_reader_module, saved_reader)):
                for name, value in zip(INDEX_ALIASES, saved):
                    setattr(module, name, value)
            if store is not None:
                await store.close()
            await independent.close()
    # resource 只在类 Unix 平台提供，本命令在 indexer 镜像内运行
    import resource

    result["childPeakRssKb"] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return result


async def run_query(seed_path: Path, dataset_path: Path, gateway: str) -> dict[str, Any]:
    """执行查询期参数消融：先跑默认值基线，再逐个取值对比。

    :param seed_path: 种子文件
    :param dataset_path: 检索数据集
    :param gateway: 网关地址
    :return: 基线、各取值结果与建议
    """
    async def measure(overrides: dict[str, Any] | None) -> dict[str, Any]:
        report = await run_retrieval.run(seed_path, dataset_path, gateway, False, retrieval_overrides=overrides)
        summary = summarize_details(report["details"])
        summary["leaks"] = report.get("leakCount", 0)
        summary["errors"] = report.get("errors", [])
        return summary

    query_defaults = {name: CURRENT_DEFAULTS[name] for name in QUERY_GRID}
    baseline = await measure(query_defaults)
    variants: list[dict[str, Any]] = []
    for name, values in QUERY_GRID.items():
        for value in values:
            if value == CURRENT_DEFAULTS[name]:
                continue
            measured = await measure({**query_defaults, name: value})
            variants.append({**decide_default(name, baseline, {**measured, "value": value}), "metrics": {
                key: measured[key] for key in ("recallAt10", "mrr", "leaks")}})
    return {"baseline": baseline, "variants": variants}


async def run_index(command: str, seed_path: Path, dataset_path: Path, gateway: str, variant: str,
                    only: list[str], corpus_path: Path | None) -> dict[str, Any]:
    """执行一次索引期取值：隔离重建评测语料所在的知识库并评测检索。

    :param command: index 或 ocr
    :param seed_path: 种子文件
    :param dataset_path: 检索数据集
    :param gateway: 网关地址
    :param variant: key=value 形式的单个取值
    :param only: 限定执行的用例 ID
    :param corpus_path: 语料文件，用于取出 OCR 对照原文
    :return: 重建与检索结果；ocr 命令另含识别相似度
    """
    name, value = parse_variant(variant)
    expected_name = "chunk_size_chars" if command == "index" else "ocr_render_scale"
    if name != expected_name:
        raise ValueError(f"{command} 命令只接受 {expected_name.replace('_', '-')} 的取值")
    overrides: dict[str, Any] = {"ocr_enabled": True, "ocr_max_memory_mb": OCR_MEMORY_MB, name: value}
    seed = json.loads(seed_path.read_text(encoding="utf-8"))
    retrieval = {"seed_path": str(seed_path), "dataset_path": str(dataset_path), "gateway": gateway, "only_ids": only}
    result = await isolated_rebuild(get_settings(), list(seed["kbIds"].values()), overrides, retrieval=retrieval)
    report = {"command": command, "parameter": name, "value": value}
    for key in ("overrides", "rebuiltDocuments", "items", "chunks", "rebuildSeconds", "childPeakRssKb",
                "extractions", "retrieval", "cleanup", "primaryAliasesUnchanged"):
        report[key] = result.get(key)
    if command == "ocr":
        corpus = load_corpus(corpus_path or Path("evals/corpus_v2.json"))
        specs = {doc["key"]: doc for doc in corpus.get("docs", [])}
        similarities = {}
        for key, ref in seed["refs"].items():
            if key in specs and ref in result["ocrTexts"]:
                similarities[key] = {"similarity": text_similarity(expected_ocr_text(specs[key]), result["ocrTexts"][ref]),
                                     "expectedChars": len(expected_ocr_text(specs[key])),
                                     "ocrChars": len(result["ocrTexts"][ref])}
        values = [item["similarity"] for item in similarities.values()]
        report["ocrSimilarity"] = similarities
        report["meanSimilarity"] = round(sum(values) / len(values), 4) if values else 0.0
        report["ocrSeconds"] = round(sum(
            item["seconds"] for item in result["extractions"] if item["ref"].startswith("doc:")), 3)
    return report


def main() -> None:
    """命令行入口；报告写到 --report 并同时输出到标准输出。"""
    parser = argparse.ArgumentParser(description="M16.8 消融实验")
    parser.add_argument("command", choices=["query", "index", "ocr"])
    parser.add_argument("--seed", required=True)
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--gateway", default="http://anynote-gateway:8080")
    parser.add_argument("--variant", default="", help="index 与 ocr 命令的 key=value 取值")
    parser.add_argument("--only", default="", help="逗号分隔的用例 ID 过滤")
    parser.add_argument("--corpus", default="evals/corpus_v2.json", help="OCR 对照原文所在的语料文件")
    parser.add_argument("--report", default="")
    args = parser.parse_args()
    seed_path, dataset_path = Path(args.seed), Path(args.dataset)
    only = [item.strip() for item in args.only.split(",") if item.strip()]
    if args.command == "query":
        report = asyncio.run(run_query(seed_path, dataset_path, args.gateway))
    else:
        report = asyncio.run(run_index(args.command, seed_path, dataset_path, args.gateway, args.variant, only,
                                       Path(args.corpus)))
    text = json.dumps(report, ensure_ascii=False, indent=2, default=str)
    if args.report:
        output = Path(args.report)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
