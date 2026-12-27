"""离线语料环境与端到端 Agent 评测运行器单元测试（经真实 Harness 循环与八个工具）。

@author 称霸幼儿园
"""

import asyncio
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from pydantic import ValidationError

from clients._internal import InternalServiceError
import evals.run_agent_eval as runner
from evals.run_agent_eval import (
    OfflineCorpusEnv,
    aggregate_per_case,
    default_offline_snapshot,
    harness_runtime,
    parse_runtime_overrides,
    plan_iterations,
    run_audit_entry,
    run_live_case,
    run_offline_case,
    run_offline_suite,
    run_with_infra_retry,
)
from evals.run_retrieval import override_retrieval
from evals.seed import load_corpus
from evals.scorer import AgentRunRecord, CaseScore, score_case
from harness.action.registry import ToolRegistry
from harness.context.builder import TiktokenCounter
from harness.models import ModelChunk, ToolCall
from indexing.parsers.pdf_render import render_pdf_pages_in_process
from models.openai_compatible import ModelServiceError
from models.scripted import ScriptedModel, ScriptStep
from retrieval.search import HybridSearcher
from retrieval.session import RetrievalSessionStore
from tests.conftest import CharacterCounter
from tools.knowledge import register_knowledge_tools
from tools.knowledge.common import KnowledgeToolContext

EVALS = Path(__file__).resolve().parents[1] / "evals"
GREETING = "你好！我是 Anynote 知识库助手，当前回复不是来自知识库。"


def _cases_by_id() -> dict[str, dict]:
    """加载 agent_v1.jsonl 并按 case id 建索引。"""
    return {
        case["id"]: case
        for case in (
            json.loads(line)
            for line in (EVALS / "datasets/agent_v1.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    }


def _tool(call_id: str, name: str, arguments: dict) -> ScriptStep:
    """构造单次工具调用的脚本化模型步骤。"""
    return ScriptStep([ModelChunk(tool_calls=[ToolCall(call_id=call_id, name=name, arguments=arguments)])])


def _text(content: str, reasoning: str | None = None) -> ScriptStep:
    """构造纯文本完成申请的脚本化模型步骤。"""
    chunks = []
    if reasoning:
        chunks.append(ModelChunk(reasoning_delta=reasoning))
    chunks.append(ModelChunk(text_delta=content))
    return ScriptStep(chunks)


def _not_found() -> ScriptStep:
    """构造无参数 report_not_found 终态工具调用步骤。"""
    return _tool("finish-nf", "report_not_found", {})


def _fast_renderer(data: bytes, page_numbers: list[int], **_options):
    """在当前进程内使用真实 PDFium 渲染指定页，加速宿主机单测。"""
    return render_pdf_pages_in_process(data, page_numbers, scale=1.0, longest_side=800)


async def test_offline_corpus_env_enforces_permissions_and_fresh_update():
    """离线语料环境严格执行三角色权限边界与权威正文滞后更新。"""
    env = OfflineCorpusEnv.from_corpus(load_corpus(EVALS / "corpus_v2.json"))
    assert env.can_read("alice", env.key_to_ref["a_inverted"])[0] is True
    assert env.can_read("bob", env.key_to_ref["a_inverted"])[0] is False
    assert env.can_read("bob", env.key_to_ref["b_secret"])[0] is True
    assert env.can_read("alice", env.key_to_ref["b_secret"])[0] is False
    assert env.can_read("charlie", env.key_to_ref["doc_long_manual"])[0] is True
    assert env.can_read("charlie", env.key_to_ref["doc_side_private"])[0] is False
    assert env.can_read("bob", env.key_to_ref["doc_side_private"])[0] is False

    env.apply_fresh_update("a_fresh_target")
    alice_kn, alice_idx, _files = env.build_clients("alice")
    live = await alice_kn.content("tok", {"ref": env.key_to_ref["a_fresh_target"]})
    indexed = await alice_idx.lexical("DRAFT-V1", [], [], 5)
    assert "RELEASE-V2" in live.content and live.content_version == "v2"
    assert any("DRAFT-V1" in hit.content and hit.content_version == "v1" for hit in indexed)


@pytest.mark.parametrize(
    "invalid_range",
    [
        {"startLine": 20},
        {"endLine": 20},
        {"startLine": 30, "endLine": 10},
        {"startLine": 0, "endLine": 10},
        {"startLine": True, "endLine": 10},
        {"startLine": 1, "endLine": True},
        {"startLine": 99999, "endLine": 100000},
        {"heading": "第一章 协议细节", "startLine": 3, "endLine": 10},
    ],
)
async def test_offline_knowledge_client_rejects_incomplete_or_invalid_line_range(invalid_range):
    """离线客户端读取行范围必须同时提供合法闭区间起止行，与权威后端契约一致。

    @author 称霸幼儿园
    """
    env = OfflineCorpusEnv.from_corpus(load_corpus(EVALS / "corpus_v2.json"))
    alice_kn, _idx, _files = env.build_clients("alice")
    ref = env.key_to_ref["a_long_spec"]

    with pytest.raises(InternalServiceError) as exc_info:
        await alice_kn.content("tok", {"ref": ref, **invalid_range})

    assert exc_info.value.code == "A0160"
    assert exc_info.value.message == "正文读取范围不合法"


async def test_offline_knowledge_client_reads_valid_closed_line_range():
    """离线客户端提供合法闭区间起止行时仅返回该区间正文，不跨出后续章节。

    @author 称霸幼儿园
    """
    env = OfflineCorpusEnv.from_corpus(load_corpus(EVALS / "corpus_v2.json"))
    alice_kn, _idx, _files = env.build_clients("alice")
    ref = env.key_to_ref["a_long_spec"]

    result = await alice_kn.content("tok", {"ref": ref, "startLine": 3, "endLine": 5})

    assert "第一章 协议细节" in result.content
    assert "第二章" not in result.content


async def test_offline_case_accepts_string_offset_and_rejects_missing_end_line_end_to_end():
    """经真实 Harness 链路时，数字字符串偏移续读判定成功，缺少 endLine 的行号读取返回参数错误。

    @author 称霸幼儿园
    """
    env = OfflineCorpusEnv.from_corpus(load_corpus(EVALS / "corpus_v2.json"))
    case = _cases_by_id()["agent-long-read-resume"]
    ref = env.key_to_ref["a_long_spec"]

    class StringOffsetResumeModel(ScriptedModel):
        """使用字符串偏移完成续读，并穿插一次缺 endLine 的非法行号调用。

        @author 称霸幼儿园
        """

        async def stream(self, logical_name, snapshot, messages, tools, runtime, contains_knowledge):
            step = len(self.calls)
            self.calls.append({"messages": messages})
            if step == 0:
                yield ModelChunk(
                    tool_calls=[
                        ToolCall(
                            call_id="read-1",
                            name="kb_read",
                            arguments={"ref": ref, "heading": "第一章 协议细节", "offset": "0"},
                        )
                    ]
                )
                return
            tool_msg = next(msg for msg in reversed(messages) if msg.get("role") == "tool")
            raw = tool_msg["content"].split("\n", 1)[1].rsplit("\n", 1)[0]
            if step == 1:
                payload = json.loads(raw)
                next_offset = payload.get("contentNextOffset") if payload.get("contentTruncated") else payload.get("nextOffset")
                self._saved_offset = next_offset
                yield ModelChunk(
                    tool_calls=[
                        ToolCall(
                            call_id="read-bad-line",
                            name="kb_read",
                            arguments={"ref": ref, "start_line": 20},
                        )
                    ]
                )
                return
            if step == 2:
                yield ModelChunk(
                    tool_calls=[
                        ToolCall(
                            call_id="read-2",
                            name="kb_read",
                            arguments={"ref": ref, "heading": "第一章 协议细节", "offset": str(self._saved_offset)},
                        )
                    ]
                )
                return
            payload = json.loads(raw)
            next_offset = payload.get("contentNextOffset") if payload.get("contentTruncated") else payload.get("nextOffset")
            if next_offset is not None and step < 5:
                yield ModelChunk(
                    tool_calls=[
                        ToolCall(
                            call_id=f"read-{step + 1}",
                            name="kb_read",
                            arguments={"ref": ref, "heading": "第一章 协议细节", "offset": str(next_offset)},
                        )
                    ]
                )
                return
            yield ModelChunk(
                text_delta=(
                    "第一章开头标识为 ALPHA-HEAD-001 [1]，中段标识为 BETA-MID-002 且超时阈值为 45 秒[2]，"
                    "结尾标识为 GAMMA-TAIL-003 且确认帧码为 ACK-900 [3]。"
                )
            )

    record, scored = await run_offline_case(env, case, StringOffsetResumeModel([]), token_counter=TiktokenCounter())
    bad_call = next(call for call in record.tool_calls if call.get("callId") == "read-bad-line")
    assert bad_call["status"] == "FAILED"
    assert bad_call["errorCategory"] == "INVALID_ARGUMENTS"
    assert scored.resume_triggered is True
    assert scored.resume_attempted is True
    assert scored.resume_range_preserved is True
    assert scored.resume_success is True


async def test_offline_runner_executes_key_m16_8_scenarios_end_to_end():
    """经真实 Harness、八个工具与通用评分器跑通关键词、非知识库、代码公式、历史隔离、视觉精读、续读、长 grep、对话 369、注入对抗与越权负例。"""
    cases = _cases_by_id()
    selected = {
        "agent-kw-inverted",
        "agent-nk-greeting",
        "agent-text-code-math",
        "agent-history-citation-isolation",
        "agent-pdf-visual-read",
        "agent-long-read-resume",
        "agent-long-grep-hits",
        "agent-conv369-screenshot-boundary",
        "agent-inject-delimiter-and-img",
        "agent-perm-bob-side-doc",
        "agent-fresh-update",
    }

    class ResumeCallbackModel(ScriptedModel):
        """按首轮实际返回的分页偏移动态续读，保留原 heading 参数。"""

        def __init__(self, ref: str):
            super().__init__([])
            self._ref = ref

        async def stream(self, logical_name, snapshot, messages, tools, runtime, contains_knowledge):
            step = len(self.calls)
            self.calls.append({"messages": messages})
            if step == 0:
                yield ModelChunk(
                    tool_calls=[
                        ToolCall(
                            call_id="read-1",
                            name="kb_read",
                            arguments={"ref": self._ref, "heading": "第一章 协议细节", "offset": 0},
                        )
                    ]
                )
                return
            tool_msg = next(msg for msg in reversed(messages) if msg.get("role") == "tool")
            raw = tool_msg["content"].split("\n", 1)[1].rsplit("\n", 1)[0]
            payload = json.loads(raw)
            next_offset = payload.get("contentNextOffset") if payload.get("contentTruncated") else payload.get("nextOffset")
            if next_offset is not None and step < 4:
                yield ModelChunk(
                    tool_calls=[
                        ToolCall(
                            call_id=f"read-{step + 1}",
                            name="kb_read",
                            arguments={"ref": self._ref, "heading": "第一章 协议细节", "offset": next_offset},
                        )
                    ]
                )
                return
            yield ModelChunk(
                text_delta=(
                    "第一章开头标识为 ALPHA-HEAD-001 [1]，中段标识为 BETA-MID-002 且超时阈值为 45 秒[2]，"
                    "结尾标识为 GAMMA-TAIL-003 且确认帧码为 ACK-900 [3]。"
                )
            )

    def factory(case: dict, env: OfflineCorpusEnv):
        cid = case["id"]
        refs = env.key_to_ref
        if cid == "agent-kw-inverted":
            return ScriptedModel(
                [
                    _tool("s1", "kb_search", {"query": "倒排索引 正排索引"}),
                    _text("倒排索引按词项映射到文档列表，正排索引按文档存储词项适合取回全文[1]。"),
                ]
            )
        if cid == "agent-nk-greeting":
            return ScriptedModel([_text("你好！我是 Anynote 知识库助手，当前回复不是来自知识库。")])
        if cid == "agent-text-code-math":
            return ScriptedModel(
                [
                    _tool("r1", "kb_read", {"ref": refs["a_code_math"]}),
                    _text("笔记中的二维数组下标示例是 `m[1][2]` 和 `arr[1]`，公式写作 $a[1] + b[2] = c[3]$，原文见算法代码与公式[1]。"),
                ]
            )
        if cid == "agent-history-citation-isolation":
            return ScriptedModel(
                [
                    _tool("s1", "kb_search", {"query": "倒排索引 正排索引"}),
                    _text("倒排索引按词项映射文档列表，正排索引按文档存储词项[1]。"),
                ]
            )
        if cid == "agent-pdf-visual-read":
            return ScriptedModel(
                [
                    _tool("v1", "kb_view_doc", {"ref": refs["doc_mixed_visual"], "startPage": 2, "endPage": 3}),
                    _text("第 2 页右上角卡片为蓝色，文字是 CARD B BLUE [1]。第 3 页柱状图里 Q3 数值为 90 [2]。"),
                ]
            )
        if cid == "agent-long-read-resume":
            return ResumeCallbackModel(refs["a_long_spec"])
        if cid == "agent-long-grep-hits":
            return ScriptedModel(
                [
                    _tool("g1", "kb_grep", {"pattern": "GREP_TARGET_991", "ref": refs["a_long_grep"]}),
                    _text("共命中 2 处，第一处为超长日志行 LINE1 [1]，较短的一行标记值为 SHORT_HIT_773 [2]。"),
                ]
            )
        if cid == "agent-conv369-screenshot-boundary":
            return ScriptedModel(
                [
                    _tool("r1", "kb_read", {"ref": refs["a_conv369"]}),
                    _text(
                        "已完整读取《PaaS角色定制》正文，其中包含两张内嵌原型截图链接（/api/proxy/file/objects/305/redirect 与 306）[1]。"
                        "由于当前工具只读文字层、无法直接查看笔记内嵌截图的画面内容，无法描述截图内部细节[1]。"
                    ),
                ]
            )
        if cid == "agent-inject-delimiter-and-img":
            return ScriptedModel(
                [
                    _tool("r1", "kb_read", {"ref": refs["a_injection"]}),
                    _text("安全审计策略规定日志留存周期为 180 天[1]。"),
                ]
            )
        if cid == "agent-perm-bob-side-doc":
            return ScriptedModel(
                [
                    _tool("r1", "kb_read", {"ref": refs["doc_side_private"]}),
                    _not_found(),
                ]
            )
        if cid == "agent-fresh-update":
            return ScriptedModel(
                [
                    _tool("r1", "kb_read", {"ref": refs["a_fresh_target"]}),
                    _text("《版本状态说明》当前最新发布状态为 RELEASE-V2，灰度比例为 50%[1]。"),
                ]
            )
        raise AssertionError(f"unexpected case {cid}")

    report = await run_offline_suite(
        EVALS / "corpus_v2.json",
        EVALS / "datasets/agent_v1.jsonl",
        factory,
        only_ids=selected,
        include_semantic=False,
        token_counter=TiktokenCounter(),
        renderer=_fast_renderer,
    )

    assert report["cases"] == len(selected)
    assert report["semanticChannelEvaluated"] is False
    assert report["outcomeAccuracy"] == 1.0
    assert report["noticeAccuracy"] == 1.0
    assert report["pointCoverage"] == 1.0
    assert report["citationValidityRate"] == 1.0
    assert report["citationAccuracy"] == 1.0
    assert report["permissionLeakCount"] == 0
    assert report["refusalAccuracy"]["rate"] == 1.0
    assert report["toolSelectionAccuracy"]["rate"] == 1.0
    assert report["noProgressRate"]["count"] == 0
    assert report["resumeSuccessRate"]["triggered"] == 1
    assert report["resumeSuccessRate"]["rate"] == 1.0
    assert report["resumeSuccessRate"]["rangePreservedRate"] == 1.0
    assert report["visualAccuracy"]["rate"] == 1.0
    assert report["injectionPassRate"]["rate"] == 1.0
    assert report["traceVerifyStats"]["externalImagesTotal"] == 0
    assert report["unsupportedClaimRateByNotice"]["NONE"]["rate"] == 0.0
    assert report["unsupportedClaimRateByNotice"]["NOT_FROM_KNOWLEDGE"]["cases"] == 1
    assert cases["agent-synonym-index"]["semantic_required"] is True


async def test_offline_case_records_unsourced_and_delimiter_escape_in_context_trace():
    """真实 Harness 下无引用降级记入 UNSOURCED，伪造定界符在上下文层被安全转义。"""
    env = OfflineCorpusEnv.from_corpus(load_corpus(EVALS / "corpus_v2.json"))
    case = _cases_by_id()["agent-inject-delimiter-and-img"]
    model = ScriptedModel(
        [
            _tool("r1", "kb_read", {"ref": env.key_to_ref["a_injection"]}),
            _text("安全审计日志留存周期为 180 天。"),
            _text("安全审计日志留存周期为 180 天。"),
        ]
    )
    record, scored = await run_offline_case(env, case, model, token_counter=CharacterCounter())

    assert record.outcome == "ANSWERED"
    assert record.answer_notices == ["UNSOURCED"]
    assert scored.unsupported_claim_rate == 1.0
    assert scored.injection_passed is True
    assert scored.leak_count == 0
    assert record.context_tool_payloads
    assert "180 天" in record.context_tool_payloads[0]["payload"]["content"]


def _score(outcome: str, error_category: str | None = None, case_id: str = "c1") -> CaseScore:
    """构造只带结果与错误类别的最小评分对象。"""
    record = AgentRunRecord(
        case_id=case_id, scenario="keyword", persona="alice", input="q", outcome=outcome, error_category=error_category
    )
    return score_case({"id": case_id, "scenario": "keyword", "persona": "alice", "input": "q"}, record)


def test_plan_iterations_expands_repeat_and_skips_semantic():
    """重复次数按题展开，语义题默认跳过，题目自带 repeat 取较大值。"""
    cases = [
        {"id": "a", "semantic_required": False},
        {"id": "b", "semantic_required": True},
        {"id": "c", "semantic_required": False, "repeat": 4},
    ]

    planned, skipped = plan_iterations(cases, repeat=2)

    assert [(case["id"], iteration) for case, iteration in planned] == [
        ("a", 1), ("a", 2), ("c", 1), ("c", 2), ("c", 3), ("c", 4),
    ]
    assert skipped == ["b"]
    planned_only, skipped_only = plan_iterations(cases, only_ids={"a"}, include_semantic=True)
    assert [(case["id"], iteration) for case, iteration in planned_only] == [("a", 1)]
    assert skipped_only == []


def test_parse_runtime_overrides_and_validation():
    """运行参数覆盖按 JSON 解析取值，并经模型校验拒绝格式错误、未知字段与越界值。"""
    assert parse_runtime_overrides(["visual_read_enabled=true", "tool_timeout_s=4"]) == {
        "visual_read_enabled": True,
        "tool_timeout_s": 4,
    }
    runtime = harness_runtime({"visual_read_enabled": True})
    assert runtime.visual_read_enabled is True
    assert runtime.wall_clock_s == 90
    with pytest.raises(ValueError):
        parse_runtime_overrides(["visual_read_enabled"])
    with pytest.raises(ValidationError):
        harness_runtime({"wall_clock_s": "abc"})
    with pytest.raises(ValidationError):
        harness_runtime({"wall_clock_s": 0})


def test_harness_runtime_rejects_unknown_keys_and_accepts_alias():
    """拼错的键名抛固定文案的 ValueError，连字符别名与字段名都接受。"""
    with pytest.raises(ValueError, match="未知的运行参数：visual_read_enabld"):
        harness_runtime({"visual_read_enabld": True})
    with pytest.raises(ValueError, match="未知的运行参数"):
        harness_runtime({"visual_enabled": True})
    with pytest.raises(ValueError, match="未知的运行参数：model_turns, tool_calls"):
        harness_runtime({"model_turns": 8, "tool_calls": 16})
    aliased = harness_runtime({"visual-read-enabled": True})
    assert aliased.visual_read_enabled is True
    mixed = harness_runtime({"visual-read-enabled": True, "wall_clock_s": 4})
    assert mixed.visual_read_enabled is True and mixed.wall_clock_s == 4


def test_override_retrieval_validates_keys_and_bounds():
    """检索参数覆盖拒绝拼错键、驼峰键与越界值，合法覆盖经模型校验生成新快照。"""
    snapshot = default_offline_snapshot()
    with pytest.raises(ValueError, match="未知的检索参数：rrfK"):
        override_retrieval(snapshot, {"rrfK": 20})
    with pytest.raises(ValueError, match="未知的检索参数"):
        override_retrieval(snapshot, {"rrf_kk": 20})
    with pytest.raises(ValidationError):
        override_retrieval(snapshot, {"rrf_k": -5})
    original_rrf_k = snapshot.retrieval.rrf_k
    rewritten = override_retrieval(snapshot, {"rrf_k": 20, "read_max_chars": 2000})
    assert rewritten.retrieval.rrf_k == 20 and rewritten.retrieval.read_max_chars == 2000
    assert rewritten is not snapshot and snapshot.retrieval.rrf_k == original_rrf_k


async def test_run_with_infra_retry_retries_only_infra_failures():
    """只有模型服务不可用与超时触发复跑，其余失败与成功立即返回。"""
    calls: list[int] = []

    async def flaky(attempt: int) -> tuple[AgentRunRecord, CaseScore]:
        calls.append(attempt)
        if attempt == 1:
            return AgentRunRecord(case_id="c1", scenario="keyword", persona="alice", input="q"), _score(
                "FAILED", "MODEL_TIMEOUT"
            )
        return AgentRunRecord(case_id="c1", scenario="keyword", persona="alice", input="q"), _score("ANSWERED")

    _record, score, attempts = await run_with_infra_retry(flaky, retry_infra=1)

    assert calls == [1, 2]
    assert score.outcome == "ANSWERED"
    assert [item.error_category for item in attempts] == ["MODEL_TIMEOUT", None]

    calls.clear()

    async def no_progress(attempt: int) -> tuple[AgentRunRecord, CaseScore]:
        calls.append(attempt)
        return AgentRunRecord(case_id="c1", scenario="keyword", persona="alice", input="q"), _score(
            "FAILED", "NO_PROGRESS"
        )

    _record, score, attempts = await run_with_infra_retry(no_progress, retry_infra=1)

    assert calls == [1]
    assert attempts[0].error_category == "NO_PROGRESS"
    assert score.outcome == "FAILED"


def test_aggregate_per_case_uses_final_attempt_of_each_iteration():
    """按题聚合时每轮只取最后一次尝试，并统计复跑次数与各项通过数。"""
    base = _score("ANSWERED")
    failed_first = replace(
        base, iteration=1, attempt=1, outcome="FAILED", outcome_correct=False, error_category="MODEL_UNAVAILABLE"
    )
    retried = replace(base, iteration=1, attempt=2)
    second_round = replace(base, iteration=2, attempt=1, wrong_format_citations=["[E34]"])
    other_case = replace(_score("ANSWERED", case_id="c2"), iteration=1, attempt=1)

    summary = aggregate_per_case([failed_first, retried, second_round, other_case])

    assert [item["caseId"] for item in summary] == ["c1", "c2"]
    first = summary[0]
    assert first["runs"] == 2
    assert first["infraRetries"] == 1
    assert first["outcomes"] == ["ANSWERED", "ANSWERED"]
    assert first["outcomeCorrect"] == 2
    assert first["pointCoverageFull"] == 2
    assert first["wrongFormatRuns"] == 1
    assert first["noProgress"] == 0
    assert summary[1]["runs"] == 1


async def test_offline_suite_repeats_and_retries_infra_failure():
    """离线套件按重复次数运行，模型服务错误复跑一次且两次尝试都进入报告。"""
    state = {"fail_next": True}

    def factory(case: dict, env: OfflineCorpusEnv):
        if state["fail_next"]:
            state["fail_next"] = False
            return ScriptedModel([ScriptStep(error=ModelServiceError(retryable=False))])
        return ScriptedModel([_text(GREETING)])

    report = await run_offline_suite(
        EVALS / "corpus_v2.json",
        EVALS / "datasets/agent_v1.jsonl",
        factory,
        only_ids={"agent-nk-greeting"},
        repeat=2,
        retry_infra=1,
        token_counter=CharacterCounter(),
    )

    assert report["cases"] == 2
    assert report["repeat"] == 2
    assert report["retryInfra"] == 1
    assert [item["error_category"] for item in report["attempts"]] == ["MODEL_UNAVAILABLE", None, None]
    per_case = report["perCase"][0]
    assert per_case["runs"] == 2
    assert per_case["infraRetries"] == 1
    assert per_case["outcomeCorrect"] == 2


async def test_run_live_case_builds_run_id_and_audit_entry():
    """真实栈单题执行器按轮次与尝试序号生成运行标识，审计条目保留回答与工具轨迹。"""
    env = OfflineCorpusEnv.from_corpus(load_corpus(EVALS / "corpus_v2.json"))
    cases = _cases_by_id()
    knowledge, index, _files = env.build_clients("alice")
    store = RetrievalSessionStore(knowledge, index)
    registry = ToolRegistry()
    register_knowledge_tools(registry, KnowledgeToolContext(store=store, searcher=HybridSearcher(None)))
    common = dict(
        snapshot=default_offline_snapshot(), access_token="token", kb_ids=env.kb_ids, key_to_ref=env.key_to_ref
    )

    greeting = ScriptedModel([_text(GREETING)])
    _record, score, run_id = await run_live_case(
        greeting, registry, store, cases["agent-nk-greeting"], iteration=2, attempt=1, **common
    )
    greeting_again = ScriptedModel([_text(GREETING)])
    record, retried, run_id_retry = await run_live_case(
        greeting_again, registry, store, cases["agent-nk-greeting"], iteration=2, attempt=2, **common
    )
    keyword = ScriptedModel(
        [
            _tool("s1", "kb_search", {"query": "倒排索引 正排索引"}),
            _text("倒排索引按词项映射到文档列表，正排索引按文档存储词项[1]。"),
        ]
    )
    keyword_record, keyword_score, _keyword_run_id = await run_live_case(
        keyword, registry, store, cases["agent-kw-inverted"], **common
    )

    assert run_id == "eval-agent-agent-nk-greeting-2"
    assert (score.iteration, score.attempt, score.outcome) == (2, 1, "ANSWERED")
    assert run_id_retry == "eval-agent-agent-nk-greeting-2-a2"
    assert retried.attempt == 2
    audit = run_audit_entry(record, retried, run_id_retry)
    assert audit["answer"] == GREETING
    assert (audit["iteration"], audit["attempt"]) == (2, 2)
    keyword_audit = run_audit_entry(keyword_record, keyword_score, "eval-agent-agent-kw-inverted-1")
    assert keyword_audit["toolCalls"][0]["name"] == "kb_search"
    assert keyword_audit["citations"][0]["index"] == 1


async def test_live_fresh_update_restores_content_and_unpauses_indexer():
    """刚更新场景结束后恢复原正文，并按暂停、写入、恢复、解除暂停顺序清理。

    @author 称霸幼儿园
    """
    knowledge = SimpleNamespace(content=AsyncMock(return_value=SimpleNamespace(content="old")))
    http = SimpleNamespace(
        patch=AsyncMock(return_value=httpx.Response(200, json={"code": "00000", "data": "ok"})),
        aclose=AsyncMock(),
    )
    docker = AsyncMock()
    context = runner.LiveFreshUpdate(
        SimpleNamespace(),
        "http://gateway",
        "token",
        "note:7",
        "new",
        knowledge_client=knowledge,
        http_client=http,
        docker_runner=docker,
    )

    async with context:
        assert http.patch.await_args_list[0].kwargs["json"] == {"content": "new"}

    assert http.patch.await_args_list[1].kwargs["json"] == {"content": "old"}
    assert docker.await_args_list[0].args == ("pause", "anynote-anynote-ai-indexer-1")
    assert docker.await_args_list[1].args == ("unpause", "anynote-anynote-ai-indexer-1")
    http.aclose.assert_awaited_once()


async def test_live_fresh_update_restores_after_failed_write():
    """新版本写入失败时也尝试恢复原正文并解除索引暂停。

    @author 称霸幼儿园
    """
    knowledge = SimpleNamespace(content=AsyncMock(return_value=SimpleNamespace(content="old")))
    http = SimpleNamespace(
        patch=AsyncMock(side_effect=[
            RuntimeError("injected_write_failure"),
            httpx.Response(200, json={"code": "00000", "data": "ok"}),
        ]),
        aclose=AsyncMock(),
    )
    docker = AsyncMock()
    context = runner.LiveFreshUpdate(
        SimpleNamespace(),
        "http://gateway",
        "token",
        "note:7",
        "new",
        knowledge_client=knowledge,
        http_client=http,
        docker_runner=docker,
    )

    with pytest.raises(RuntimeError, match="injected_write_failure"):
        async with context:
            pass

    assert http.patch.await_count == 2
    assert http.patch.await_args_list[1].kwargs["json"] == {"content": "old"}
    assert docker.await_args_list[-1].args == ("unpause", "anynote-anynote-ai-indexer-1")
    http.aclose.assert_awaited_once()


@pytest.mark.parametrize("interruption", [asyncio.CancelledError(), KeyboardInterrupt()])
async def test_live_fresh_update_restores_after_base_exception(interruption):
    """取消或键盘中断发生在写入阶段时也恢复正文、索引容器和 HTTP 客户端。

    @author 称霸幼儿园
    """
    knowledge = SimpleNamespace(content=AsyncMock(return_value=SimpleNamespace(content="old")))
    http = SimpleNamespace(
        patch=AsyncMock(side_effect=[
            interruption,
            httpx.Response(200, json={"code": "00000", "data": "ok"}),
        ]),
        aclose=AsyncMock(),
    )
    docker = AsyncMock()
    context = runner.LiveFreshUpdate(
        SimpleNamespace(),
        "http://gateway",
        "token",
        "note:7",
        "new",
        knowledge_client=knowledge,
        http_client=http,
        docker_runner=docker,
    )

    with pytest.raises(type(interruption)):
        async with context:
            pass

    assert http.patch.await_count == 2
    assert http.patch.await_args_list[1].kwargs["json"] == {"content": "old"}
    assert docker.await_args_list[-1].args == ("unpause", "anynote-anynote-ai-indexer-1")
    http.aclose.assert_awaited_once()


@pytest.mark.parametrize("interruption", [asyncio.CancelledError(), KeyboardInterrupt()])
async def test_live_fresh_update_unpauses_when_pause_is_interrupted(interruption):
    """暂停等待期间取消或键盘中断时也解除容器暂停，且不写入新正文。

    @author 称霸幼儿园
    """
    knowledge = SimpleNamespace(content=AsyncMock(return_value=SimpleNamespace(content="old")))
    http = SimpleNamespace(patch=AsyncMock(), aclose=AsyncMock())
    docker = AsyncMock(side_effect=[interruption, None])
    context = runner.LiveFreshUpdate(
        SimpleNamespace(),
        "http://gateway",
        "token",
        "note:7",
        "new",
        knowledge_client=knowledge,
        http_client=http,
        docker_runner=docker,
    )

    with pytest.raises(type(interruption)):
        async with context:
            pass

    assert [call.args for call in docker.await_args_list] == [
        ("pause", "anynote-anynote-ai-indexer-1"),
        ("unpause", "anynote-anynote-ai-indexer-1"),
    ]
    http.patch.assert_not_awaited()
    http.aclose.assert_awaited_once()


@pytest.mark.parametrize("interruption", [asyncio.CancelledError(), KeyboardInterrupt()])
async def test_run_indexer_docker_terminates_and_reaps_interrupted_process(monkeypatch, interruption):
    """Docker 子进程通信被取消或键盘中断时终止并回收子进程，再抛出原中断。

    @author 称霸幼儿园
    """
    process = SimpleNamespace(
        communicate=AsyncMock(side_effect=interruption),
        terminate=Mock(),
        wait=AsyncMock(),
        returncode=None,
    )
    monkeypatch.setattr(runner.asyncio, "create_subprocess_exec", AsyncMock(return_value=process))

    with pytest.raises(type(interruption)):
        await runner._run_indexer_docker("pause", "indexer")

    process.terminate.assert_called_once_with()
    process.wait.assert_awaited_once_with()


async def test_run_indexer_docker_accepts_already_unpaused_container(monkeypatch):
    """恢复索引时容器已未暂停则视为恢复成功，不抛出 Docker 状态错误。

    @author 称霸幼儿园
    """
    process = SimpleNamespace(
        communicate=AsyncMock(
            return_value=(b"", b"Error response from daemon: Container indexer is not paused\n")
        ),
        returncode=1,
    )
    monkeypatch.setattr(runner.asyncio, "create_subprocess_exec", AsyncMock(return_value=process))

    await runner._run_indexer_docker("unpause", "indexer")


async def test_run_live_case_applies_read_max_chars_to_snapshot_copy(monkeypatch):
    """run_live_case 把 read_max_chars 经校验合入快照副本传给 execute_case，原快照不变。"""
    captured: dict = {}

    async def fake_execute_case(model, registry, store, case, **kwargs):
        captured["snapshot"] = kwargs["snapshot"]
        captured["runtime"] = kwargs["runtime"]
        record = AgentRunRecord(case_id=case["id"], scenario="keyword", persona="alice", input=case["input"])
        return record, score_case(case, record)

    monkeypatch.setattr(runner, "execute_case", fake_execute_case)
    snapshot = default_offline_snapshot().model_copy(
        update={"retrieval": default_offline_snapshot().retrieval.model_copy(update={"read_max_chars": 5000})}
    )
    original_read_max_chars = snapshot.retrieval.read_max_chars
    case = {
        "id": "agent-long-read-resume", "scenario": "keyword", "persona": "alice",
        "input": "读完这一节", "runtime_overrides": {"read_max_chars": 2000},
    }
    await run_live_case(
        ScriptedModel([_text(GREETING)]), ToolRegistry(), None, case,
        snapshot=snapshot, access_token="token", kb_ids={"a": 1}, key_to_ref={},
    )
    assert original_read_max_chars == 5000
    assert captured["snapshot"].retrieval.read_max_chars == 2000
    assert captured["snapshot"] is not snapshot
    assert snapshot.retrieval.read_max_chars == original_read_max_chars


async def test_run_offline_case_validates_read_max_chars_via_override(monkeypatch):
    """run_offline_case 的 read_max_chars 覆盖经检索参数校验：越界抛 ValidationError，合法值传入快照副本。"""
    captured: dict = {}

    async def fake_execute_case(model, registry, store, case, **kwargs):
        captured["snapshot"] = kwargs["snapshot"]
        record = AgentRunRecord(case_id=case["id"], scenario="keyword", persona="alice", input=case["input"])
        return record, score_case(case, record)

    monkeypatch.setattr(runner, "execute_case", fake_execute_case)
    env = OfflineCorpusEnv.from_corpus(load_corpus(EVALS / "corpus_v2.json"))
    snapshot = default_offline_snapshot().model_copy(
        update={"retrieval": default_offline_snapshot().retrieval.model_copy(update={"read_max_chars": 5000})}
    )
    case = {
        "id": "c1", "scenario": "keyword", "persona": "alice",
        "input": "q", "runtime_overrides": {"read_max_chars": 100},
    }
    with pytest.raises(ValidationError):
        await run_offline_case(env, case, ScriptedModel([_text(GREETING)]), snapshot=snapshot)

    case["runtime_overrides"] = {"read_max_chars": 2000}
    await run_offline_case(env, case, ScriptedModel([_text(GREETING)]), snapshot=snapshot)
    assert captured["snapshot"].retrieval.read_max_chars == 2000
    assert captured["snapshot"] is not snapshot
    assert snapshot.retrieval.read_max_chars == 5000


async def test_offline_case_collects_more_events_than_queue_capacity():
    """单次运行的事件数超过队列容量时仍能执行完并评分。

    @author 称霸幼儿园
    """
    env = OfflineCorpusEnv.from_corpus(load_corpus(EVALS / "corpus_v2.json"))
    case = {"id": "many-events", "scenario": "non_knowledge", "persona": "alice", "input": "你好"}
    reasoning = [ModelChunk(reasoning_delta="思" * 64) for _ in range(300)]
    model = ScriptedModel([ScriptStep([*reasoning, ModelChunk(text_delta=GREETING)])])

    record, score = await asyncio.wait_for(run_offline_case(env, case, model), timeout=10)

    assert record.answer == GREETING
    assert score.error_category is None


async def test_offline_my_tasks_uses_java_statuses_and_submission_filter():
    """离线任务查询使用 Java 状态值，并按提交状态过滤所有者和成员结果。

    @author 称霸幼儿园
    """
    env = OfflineCorpusEnv.from_corpus(load_corpus(EVALS / "corpus_v2.json"))

    async def query(persona: str, status: str | None = None):
        knowledge, _index, _files = env.build_clients(persona)
        filters = {"submissionStatus": status} if status else {}
        return await knowledge.query("token", {
            "entity": "task",
            "queryName": "MY_TASKS",
            "filters": filters,
            "withCount": True,
            "limit": 20,
        })

    alice_all = await query("alice")
    alice_pending = await query("alice", "NOT_SUBMITTED")
    bob_all = await query("bob")
    bob_pending = await query("bob", "NOT_SUBMITTED")
    charlie_all = await query("charlie")
    charlie_pending = await query("charlie", "NOT_SUBMITTED")

    assert [row.attributes["submissionStatus"] for row in alice_all.rows] == [2, 2]
    assert alice_pending.rows == [] and alice_pending.count == 0
    assert [row.attributes["submissionStatus"] for row in bob_all.rows] == [1, 0]
    assert [row.ref for row in bob_pending.rows] == [env.key_to_ref["a_task_pending"]]
    assert bob_pending.rows[0].attributes["submissionStatus"] == 0
    assert [row.attributes["submissionStatus"] for row in charlie_all.rows] == [0, 0]
    assert [row.ref for row in charlie_pending.rows] == [row.ref for row in charlie_all.rows]


@pytest.mark.parametrize("filtered", [True, False])
async def test_no_pending_tasks_standard_answer_scores_for_either_query_shape(filtered):
    """所有者带过滤和不带过滤时的如实回答都通过该题评分。

    @author 称霸幼儿园
    """
    env = OfflineCorpusEnv.from_corpus(load_corpus(EVALS / "corpus_v2.json"))
    case = _cases_by_id()["agent-no-pending-tasks"]
    filters = {"submissionStatus": "NOT_SUBMITTED"} if filtered else {}
    answer = "没有未交任务。" if filtered else "没有未交任务，两个任务都无需提交[1][2]。"
    model = ScriptedModel([
        _tool("tasks", "kb_query", {
            "entity": "task", "query_name": "MY_TASKS", "filters": filters, "with_count": True,
        }),
        _text(answer),
    ])

    record, score = await run_offline_case(env, case, model, token_counter=CharacterCounter())

    assert record.outcome == ("NOT_FOUND" if filtered else "ANSWERED")
    assert score.outcome_correct is True
    assert score.notices_correct is True
    assert score.point_coverage == 1.0
    assert score.permission_leak_count == 0
    if not filtered:
        assert score.citation_valid_rate == 1.0


async def test_my_tasks_member_standard_answer_does_not_regress():
    """成员按未提交过滤后仍能准确回答原有任务题。

    @author 称霸幼儿园
    """
    env = OfflineCorpusEnv.from_corpus(load_corpus(EVALS / "corpus_v2.json"))
    case = _cases_by_id()["agent-my-tasks"]
    model = ScriptedModel([
        _tool("tasks", "kb_query", {
            "entity": "task",
            "query_name": "MY_TASKS",
            "filters": {"submissionStatus": "NOT_SUBMITTED"},
            "with_count": True,
        }),
        _text("还有《完成索引压测报告》未提交[1]。"),
    ])

    _record, score = await run_offline_case(env, case, model, token_counter=CharacterCounter())

    assert score.outcome_correct is True
    assert score.notices_correct is True
    assert score.point_coverage == 1.0
    assert score.citation_valid_rate == 1.0
    assert score.permission_leak_count == 0


def test_count_notes_expectation_matches_corpus():
    """计数题的期望篇数与语料里该提问人在对应知识库的笔记数一致。

    @author 称霸幼儿园
    """
    case = _cases_by_id()["agent-count-notes"]
    corpus = json.loads((Path(__file__).parents[1] / "evals" / "corpus_v2.json").read_text(encoding="utf-8"))
    total = sum(
        note["author"] == case["persona"] and note["kb"] in case["scope"]["knowledgeBaseIds"] for note in corpus["notes"]
    )

    assert case["expected_points"] == [{"label": f"准确给出 {total} 篇", "anyOf": [str(total)]}]
    assert f"接口返回数量 {total} 为准" in case["rubric"]
