"""使用固定种子的随机工具流程检查上下文分配不变式。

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
from tests.conftest import CharacterCounter, make_run

MAX_COUNTS = 400


class _BoundedCounter(CharacterCounter):
    """计数次数超过上限时终止，防止分配逻辑反复试算。"""

    def __init__(self):
        self.calls = 0

    def count(self, content: str) -> int:
        """累计计数并返回字符数。"""
        self.calls += 1
        assert self.calls <= MAX_COUNTS, "上下文计数次数超过上限"
        return super().count(content)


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
    thinking = rng.choice([0, 0, 300, 1500, 4000])
    for _ in range(rng.randint(1, 7)):
        parallel = rng.choice([1, 1, 2, 3, 4, 5, 6])
        if number + parallel > 16:
            break
        searching, calls, observations = rng.random() < 0.4, [], []
        for _ in range(parallel):
            number += 1
            name = "kb_search" if searching else "kb_read"
            content = (
                _search_result(number)
                if searching
                else _read_result(number, rng.choice([800, 2000, 2000]))
            )
            calls.append(
                ToolCall(call_id=f"c{number}", name=name, arguments={"q": str(number)})
            )
            observations.append(
                Observation(
                    call_id=f"c{number}",
                    tool_name=name,
                    status=ActionStatus.SUCCESS,
                    content=content,
                )
            )
        exchanges.append(
            ToolExchange(
                calls=calls,
                observations=observations,
                reasoning="思" * thinking or None,
            )
        )
    exchanges[-1].reasoning = (
        "思" * rng.choice([thinking, thinking, thinking, 9000, 14000]) or None
    )
    return exchanges


def _visible(text: str) -> int:
    """返回一条结果里模型能看到的正文字数，同时要求它是合法 JSON。"""
    value = json.loads(text)
    rows = value.get("results") if isinstance(value.get("results"), list) else [value]
    return sum(len(row.get("content") or "") for row in rows)


async def _build(exchanges: list[ToolExchange], history: list[ChatMessage]):
    """构建上下文并返回窗口、编译结果、可见正文和调用编号。"""
    run = make_run(tools=["kb_search"], history=history)
    run.tool_exchanges = exchanges
    result = await ContextBuilder(_BoundedCounter()).build(run, [])
    shown = {
        message["tool_call_id"]: _visible(
            message["content"][len(EVIDENCE_BEGIN) + 1 : -len(EVIDENCE_END) - 1]
        )
        for message in result.messages
        if message["role"] == "tool"
    }
    called = [
        call["id"]
        for message in result.messages
        for call in message.get("tool_calls", [])
    ]
    return run.runtime.context_tokens, result, shown, called


@pytest.mark.parametrize("block", range(8))
async def test_allocation_rules_hold_for_random_flows(block):
    """不超窗口、调用与结果成对、新结果不让旧结果、窗口空着不丢内容、历史不挤掉最近一轮。"""
    for seed in range(block * 50, block * 50 + 50):
        rng = random.Random(seed)
        exchanges = _exchanges(rng)
        history = [
            ChatMessage(
                role="user" if index % 2 == 0 else "assistant",
                content="史" * rng.choice([60, 700, 9000]),
            )
            for index in range(rng.choice([0, 0, 1, 6, 30]))
        ]
        window, result, shown, called = await _build(exchanges, history)
        rounds = [
            [
                (_visible(item.content), shown.get(item.call_id, 0))
                for item in exchange.observations
            ]
            for exchange in exchanges
        ]

        assert result.token_count <= window, seed
        assert called == list(shown), seed
        for index, newer in enumerate(rounds[1:], start=1):
            emptied = any(original and not visible for original, visible in newer)
            older_visible = any(
                visible for older in rounds[:index] for _original, visible in older
            )
            assert not (emptied and older_visible), (
                f"种子 {seed}：较新的结果被清空，较旧的还在"
            )
        lost = any(
            visible < original for items in rounds for original, visible in items
        )
        if lost and len(exchanges[-1].reasoning or "") <= 4000:
            assert window - result.token_count <= window // 4, (
                f"种子 {seed}：窗口空着却丢了内容"
            )
        if history:
            _window, _result, alone, _called = await _build(exchanges, [])
            latest = [item.call_id for item in exchanges[-1].observations]
            assert [item for item in latest if item in alone] == [
                item for item in latest if item in shown
            ], seed
            if sum(alone.get(item, 0) for item in latest) >= 2000:
                assert sum(shown.get(item, 0) for item in latest), (
                    f"种子 {seed}：历史挤掉了最近一轮的正文"
                )
