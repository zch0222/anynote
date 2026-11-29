"""Playwright 验收编排与推理输出探测里纯函数的单元测试（不连真实栈、不调模型）。

@author 称霸幼儿园
"""

import pytest
from evals import run_realstack_e2e as e2e
from evals.realstack import RealstackError
from evals.run_reasoning_probe import summarize_stream, with_reasoning_format
from evals.scripted_provider import PROCESS_REASONING
from harness.models import ModelChunk
from models.catalog import LogicalModelMapping, ModelCatalogSnapshot

FIRST = "".join(PROCESS_REASONING[0])
SECOND = "".join(PROCESS_REASONING[1])


def test_playwright_env_enables_only_the_requested_group(monkeypatch):
    """环境变量只打开指定用例组的开关，并写入 web 与检索引擎地址。"""
    monkeypatch.setenv("E2E_AGENT_RETRIEVAL", "1")
    env = e2e.playwright_env("process", "http://localhost:3107", "http://127.0.0.1:9200")
    assert env["E2E_BASE_URL"] == "http://localhost:3107"
    assert env["E2E_AGENT_PROCESS"] == "1"
    assert "E2E_AGENT_RETRIEVAL" not in env and "E2E_AGENT_CONTENT_INLINE" not in env
    assert env["E2E_ES_URL"] == "http://127.0.0.1:9200"
    with pytest.raises(RealstackError):
        e2e.playwright_env("unknown", "http://localhost:3107", "x")


def test_process_runs_split_each_three_turn_run():
    """过程展示脚本的请求记录按连续三轮切分为多次运行，不完整的运行单独保留。"""
    records = [
        {"marker": "M17PROCESS", "turn": 0}, {"marker": "M17PROCESS", "turn": 1}, {"marker": "M17PROCESS", "turn": 2},
        {"marker": None, "turn": 0},
        {"marker": "M17PROCESS", "turn": 0}, {"marker": "M17PROCESS", "turn": 1},
    ]
    runs = e2e.process_runs(records)
    assert [[item["turn"] for item in run] for run in runs] == [[0, 1, 2], [0, 1]]
    assert e2e.check_passthrough(records)["incompleteRuns"] == 1


def test_check_passthrough_expects_prior_turn_reasoning_only():
    """回传核对：每轮只带回此前各轮的思考全文；多带、少带或没有完整运行都不通过。"""
    good = [
        {"marker": "M17PROCESS", "turn": 0, "assistantReasoning": []},
        {"marker": "M17PROCESS", "turn": 1, "assistantReasoning": [FIRST]},
        {"marker": "M17PROCESS", "turn": 2, "assistantReasoning": [FIRST, SECOND]},
    ]
    result = e2e.check_passthrough(good)
    assert result == {"passed": True, "completeRuns": 1, "incompleteRuns": 0, "mismatches": []}
    doubled = [dict(item) for item in good]
    doubled[2]["assistantReasoning"] = [FIRST, SECOND, SECOND]
    assert e2e.check_passthrough(doubled) == {
        "passed": False, "completeRuns": 1, "incompleteRuns": 0,
        "mismatches": [[[], [FIRST], [FIRST, SECOND, SECOND]]],
    }
    assert e2e.check_passthrough([])["passed"] is False


def test_check_agent_runs_strict_only_when_expected_count_given():
    """给了期望条数时核对条数与每行内容；没给时只记录。"""
    rows = ["r1\tANSWERED\t2\t318", "r2\tANSWERED\t2\t402"]
    assert e2e.check_agent_runs(rows, 2)["passed"] is True
    assert e2e.check_agent_runs(rows, 3)["passed"] is False
    assert e2e.check_agent_runs(["r1\tANSWERED\t2\tNULL"], 1)["passed"] is False
    recorded = e2e.check_agent_runs(["r1\tNOT_FOUND\t0\tNULL"], None)
    assert recorded["passed"] is True and recorded["expected"] is None


def test_summarize_stream_and_reasoning_format_override():
    """流汇总区分思考与正文并识别正文里的思考标签；快照改写只动指定逻辑模型的推理格式。"""
    chunks = [
        ModelChunk(reasoning_delta="想一想"),
        ModelChunk(text_delta="你好"),
        ModelChunk(text_delta="<think>伪装"),
    ]
    summary = summarize_stream(chunks)
    assert summary["reasoningChars"] == 3 and summary["reasoningDeltas"] == 1
    assert summary["textChars"] == len("你好<think>伪装") and summary["thinkTagInText"] is True
    assert summarize_stream([ModelChunk(text_delta="直接回答")])["emitsReasoning"] is False

    snapshot = ModelCatalogSnapshot(version="1:0", logical_models={
        "agent_main": LogicalModelMapping(provider="p", model="m", reasoning_format="none"),
        "fast": LogicalModelMapping(provider="p", model="f"),
    })
    rewritten = with_reasoning_format(snapshot, "agent_main", "reasoning_content")
    assert rewritten.logical_models["agent_main"].reasoning_format == "reasoning_content"
    assert rewritten.logical_models["fast"].reasoning_format == "none"
    assert snapshot.logical_models["agent_main"].reasoning_format == "none"
    assert with_reasoning_format(snapshot, "missing", "reasoning") is snapshot


def test_process_runs_interrupted_run_then_complete_run_split_correctly():
    """中断的 [0,1] 与紧跟的完整 [0,1,2] 被切成两次运行，完整运行参与回传核对。"""
    records = [
        {"marker": "M17PROCESS", "turn": 0, "assistantReasoning": []},
        {"marker": "M17PROCESS", "turn": 1, "assistantReasoning": [FIRST]},
        {"marker": "M17PROCESS", "turn": 0, "assistantReasoning": []},
        {"marker": "M17PROCESS", "turn": 1, "assistantReasoning": [FIRST]},
        {"marker": "M17PROCESS", "turn": 2, "assistantReasoning": [FIRST, SECOND]},
    ]
    runs = e2e.process_runs(records)
    assert [[item["turn"] for item in run] for run in runs] == [[0, 1], [0, 1, 2]]
    result = e2e.check_passthrough(records)
    assert result["completeRuns"] == 1 and result["passed"] is True

    corrupted = records + [
        {"marker": "M17PROCESS", "turn": 0, "assistantReasoning": []},
        {"marker": "M17PROCESS", "turn": 1, "assistantReasoning": ["损坏的思考"]},
        {"marker": "M17PROCESS", "turn": 2, "assistantReasoning": [FIRST, SECOND]},
    ]
    result = e2e.check_passthrough(corrupted)
    assert result["completeRuns"] == 2 and result["passed"] is False and len(result["mismatches"]) == 1


def test_agent_runs_since_sql_scoped_to_new_rows(monkeypatch):
    """按组切分的落库核对：查询限定本组起始 id 之后且属于该供应商的新行。"""
    queries: list[str] = []

    def fake_sql(container, query):
        queries.append(query)
        if "MAX(id)" in query:
            return ["41"]
        return ["r1\tANSWERED\t2\t318"]

    monkeypatch.setattr(e2e, "sql", fake_sql)
    assert e2e.latest_agent_run_id("anynote-mysql") == 41
    rows = e2e.agent_runs_since("anynote-mysql", "m168-e2e-ab12", 41)
    assert rows == ["r1\tANSWERED\t2\t318"]
    scoped = queries[-1]
    assert "id > 41" in scoped and "m168-e2e-ab12" in scoped

    with pytest.raises(RealstackError, match="必须是整数"):
        e2e.agent_runs_since("anynote-mysql", "m168-e2e-ab12", "1; DROP TABLE a_agent_run")
    with pytest.raises(RealstackError, match="必须是整数"):
        e2e.agent_runs_since("anynote-mysql", "m168-e2e-ab12", True)


def test_summarize_stream_detects_split_think_tag_across_chunks():
    """think 标签跨相邻分块拼接后仍被识别。"""
    chunks = [ModelChunk(text_delta="<"), ModelChunk(text_delta="think"), ModelChunk(text_delta=">hi")]
    assert summarize_stream(chunks)["thinkTagInText"] is True


def test_execute_existing_backup_raises_before_any_gateway_request(tmp_path, monkeypatch):
    """E2E 绑定备份已存在时 execute 抛出固定文案，不发出任何网关请求、不创建超管。"""
    state_path = tmp_path / "state.json"
    state_path.write_text('{"accounts": {}, "kb": {}, "notes": {}}', encoding="utf-8")
    state_path.with_suffix(".e2e-binding.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(e2e, "wait_http", lambda *args, **kwargs: True)

    class FakeGateway:
        mysql_container = "anynote-mysql"

    monkeypatch.setattr(e2e, "create_temp_admin",
                        lambda *args: (_ for _ in ()).throw(AssertionError("不应创建超管")))
    with pytest.raises(RealstackError, match="发现未恢复的绑定备份"):
        e2e.execute(FakeGateway(), state_path, tmp_path / "report.json", ["process"], "http://localhost:3107")
