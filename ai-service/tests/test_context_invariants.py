"""使用固定种子的随机工具流程检查上下文只追加、不裁剪。

@author 称霸幼儿园
"""

import json
import random

import pytest

from harness.context.builder import ContextBuilder
from harness.context.policy import EVIDENCE_BEGIN, EVIDENCE_END
from harness.models import (
    ActionStatus,
    ChatMessage,
    Observation,
    ToolCall,
    ToolExchange,
)
from tests.conftest import CharacterCounter, make_catalog, make_run


def _dumps(value) -> str:
    """序列化测试工具结果。"""
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _search_result(number: int) -> str:
    """构造包含十条正文的检索结果。"""
    return _dumps(
        {
            "results": [
                {
                    "evidenceId": f"E{number}{index}",
                    "ref": f"note:{number}{index}",
                    "title": "命中",
                    "locator": {"startLine": 1},
                    "content": "搜" * 600,
                }
                for index in range(10)
            ],
            "notices": [],
        }
    )


def _read_result(number: int, size: int) -> str:
    """构造指定正文长度的文档读取结果。"""
    return _dumps(
        {
            "evidenceId": f"E{number}",
            "ref": f"note:{number}",
            "subtype": None,
            "title": "笔记",
            "locator": {"offset": 0},
            "content": "字" * size,
            "truncated": False,
            "nextOffset": None,
            "notices": [],
        }
    )


def _exchanges(rng: random.Random) -> list[ToolExchange]:
    """生成检索与阅读交替、并行数和思考长度不等的工具轮次。"""
    exchanges, number = [], 0
    for _ in range(rng.randint(1, 7)):
        parallel = rng.choice([1, 1, 2, 3, 4, 5, 6])
        if number + parallel > 16:
            break
        searching, calls, observations = rng.random() < 0.4, [], []
        for _ in range(parallel):
            number += 1
            name = "kb_search" if searching else "kb_read"
            content = _search_result(number) if searching else _read_result(number, rng.choice([800, 2000]))
            calls.append(ToolCall(call_id=f"c{number}", name=name, arguments={"q": str(number)}))
            observations.append(
                Observation(call_id=f"c{number}", tool_name=name, status=ActionStatus.SUCCESS, content=content)
            )
        thinking = rng.choice([0, 300, 1500, 14000])
        exchanges.append(ToolExchange(calls=calls, observations=observations, reasoning="思" * thinking or None))
    return exchanges


def _history(rng: random.Random) -> list[ChatMessage]:
    """生成条数和长度不等的会话历史。"""
    return [
        ChatMessage(role="user" if index % 2 == 0 else "assistant", content="史" * rng.choice([60, 700, 9000]))
        for index in range(rng.choice([0, 1, 6, 30]))
    ]


@pytest.mark.parametrize("block", range(4))
async def test_context_only_appends_across_rounds(block):
    """每加一轮工具交互，上一轮发出的消息原样成为新消息的前缀，历史、思考与结果全部完整。

    @author 称霸幼儿园
    """
    snapshot = make_catalog(reasoning_format="reasoning_content", reasoning_passthrough="original")
    for seed in range(block * 10, block * 10 + 10):
        rng = random.Random(seed)
        exchanges, history = _exchanges(rng), _history(rng)
        run = make_run(tools=["kb_search"], history=history, model_snapshot=snapshot)
        previous: list[dict] = []
        for size in range(len(exchanges) + 1):
            run.tool_exchanges = exchanges[:size]
            result = await ContextBuilder(CharacterCounter()).build(run, [])
            assert result.messages[: len(previous)] == previous, seed
            previous = result.messages

        shown_history = [item["content"] for item in previous[1 : 1 + len(history)]]
        assert shown_history == [f"{item.role}: {item.content}" for item in history], seed
        assistants = [item for item in previous if item["role"] == "assistant"]
        assert [item.get("reasoning_content") for item in assistants] == [item.reasoning for item in exchanges], seed
        shown = {item["tool_call_id"]: item["content"] for item in previous if item["role"] == "tool"}
        assert shown == {
            item.call_id: f"{EVIDENCE_BEGIN}\n{item.content}\n{EVIDENCE_END}"
            for exchange in exchanges
            for item in exchange.observations
        }, seed
        assert [call["id"] for item in assistants for call in item["tool_calls"]] == list(shown), seed
