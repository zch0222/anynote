"""Harness 测试公共构造器。

@author 称霸幼儿园
"""

from core.config import HarnessRuntimeSettings
from harness.context.builder import ContextBuilder
from harness.events import EventBus
from harness.loop import Harness
from harness.models import AgentDefinition, RunContext, RunOutcome, RunRequest
from harness.verdict import EMPTY_OUTPUT_HINT, ModelReply, Verdict, VerificationIssue
from models.catalog import ModelCatalogSnapshot


class CharacterCounter:
    """测试用字符计数器。"""

    def count(self, content: str) -> int:
        return len(content)


def make_catalog(context_max_tokens: int = 500000, **mapping) -> ModelCatalogSnapshot:
    """构造主模型可用的模型目录。

    :param context_max_tokens: 供应商的上下文上限
    :param mapping: 主模型映射的其余字段
    :return: 模型目录快照
    """
    return ModelCatalogSnapshot(
        version="0:0",
        providers=[{
            "providerKey": "test-provider",
            "displayName": "测试供应商",
            "protocol": "openai_compatible",
            "baseUrl": "http://model.test",
            "apiKey": "sk-test",
            "models": ["test-model"],
            "dataEgressAllowed": True,
            "enabled": True,
            "contextMaxTokens": context_max_tokens,
        }],
        logicalModels={"agent_main": {"provider": "test-provider", "model": "test-model", **mapping}},
    )


def _check_test_answer(run: RunContext, reply: ModelReply, repair_exhausted: bool = False) -> Verdict:
    """核对测试最小契约的正文与空回复。"""
    if not reply.text.strip():
        issue = VerificationIssue(code="EMPTY_ANSWER", detail="回答正文为空")
        return Verdict(
            outcome=RunOutcome.FAILED,
            issues=[issue],
            problem=None if repair_exhausted else EMPTY_OUTPUT_HINT,
        )
    return Verdict(outcome=RunOutcome.ANSWERED, answer=reply.text.strip())


def _test_agent(tools: list[str] | None = None) -> AgentDefinition:
    """构造不依赖生产 Agent 的最小测试契约。"""
    return AgentDefinition(
        name="test-minimal",
        version="1",
        goal="测试 Harness 循环",
        instructions="按测试脚本作答。",
        check=_check_test_answer,
        tools=tools or [],
    )


def make_run(
    tools: list[str] | None = None,
    runtime: HarnessRuntimeSettings | None = None,
    history=None,
    model_snapshot: ModelCatalogSnapshot | None = None,
) -> RunContext:
    """构造一次假模型运行。

    :param tools: Agent 可用工具
    :param runtime: 测试预算与超时
    :param history: 会话历史
    :param model_snapshot: 模型目录快照
    :return: 运行上下文
    """
    request = RunRequest(run_id="run-test", input="测试问题", history=history or [])
    return RunContext(
        request=request,
        agent=_test_agent(tools),
        runtime=runtime or HarnessRuntimeSettings(),
        model_snapshot=model_snapshot or make_catalog(),
        access_token="secret-user-token",
    )


def make_harness(model, registry=None, middlewares=None) -> Harness:
    """构造使用字符计数的 Harness。

    :param model: 脚本化模型
    :param registry: 工具注册表
    :param middlewares: 自定义中间件
    :return: Harness 实例
    """
    return Harness(
        model,
        registry=registry,
        middlewares=middlewares,
        context_builder=ContextBuilder(CharacterCounter()),
    )


async def collect_events(harness: Harness, run: RunContext):
    """执行运行并收集全部事件。

    :param harness: Harness 实例
    :param run: 运行上下文
    :return: 事件列表
    """
    bus = EventBus(run.run_id, heartbeat_interval_s=0.01)
    await harness.run(run, bus)
    await bus.close()
    return [event async for event in bus.events()]
