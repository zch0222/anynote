"""Harness 循环确定性测试。

@author 称霸幼儿园
"""

import asyncio
import json

import httpx
import pytest

from agents import load_agent
from core.config import HarnessRuntimeSettings
from harness.action.registry import ToolOutput, ToolRegistry, ToolSpec
from harness.events import EventBus
from harness.models import ChatMessage, EvidenceItem, ModelChunk, RunOutcome, RunState, TokenUsage, ToolCall
from models.catalog import ModelCatalogSnapshot
from models.openai_compatible import OpenAICompatibleAdapter
from models.scripted import ScriptedModel, ScriptStep
from tests.conftest import collect_events, make_catalog, make_harness, make_run
from tests.test_action import SearchArgs
from tests.test_models import snapshot as model_snapshot


def visible(events):
    return [event for event in events if not event.type.startswith("trace.")]


def _assert_final_tools(call: dict, run) -> None:
    """断言收束轮只保留当前 Agent 的终态工具。"""
    names = [item["function"]["name"] for item in call["tools"]]
    expected = [run.agent.terminal_tool] if run.agent.terminal_tool else []
    assert names == expected


def _tool_sse(name: str, arguments: dict | str) -> bytes:
    """构造包含一次工具调用的 OpenAI SSE 响应。"""
    payload = {
        "choices": [{
            "delta": {
                "tool_calls": [{
                    "index": 0,
                    "id": f"call-{name}",
                    "type": "function",
                    "function": {"name": name, "arguments": (
                        arguments if isinstance(arguments, str) else json.dumps(arguments, ensure_ascii=False)
                    )},
                }],
            },
        }],
    }
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\ndata: [DONE]\n\n".encode()


async def test_normal_completion_emits_ordered_events_and_usage():
    """正常完成产生文本、状态、用量和完成事件。"""
    model = ScriptedModel(
        [
            ScriptStep(
                [
                    ModelChunk(text_delta="你好"),
                    ModelChunk(
                        text_delta="，世界",
                        usage=TokenUsage(prompt_tokens=4, completion_tokens=2, total_tokens=6, known=True),
                        finish=True,
                    ),
                ]
            )
        ]
    )
    run = make_run()
    all_events = await collect_events(make_harness(model), run)
    assert [event.seq for event in all_events] == list(range(1, len(all_events) + 1))
    events = visible(all_events)
    assert [event.type for event in events] == [
        "run.started",
        "state",
        "usage",
        "state",
        "text.delta",
        "state",
        "run.finished",
    ]
    assert run.state == RunState.COMPLETED
    assert run.outcome == RunOutcome.ANSWERED
    assert run.answer == "你好，世界"
    assert run.usage.total_tokens == 6


async def test_invalid_tool_arguments_are_observed_then_corrected():
    """参数错误写回观察后，下一轮可完成回答。"""
    registry = ToolRegistry()

    async def handler(_args, _action):
        return ToolOutput("ok")

    registry.register(
        ToolSpec("search", "搜索", "搜索", SearchArgs, handler)
    )
    model = ScriptedModel(
        [
            ScriptStep([ModelChunk(tool_calls=[ToolCall(call_id="c1", name="search", arguments={"query": 1})])]),
            ScriptStep([ModelChunk(text_delta="已修正", finish=True)]),
        ]
    )
    events = visible(await collect_events(make_harness(model, registry), make_run(["search"])))
    assert [event.type for event in events].count("state") == 3
    finished = next(event for event in events if event.type == "tool.finished")
    assert finished.data["errorCategory"] == "INVALID_ARGUMENTS"
    assert events[-1].data["outcome"] == "ANSWERED"
    assert model.calls[1]["tools"][0]["function"]["name"] == "search"


async def test_tool_timeout_returns_to_model():
    """工具超时产生分类事件，模型可换路径完成。"""
    registry = ToolRegistry()

    async def slow(_args, _action):
        await asyncio.sleep(1)
        return ToolOutput("late")

    registry.register(ToolSpec("search", "搜索", "搜索", SearchArgs, slow, timeout_s=0.005))
    model = ScriptedModel(
        [
            ScriptStep([ModelChunk(tool_calls=[ToolCall(call_id="c1", name="search", arguments={"query": "q"})])]),
            ScriptStep([ModelChunk(text_delta="已处理超时", finish=True)]),
        ]
    )
    events = visible(await collect_events(make_harness(model, registry), make_run(["search"])))
    timeout = next(event for event in events if event.type == "tool.finished")
    assert timeout.data["errorCategory"] == "TOOL_TIMEOUT"
    assert events[-1].data["state"] == "COMPLETED"


def _context_tokens(events) -> list[int]:
    """返回每次模型调用前编译出的上下文用量。"""
    return [event.data["attributes"]["manifest"]["tokenCount"] for event in events if event.type == "trace.context"]


async def test_context_limit_comes_from_provider_and_allows_equal_usage():
    """用量等于供应商上限时正常调用，超过一个 token 就停止且不调用模型。

    @author 称霸幼儿园
    """

    async def execute(limit: int):
        model = ScriptedModel([ScriptStep([ModelChunk(text_delta="回答", finish=True)])])
        run = make_run(model_snapshot=make_catalog(limit))
        return run, model, await collect_events(make_harness(model), run)

    _run, _model, events = await execute(500000)
    used = _context_tokens(events)[0]
    run, model, _events = await execute(used)
    assert (run.outcome, len(model.calls)) == (RunOutcome.ANSWERED, 1)

    run, model, events = await execute(used - 1)

    assert (run.state, run.outcome) == (RunState.FAILED, RunOutcome.FAILED)
    assert model.calls == []
    error = next(event for event in events if event.type == "error")
    assert error.data == {
        "category": "BUDGET_CONTEXT_TOKENS",
        "retryable": False,
        "message": "当前会话内容过长，请新建会话后继续",
    }


async def test_context_limit_stops_after_tool_round_without_dropping_history():
    """工具结果使用量超限时停止运行，清单仍含全部历史与结果，不再调用模型。

    @author 称霸幼儿园
    """
    registry = ToolRegistry()

    async def handler(_args, _action):
        return ToolOutput("结" * 1500)

    registry.register(ToolSpec("search", "搜索", "搜索", SearchArgs, handler))
    model = ScriptedModel(
        [ScriptStep([ModelChunk(tool_calls=[ToolCall(call_id="c1", name="search", arguments={"query": "q"})])])]
    )
    history = [ChatMessage(role="user", content=f"历史{index}" + "事" * 200) for index in range(5)]
    run = make_run(["search"], history=history, model_snapshot=make_catalog(3000))

    events = await collect_events(make_harness(model, registry), run)

    assert len(model.calls) == 1
    assert run.error_category == "BUDGET_CONTEXT_TOKENS"
    assert _context_tokens(events)[0] <= 3000 < _context_tokens(events)[1]
    entries = [event for event in events if event.type == "trace.context"][1].data["attributes"]["manifest"]["entries"]
    assert [entry["sourceType"] for entry in entries].count("history") == 5
    assert [entry["sourceType"] for entry in entries].count("tool_result") == 1


async def test_missing_model_binding_fails_before_model_call():
    """主模型没有绑定供应商时按模型不可用失败。

    @author 称霸幼儿园
    """
    model = ScriptedModel([])
    run = make_run(model_snapshot=ModelCatalogSnapshot(version="0:0"))

    await collect_events(make_harness(model), run)

    assert run.error_category == "MODEL_UNAVAILABLE"
    assert model.calls == []


async def test_wall_clock_exhaustion_fails_with_error():
    """时长到线后最后一轮没有正文时以失败终态结束，不继续调用模型。"""
    registry = ToolRegistry()

    async def handler(_args, _action):
        return ToolOutput("ok")

    registry.register(ToolSpec("search", "搜索", "搜索", SearchArgs, handler))
    model = ScriptedModel(
        [ScriptStep([ModelChunk(tool_calls=[ToolCall(call_id="c1", name="search", arguments={"query": "q"})])])]
    )
    runtime = HarnessRuntimeSettings(wall_clock_s=1e-9)
    events = visible(await collect_events(make_harness(model, registry), make_run(["search"], runtime)))
    error = next(event for event in events if event.type == "error")
    assert error.data["category"] == "BUDGET_WALL_CLOCK"
    assert error.data["message"] == "本次运行已达到处理上限"
    assert events[-1].data["outcome"] == "FAILED"
    assert len(model.calls) == 1


async def test_rounds_without_new_evidence_keep_business_tools():
    """连续五轮没有新证据时不收束，第六轮仍可检索到证据并作答。

    @author 称霸幼儿园
    """
    registry = ToolRegistry()
    executed = 0

    async def handler(_args, _action):
        nonlocal executed
        executed += 1
        if executed <= 5:
            return ToolOutput("没有命中")
        return ToolOutput("命中", evidence=[EvidenceItem(
            evidence_id="E1", source_type="note", source_id="note:1", content="目标内容",
        )])

    registry.register(ToolSpec("search", "搜索", "搜索", SearchArgs, handler))
    model = ScriptedModel([
        *[_query_step(index) for index in range(1, 7)],
        ScriptStep([ModelChunk(text_delta="找到目标内容", finish=True)]),
    ])
    run = make_run(["search"])

    events = await collect_events(make_harness(model, registry), run)

    assert run.outcome == RunOutcome.ANSWERED
    assert run.answer == "找到目标内容"
    assert executed == 6
    assert all("search" in [item["function"]["name"] for item in call["tools"]] for call in model.calls)
    model_traces = [event for event in events if event.type == "trace.model"]
    assert [event.data["attributes"]["wrapUp"] for event in model_traces] == [None] * 7


async def test_knowledge_repeated_argument_errors_can_still_be_corrected():
    """知识检索连续三轮参数错误后仍可改正参数，取得证据并带引用作答。

    @author 称霸幼儿园
    """
    model = ScriptedModel([
        *[ScriptStep([ModelChunk(tool_calls=[
            ToolCall(call_id=f"bad-{index}", name="search", arguments={"query": index}),
        ])]) for index in range(3)],
        _query_step(1),
        ScriptStep([ModelChunk(text_delta="已找到[1]", finish=True)]),
    ])
    run = make_run()
    run.agent = load_agent("knowledge-retrieval").model_copy(update={"tools": ["search"]})

    events = await collect_events(make_harness(model, _evidence_registry()), run)

    finished = [event.data["errorCategory"] for event in events if event.type == "tool.finished"]
    assert finished == ["INVALID_ARGUMENTS"] * 3 + [None]
    assert run.outcome == RunOutcome.ANSWERED
    assert run.answer == "已找到[1]"
    assert run.answer_notices == []
    assert all(call["messages"][-1]["role"] == "tool" for call in model.calls[1:])


async def test_broken_argument_json_is_returned_to_model_and_corrected():
    """参数 JSON 不完整时运行继续，模型收到标准错误，改正后取得证据并作答。

    @author 称霸幼儿园
    """
    replies = [
        _tool_sse("search", '{"query": "笔记"'),
        _tool_sse("search", {"query": "笔记"}),
        'data: {"choices":[{"delta":{"content":"已找到"}}]}\n\ndata: [DONE]\n\n'.encode(),
    ]
    bodies = []

    def model_handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, content=replies[len(bodies) - 1])

    model = OpenAICompatibleAdapter(
        lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(model_handler), timeout=timeout)
    )
    run = make_run(["search"])
    run.model_snapshot = model_snapshot()

    events = await collect_events(make_harness(model, _evidence_registry()), run)

    finished = [event.data["errorCategory"] for event in events if event.type == "tool.finished"]
    assert finished == ["INVALID_ARGUMENTS", None]
    assert (run.outcome, run.answer) == (RunOutcome.ANSWERED, "已找到")
    call, observation = bodies[1]["messages"][-2:]
    assert call["tool_calls"][0]["function"]["arguments"] == "{}"
    assert "Invalid JSON: EOF while parsing an object" in observation["content"]
    assert not any(event.type == "error" for event in events)


@pytest.mark.parametrize(("name", "shown"), [("", "unknown"), ("find", "find")], ids=["缺失", "不存在"])
async def test_unusable_tool_name_is_returned_to_model_and_corrected(name, shown):
    """工具名缺失或不存在时运行继续，模型收到可用工具列表，改正后取得证据并作答。

    :param name: 模型给出的工具名
    :param shown: 用户事件和回传消息里的工具名
    @author 称霸幼儿园
    """
    replies = [
        _tool_sse(name, {"query": "笔记"}),
        _tool_sse("search", {"query": "笔记"}),
        'data: {"choices":[{"delta":{"content":"已找到"}}]}\n\ndata: [DONE]\n\n'.encode(),
    ]
    bodies = []

    def model_handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, content=replies[len(bodies) - 1])

    model = OpenAICompatibleAdapter(
        lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(model_handler), timeout=timeout)
    )
    run = make_run(["search"])
    run.model_snapshot = model_snapshot()

    events = await collect_events(make_harness(model, _evidence_registry()), run)

    finished = [(event.data["name"], event.data["errorCategory"]) for event in events if event.type == "tool.finished"]
    assert finished == [(shown, "NOT_FOUND"), ("search", None)]
    assert (run.outcome, run.answer) == (RunOutcome.ANSWERED, "已找到")
    call, observation = bodies[1]["messages"][-2:]
    assert call["tool_calls"][0]["function"]["name"] == shown
    assert "Input should be 'search'" in observation["content"]
    assert not any(event.type == "error" for event in events)


async def test_terminal_tool_with_broken_arguments_still_reports_not_found():
    """未找到终态工具不读取参数，参数损坏时照常交付未找到。

    @author 称霸幼儿园
    """
    content = _tool_sse("report_not_found", "{")
    model = OpenAICompatibleAdapter(lambda timeout: httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _request: httpx.Response(200, content=content)), timeout=timeout,
    ))
    run = make_run()
    run.agent = load_agent("knowledge-retrieval").model_copy(update={"tools": []})
    run.model_snapshot = model_snapshot()
    run.scope_summary = "默认范围"

    await collect_events(make_harness(model), run)

    assert run.outcome == RunOutcome.NOT_FOUND
    assert run.answer == "未找到相关内容。已查询范围：默认范围"


async def test_caller_cancellation_stops_model_and_finishes_cancelled():
    """调用方取消会中断模型等待并产生取消终态。"""
    model = ScriptedModel([ScriptStep(delay_s=10)])
    run = make_run()
    harness = make_harness(model)
    bus = EventBus(run.run_id)
    task = asyncio.create_task(harness.run(run, bus))
    await asyncio.sleep(0.01)
    task.cancel()
    await task
    await bus.close()
    events = visible([event async for event in bus.events()])
    assert events[-1].data["outcome"] == "CANCELLED"
    assert run.state == RunState.CANCELLED
    assert model.calls


async def test_reasoning_events_emitted_to_user_view():
    """思考增量与结束事件进入用户视图，增量拼接等于思考全文。"""
    model = ScriptedModel(
        [
            ScriptStep(
                [
                    ModelChunk(reasoning_delta="先想一下"),
                    ModelChunk(reasoning_delta="再想一下"),
                    ModelChunk(text_delta="答案", finish=True),
                ]
            )
        ]
    )
    run = make_run()
    events = visible(await collect_events(make_harness(model), run))
    deltas = [e for e in events if e.type == "reasoning.delta"]
    finished = [e for e in events if e.type == "reasoning.finished"]
    assert "".join(e.data["delta"] for e in deltas) == "先想一下再想一下"
    assert {e.data["id"] for e in deltas} == {finished[0].data["id"]}
    assert len(finished) == 1
    assert finished[0].data["status"] == "done"
    assert finished[0].data["durationMs"] >= 0
    assert any(e.type == "text.delta" for e in events)


async def test_step_note_emitted_for_tool_turn_text():
    """结构化模式下工具轮的过程说明整段发出。"""
    from harness.models import AgentDefinition

    registry = ToolRegistry()

    async def handler(_args, _action):
        return ToolOutput(content="结果")

    registry.register(
        ToolSpec(
            name="noop_tool",
            summary="无操作",
            description="测试工具",
            args_model=SearchArgs,
            handler=handler,
        )
    )
    agent = AgentDefinition(
        **{
            **make_run().agent.model_dump(),
            "tools": ["noop_tool"],
            "terminal_tool": None,
        }
    )
    model = ScriptedModel(
        [
            ScriptStep(
                [
                    ModelChunk(reasoning_delta="想想"),
                    ModelChunk(
                        tool_calls=[
                            ToolCall(call_id="c1", name="noop_tool", arguments={"query": "q"}),
                        ]
                    ),
                    ModelChunk(
                        text_delta="先看看目录",
                        finish=True,
                    ),
                ]
            ),
            ScriptStep(
                [
                    ModelChunk(text_delta="最终回答", finish=True),
                ]
            ),
        ]
    )
    run = make_run()
    run.agent = agent
    harness = make_harness(model, registry=registry)
    events = visible(await collect_events(harness, run))
    notes = [e for e in events if e.type == "step.note"]
    assert len(notes) == 1
    assert notes[0].data["text"] == "先看看目录"
    assert "id" in notes[0].data


async def test_tool_target_and_result_projection():
    """工具事件带对象标签与结果摘要，名称只取自可见证据。"""
    from harness.models import EvidenceItem

    registry = ToolRegistry()

    async def handler(_args, _action):
        return ToolOutput(
            content="结果",
            evidence=[
                EvidenceItem(
                    evidence_id="E1",
                    source_type="note",
                    source_id="note:12",
                    content="正文",
                    title="复习提纲",
                    kb_id=3,
                    kb_name="课程库",
                    locator={"heading": "2.1"},
                )
            ],
        )

    registry.register(
        ToolSpec(
            name="kb_search",
            summary="检索知识库",
            description="测试工具",
            args_model=SearchArgs,
            handler=handler,
        )
    )
    model = ScriptedModel(
        [
            ScriptStep(
                [
                    ModelChunk(
                        tool_calls=[
                            ToolCall(call_id="c1", name="kb_search", arguments={"query": "期末复习"}),
                        ],
                        finish=True,
                    ),
                ]
            ),
            ScriptStep(
                [
                    ModelChunk(text_delta="最终回答", finish=True),
                ]
            ),
        ]
    )
    from harness.models import AgentDefinition

    agent = AgentDefinition(
        **{
            **make_run().agent.model_dump(),
            "tools": ["kb_search"],
            "terminal_tool": None,
        }
    )
    run = make_run()
    run.agent = agent
    events = visible(await collect_events(make_harness(model, registry=registry), run))
    started = [e for e in events if e.type == "tool.started"][0]
    finished = [e for e in events if e.type == "tool.finished"][0]
    assert started.data["target"] == {"label": "期末复习", "resolved": True}
    assert finished.data["target"] == {"label": "期末复习", "resolved": True}
    assert finished.data["result"]["count"] == 1
    item = finished.data["result"]["items"][0]
    assert item["ref"] == "note:12"
    assert item["title"] == "复习提纲"
    assert item["kbName"] == "课程库"


async def test_tool_result_count_uses_diagnostics():
    """结果计数优先取工具诊断（kb_read 字数），取不到时回退本次调用登记的证据条数。"""
    from harness.models import EvidenceItem

    registry = ToolRegistry()

    async def read_handler(_args, _action):
        return ToolOutput(
            content="正文",
            evidence=[
                EvidenceItem(
                    evidence_id="E1",
                    source_type="note",
                    source_id="note:12",
                    content="正文",
                    title="复习提纲",
                )
            ],
            diagnostics={"chars": 5300},
        )

    async def plain_handler(_args, _action):
        return ToolOutput(content="结果", diagnostics={"unknown": 1})

    registry.register(
        ToolSpec(name="kb_read", summary="阅读原文", description="测试工具",
                  args_model=SearchArgs, handler=read_handler)
    )
    registry.register(
        ToolSpec(name="kb_search", summary="检索知识库", description="测试工具",
                  args_model=SearchArgs, handler=plain_handler)
    )
    model = ScriptedModel(
        [
            ScriptStep(
                [
                    ModelChunk(tool_calls=[
                        ToolCall(call_id="c1", name="kb_read", arguments={"query": "x"}),
                    ], finish=True),
                ]
            ),
            ScriptStep(
                [
                    ModelChunk(tool_calls=[
                        ToolCall(call_id="c2", name="kb_search", arguments={"query": "y"}),
                    ], finish=True),
                ]
            ),
            ScriptStep(
                [
                    ModelChunk(text_delta="最终回答", finish=True),
                ]
            ),
        ]
    )
    from harness.models import AgentDefinition

    agent = AgentDefinition(
        **{
            **make_run().agent.model_dump(),
            "tools": ["kb_read", "kb_search"],
            "terminal_tool": None,
        }
    )
    run = make_run()
    run.agent = agent
    events = visible(await collect_events(make_harness(model, registry=registry), run))
    results = {e.data["id"]: e.data["result"] for e in events if e.type == "tool.finished"}
    assert results["c1"]["count"] == 5300
    assert results["c2"]["count"] == 0
    assert results["c2"]["items"] == []



def _evidence_registry(on_call=None):
    """构造每次调用都登记新证据的测试工具。

    :param on_call: 每次执行工具时先调用的回调
    """
    registry = ToolRegistry()
    counter = 0

    async def handler(_args, _action):
        nonlocal counter
        counter += 1
        if on_call is not None:
            on_call()
        return ToolOutput(
            content=f"结果{counter}",
            evidence=[EvidenceItem(
                evidence_id=f"E{counter}",
                source_type="note",
                source_id=f"note:{counter}",
                content=f"新证据{counter}",
            )],
        )

    registry.register(ToolSpec("search", "搜索", "搜索", SearchArgs, handler))
    return registry


def _query_step(index: int, *, prefix: str = "page") -> ScriptStep:
    """构造参数高度相似的一次查询轮。"""
    query = "相同前缀" * 30 + f"-{prefix}-{index}"
    return ScriptStep([ModelChunk(tool_calls=[ToolCall(
        call_id=f"call-{index}", name="search", arguments={"query": query},
    )])])


async def test_similar_calls_with_new_evidence_complete_all_six_rounds():
    """相似参数连续六轮都有新证据时不收束并正常作答。

    @author 称霸幼儿园
    """
    model = ScriptedModel([
        *[_query_step(index) for index in range(1, 7)],
        ScriptStep([ModelChunk(text_delta="六轮证据已读完", finish=True)]),
    ])
    run = make_run(["search"])

    events = await collect_events(make_harness(model, _evidence_registry()), run)

    assert run.outcome == RunOutcome.ANSWERED
    assert len(model.calls) == 7
    assert sum(event.type == "tool.finished" for event in events) == 6
    assert not any(event.type == "error" for event in events)


async def test_twenty_rounds_with_new_evidence_are_not_cut_off():
    """连续二十轮都有新证据时不收束，业务工具全程可用且全部执行。

    @author 称霸幼儿园
    """
    model = ScriptedModel([
        *[_query_step(index) for index in range(1, 21)],
        ScriptStep([ModelChunk(text_delta="二十轮证据已读完", finish=True)]),
    ])
    run = make_run(["search"])

    events = await collect_events(make_harness(model, _evidence_registry()), run)

    assert run.outcome == RunOutcome.ANSWERED
    assert run.answer == "二十轮证据已读完"
    assert run.tool_calls == 20
    assert len(run.workspace.evidence) == 20
    assert all("search" in [item["function"]["name"] for item in call["tools"]] for call in model.calls)
    model_traces = [event for event in events if event.type == "trace.model"]
    assert len(model_traces) == 21
    assert all(event.data["attributes"]["wrapUp"] is None for event in model_traces)


async def test_wall_clock_limit_uses_one_final_answer_turn_with_terminal_tools():
    """第二轮工具执行后时长到线，第三轮只保留终态工具并记录收束原因。

    @author 称霸幼儿园
    """
    model = ScriptedModel([
        _query_step(1),
        _query_step(2),
        ScriptStep([ModelChunk(text_delta="根据已有证据作答", finish=True)]),
    ])
    run = make_run(["search"])

    def expire_after_second_search():
        if len(run.workspace.evidence) == 1:
            run.monotonic_started -= run.runtime.wall_clock_s

    events = await collect_events(make_harness(model, _evidence_registry(expire_after_second_search)), run)

    assert run.outcome == RunOutcome.ANSWERED
    assert len(model.calls) == 3
    _assert_final_tools(model.calls[-1], run)
    model_traces = [event for event in events if event.type == "trace.model"]
    assert [event.data["attributes"]["wrapUp"] for event in model_traces] == [None, None, "BUDGET_WALL_CLOCK"]


async def test_final_turn_tool_call_is_not_executed_and_uses_wrap_up_reason():
    """最后一轮只返回工具调用时工具不执行，以收束原因失败。

    @author 称霸幼儿园
    """
    model = ScriptedModel([_query_step(1)])
    run = make_run(["search"], HarnessRuntimeSettings(wall_clock_s=1e-9))

    events = await collect_events(make_harness(model, _evidence_registry()), run)

    error = next(event for event in events if event.type == "error")
    _assert_final_tools(model.calls[0], run)
    assert run.tool_calls == 0
    assert run.outcome == RunOutcome.FAILED
    assert error.data["category"] == "BUDGET_WALL_CLOCK"


async def test_twenty_parallel_calls_are_all_executed():
    """同一轮二十次并发调用全部执行，下一轮仍可使用业务工具。

    @author 称霸幼儿园
    """
    registry = ToolRegistry()

    async def handler(_args, _action):
        return ToolOutput("ok")

    registry.register(ToolSpec("search", "搜索", "搜索", SearchArgs, handler))
    calls = [ToolCall(call_id=f"c{index}", name="search", arguments={"query": str(index)}) for index in range(20)]
    model = ScriptedModel([
        ScriptStep([ModelChunk(tool_calls=calls)]),
        ScriptStep([ModelChunk(text_delta="已处理全部结果", finish=True)]),
    ])
    run = make_run(["search"])

    events = await collect_events(make_harness(model, registry), run)

    assert run.outcome == RunOutcome.ANSWERED
    assert run.tool_calls == 20
    assert len(model.calls) == 2
    assert model.calls[-1]["tools"][0]["function"]["name"] == "search"
    action_trace = next(event for event in events if event.type == "trace.action")
    actions = action_trace.data["attributes"]["actions"]
    assert [item["status"] for item in actions] == ["SUCCESS"] * 20
    assert events[-1].data["toolCalls"] == 20


async def test_knowledge_final_turn_requests_terminal_tool_and_delivers_not_found():
    """时长到线后请求体只含 report_not_found，并交付固定文案和查询范围。

    @author 称霸幼儿园
    """
    registry = ToolRegistry()

    async def search_handler(_args, _action):
        return ToolOutput("same")

    registry.register(ToolSpec("search", "搜索", "搜索", SearchArgs, search_handler))
    bodies = []

    def model_handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if "tools" not in body:
            return httpx.Response(400)
        if len(bodies) == 1:
            run.monotonic_started -= run.runtime.wall_clock_s
            return httpx.Response(200, content=_tool_sse("search", {"query": "q"}))
        return httpx.Response(200, content=_tool_sse("report_not_found", {}))

    model = OpenAICompatibleAdapter(
        lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(model_handler), timeout=timeout)
    )
    run = make_run(["search"])
    run.agent = load_agent("knowledge-retrieval").model_copy(update={"tools": ["search"]})
    run.model_snapshot = model_snapshot()
    run.scope_summary = "默认范围"

    events = await collect_events(make_harness(model, registry), run)

    assert [item["function"]["name"] for item in bodies[-1]["tools"]] == ["report_not_found"]
    assert "没有直接相关证据时调用 report_not_found" in bodies[-1]["messages"][-1]["content"]
    assert run.outcome == RunOutcome.NOT_FOUND
    assert run.answer == "未找到相关内容。已查询范围：默认范围"
    assert events[-1].data["answerNotices"] == []
