"""上下文构建、历史、思考计量与清单测试。

@author 称霸幼儿园
"""

import json

import pytest

from core.config import HarnessRuntimeSettings
from harness.context.builder import ContextBuilder, TiktokenCounter
from harness.models import (
    ActionStatus,
    ChatMessage,
    EvidenceItem,
    HistoryCitation,
    Observation,
    ToolCall,
    ToolExchange,
)
from tests.conftest import CharacterCounter, make_catalog, make_run


async def test_history_is_sent_in_full():
    """六十条历史全部按原顺序完整携带。

    @author 称霸幼儿园
    """
    history = [
        ChatMessage(role="user" if index % 2 == 0 else "assistant", content=f"历史{index}：" + "事" * 400)
        for index in range(60)
    ]
    run = make_run(history=history)

    result = await ContextBuilder(CharacterCounter()).build(run, [])

    expected = [f"{item.role}: {item.content}" for item in history]
    assert [message["content"] for message in result.messages[1:-1]] == expected
    entries = [item for item in result.manifest.entries if item.source_type == "history"]
    assert [item.content for item in entries] == expected
    assert all(item.transform == "ORIGINAL" for item in entries)


async def test_newline_dense_history_is_counted_once():
    """含大量换行的历史完整携带，计数次数只随清单条目数增长。

    @author 称霸幼儿园
    """

    class RecordingCounter(TiktokenCounter):
        """记录真实分词器的调用次数。"""

        calls = 0

        def count(self, content: str) -> int:
            """累计调用次数并计数。"""
            self.calls += 1
            return super().count(content)

    content = "x" + "\n" * 5987
    counter = RecordingCounter()

    result = await ContextBuilder(counter).build(make_run(history=[ChatMessage(role="user", content=content)]), [])

    assert result.messages[1]["content"] == f"user: {content}"
    assert counter.calls == len(result.manifest.entries) + 2


async def test_history_citation_numbers_are_marked_as_expired():
    """带引用的历史回答附来源标题，并说明编号只对当时有效。

    @author 称霸幼儿园
    """
    citations = [HistoryCitation(index=1, title="来源标题"), HistoryCitation(index=2, title=None)]
    run = make_run(history=[ChatMessage(role="assistant", content="旧回答[1][2]", citations=citations)])

    result = await ContextBuilder(CharacterCounter()).build(run, [])

    content = result.messages[1]["content"]
    assert content.startswith("assistant: 旧回答[1][2]\n")
    assert "这条回答里的编号只对当时有效：[1] 来源标题、[2] 未命名来源。" in content
    assert content.endswith("本轮只能引用本轮工具结果的 evidenceId。")


@pytest.mark.parametrize(
    ("reasoning_format", "passthrough", "carried"),
    [
        ("reasoning_content", "original", True),
        ("reasoning_content", "none", False),
        ("reasoning_content", "empty", False),
        ("none", "original", False),
    ],
)
async def test_reasoning_is_counted_only_when_passed_back(reasoning_format, passthrough, carried):
    """只有原样回传的思考进入消息并计入用量。

    @author 称霸幼儿园
    """
    snapshot = make_catalog(reasoning_format=reasoning_format, reasoning_passthrough=passthrough)
    run = make_run(model_snapshot=snapshot)
    exchange = ToolExchange(
        calls=[ToolCall(call_id="c1", name="search", arguments={})],
        observations=[Observation(call_id="c1", tool_name="search", status=ActionStatus.SUCCESS, content="结果")],
    )
    run.tool_exchanges = [exchange]
    plain = await ContextBuilder(CharacterCounter()).build(run, [])
    exchange.reasoning = "思" * 8000

    result = await ContextBuilder(CharacterCounter()).build(run, [])

    assistant = next(message for message in result.messages if message["role"] == "assistant")
    assert ("reasoning_content" in assistant) is carried
    assert (result.token_count - plain.token_count >= 8000) is carried
    assert carried or result.token_count == plain.token_count


async def test_system_prompt_does_not_contain_remaining_budget_or_hints():
    """系统提示不包含剩余轮数、剩余次数或逐轮提示。

    @author 称霸幼儿园
    """
    run = make_run(runtime=HarnessRuntimeSettings(model_turns=5, tool_calls=10))
    run.model_turns = 4
    run.tool_calls = 9
    builder = ContextBuilder(CharacterCounter())

    first = await builder.build(run, [])
    second = await builder.build(run, [])

    assert first.messages[0]["content"] == second.messages[0]["content"]
    system = first.messages[0]["content"]
    assert "modelTurnsRemaining" not in system
    assert "toolCallsRemaining" not in system
    assert '"hints"' not in system


async def test_workspace_evidence_is_not_injected_before_question():
    """工具登记的证据只随对应 tool 消息进入上下文，不在问题前单独注入。"""
    run = make_run()
    run.workspace.add_evidence([
        EvidenceItem(
            evidence_id="e1",
            source_type="note",
            source_id="note:1#2",
            content="不应单独注入的正文",
            version="7",
            permission_basis="成员",
        )
    ])
    result = await ContextBuilder(CharacterCounter()).build(run, [])

    assert all("不应单独注入的正文" not in str(message.get("content")) for message in result.messages)
    assert all(entry.source_type != "note" for entry in result.manifest.entries)


async def test_manifest_does_not_contain_access_token():
    """清单字段与运行表示不保存用户令牌。"""
    run = make_run()
    run.workspace.add_evidence([
        EvidenceItem(evidence_id="e1", source_type="note", source_id="1", content="正文")
    ])

    result = await ContextBuilder(CharacterCounter()).build(run, [])

    assert "secret-user-token" not in repr(run)
    assert "secret-user-token" not in json.dumps(result.manifest.model_dump(mode="json"), ensure_ascii=False)


async def test_context_sends_tool_definitions_only_in_tools_parameter():
    """工具 JSON 不拼进系统提示，清单保留引用记录，上下文预算只计一份。"""
    run = make_run(["search"])
    tools = [
        {
            "type": "function",
            "function": {"name": "search", "description": "搜索", "parameters": {"type": "object"}},
        }
    ]

    result = await ContextBuilder(CharacterCounter()).build(run, tools)

    system = result.messages[0]["content"]
    tool_layer = next(item for item in result.manifest.entries if item.source_type == "tools")
    assert '"name": "search"' not in system
    assert result.tools == tools
    assert tool_layer.transform == "REFERENCE"
    assert tool_layer.token_count == len(json.dumps(tools, ensure_ascii=False))
    assert result.token_count == len(json.dumps(result.messages, ensure_ascii=False)) + len(
        json.dumps(tools, ensure_ascii=False)
    )
