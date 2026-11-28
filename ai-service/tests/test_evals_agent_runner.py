"""离线语料环境与端到端 Agent 评测运行器单元测试（经真实 Harness 循环与八个工具）。

@author 称霸幼儿园
"""

import json
from pathlib import Path

from evals.run_agent_eval import OfflineCorpusEnv, run_offline_case, run_offline_suite
from evals.seed import load_corpus
from harness.context.builder import TiktokenCounter
from harness.models import ModelChunk, ToolCall
from indexing.parsers.pdf_render import render_pdf_pages_in_process
from models.scripted import ScriptedModel, ScriptStep
from tests.conftest import CharacterCounter

EVALS = Path(__file__).resolve().parents[1] / "evals"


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
    """构造 NOT_FOUND 终态工具调用步骤。"""
    return _tool("finish-nf", "agent_finish", {"outcome": "NOT_FOUND", "citations": []})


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
            raw = tool_msg["content"].split("\n", 1)[1].rsplit("\n", 1)[0].split("\n完整结果引用: ")[0]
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
