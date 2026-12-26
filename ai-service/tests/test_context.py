"""上下文构建、历史限额与清单测试。

@author 称霸幼儿园
"""

import json

from core.config import HarnessRuntimeSettings
from harness.context.builder import ContextBuilder
from harness.models import ChatMessage, EvidenceItem
from tests.conftest import CharacterCounter, make_run


async def test_history_is_capped_at_quarter_window_without_calling_another_model():
    """六十条历史只按窗口四分之一保留最近整条消息，不调用压缩模型。

    @author 称霸幼儿园
    """
    history = [
        ChatMessage(role="user" if index % 2 == 0 else "assistant", content=f"历史{index}：" + "事" * 400)
        for index in range(60)
    ]
    run = make_run(history=history)

    result = await ContextBuilder(CharacterCounter()).build(run, [])

    history_entries = [item for item in result.manifest.entries if item.source_type == "history"]
    assert sum(item.token_count for item in history_entries) <= run.runtime.context_tokens // 4
    assert all(item.transform == "ORIGINAL" for item in history_entries)
    history_messages = [
        message["content"] for message in result.messages
        if message["role"] == "user" and message["content"].startswith(("user: 历史", "assistant: 历史"))
    ]
    assert history_messages[-1].startswith("assistant: 历史59：")
    assert all("事" * 400 in content for content in history_messages)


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
