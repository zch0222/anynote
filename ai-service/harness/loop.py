"""由收束、模型、行动与 Agent 核对组成的 Harness 循环。

@author 称霸幼儿园
"""

import asyncio

from core.errors import CONTEXT_TOO_LONG_MESSAGE, INTERNAL_ERROR_MESSAGE
from core.logger import get_logger
from harness.action.plane import ActionPlane, FatalActionError
from harness.action.registry import ToolRegistry
from harness.context.builder import ContextBuilder
from harness.events import EventBus
from harness.lifecycle import RunLifecycle, RunStopped
from harness.middleware import HarnessMiddleware, Hook, MiddlewareChain
from harness.models import (
    ActionErrorCategory,
    ActionResult,
    ActionStatus,
    RunContext,
    RunState,
    TokenUsage,
    ToolCall,
    ToolExchange,
)
from harness.stopping import record_action_progress, turn_notes, wrap_up_reason
from harness.trace.middleware import TraceMiddleware
from harness.verdict import ModelReply, Revision, Verdict
from harness.view.middleware import RunViewMiddleware
from models.base import ChatModel
from models.catalog import ModelError


class Harness:
    """执行模型轮、工具轮和一次退回修改。

    @author 称霸幼儿园
    """

    def __init__(
        self,
        model: ChatModel,
        registry: ToolRegistry | None = None,
        middlewares: list[HarnessMiddleware] | None = None,
        context_builder: ContextBuilder | None = None,
    ):
        self._model = model
        self._registry = registry or ToolRegistry()
        self._action = ActionPlane(self._registry)
        self._builder = context_builder or ContextBuilder()
        self._custom_middlewares = middlewares or []
        self._logger = get_logger(__name__)

    async def run(self, context: RunContext, events: EventBus) -> None:
        """运行到完成、失败或取消终态。

        :param context: 单次运行状态
        :param events: 运行事件总线
        """
        view = RunViewMiddleware(events, self._registry)
        context.process_view = view
        chain = MiddlewareChain(
            [*self._custom_middlewares, view, TraceMiddleware(events, view=view)],
            events=events,
        )
        lifecycle = RunLifecycle(context, events, chain, view)
        revision = None
        try:
            await lifecycle.start()
            context_limit = context.model_snapshot.context_max_tokens(context.logical_model)
            while True:
                self._check_cancelled(context)
                reason = wrap_up_reason(context)
                tools = self._tools(context, terminal_only=reason is not None)
                prepared = await self._builder.build(context, tools, turn_notes(context, reason), revision)
                await chain.invoke(Hook.AFTER_PREPARE, context, prepared)
                if prepared.token_count > context_limit:
                    raise RunStopped("BUDGET_CONTEXT_TOKENS", CONTEXT_TOO_LONG_MESSAGE)
                await chain.invoke(Hook.BEFORE_MODEL, context, prepared)
                if prepared.visual_dispatch is not None:
                    context.visual_dispatches.append(prepared.visual_dispatch)
                context.model_turns += 1
                reply = await self._call_model(context, prepared)
                await self._add_usage(context, events, reply.usage)
                await chain.invoke(Hook.AFTER_MODEL, context, self._model_payload(context, prepared, reply, reason))
                if reply.tool_calls and reason is None:
                    await chain.invoke(Hook.BEFORE_ACT, context, reply.tool_calls)
                    observations = await self._act(context, reply.tool_calls)
                    record_action_progress(context)
                    await chain.invoke(Hook.AFTER_ACT, context, observations)
                    revision = None
                    continue
                verdict = await self._check(context, chain, lifecycle, reply, reason)
                if verdict.problem is None or reason or context.revised:
                    await lifecycle.deliver(verdict, reason)
                    return
                context.revised = True
                revision = Revision(reply.text, verdict.problem)
                await lifecycle.transition(RunState.RUNNING)
        except asyncio.CancelledError:
            await lifecycle.cancel()
        except (RunStopped, ModelError) as error:
            await lifecycle.fail(error.category, error.message)
        except FatalActionError as error:
            await lifecycle.fail(error.category, INTERNAL_ERROR_MESSAGE)
        except Exception as error:
            self._logger.error(
                "Harness 运行异常 runId=%s type=%s",
                context.run_id,
                type(error).__name__,
                exc_info=True,
            )
            await lifecycle.fail("INTERNAL", INTERNAL_ERROR_MESSAGE)
        finally:
            await lifecycle.close()

    async def _call_model(self, context: RunContext, prepared) -> ModelReply:
        """收集一次模型回复，不提前交付未核对的正文。

        :param context: 当前运行
        :param prepared: 编译后的上下文
        :return: 模型回复
        """
        context.answer = ""
        text = []
        calls = []
        finish_calls = []
        usage = TokenUsage()
        view: RunViewMiddleware = context.process_view
        async for chunk in self._model.stream(
            context.logical_model,
            context.model_snapshot,
            prepared.messages,
            prepared.tools,
            context.runtime,
            bool(context.request.scope or context.workspace.evidence or context.tool_exchanges),
        ):
            self._check_cancelled(context)
            if chunk.retry_attempt is not None:
                await view.retry(context.model_turns, chunk.retry_attempt, chunk.reasoning_interrupted)
                continue
            if chunk.reasoning_delta:
                await view.note_reasoning(context, chunk.reasoning_delta)
            if chunk.text_delta:
                view.note_output(context.model_turns)
                text.append(chunk.text_delta)
            if chunk.usage:
                usage = usage.plus(chunk.usage)
            for call in chunk.tool_calls or []:
                if call.name == context.agent.terminal_tool:
                    finish_calls.append(call)
                else:
                    calls.append(call)
        await view.finish_reasoning(context.model_turns)
        reply_text = "".join(text)
        context.answer = reply_text
        if calls:
            if reply_text.strip():
                await view.note_step(context.model_turns, reply_text)
            return ModelReply(text=reply_text, tool_calls=calls, usage=usage)
        return ModelReply(text=reply_text, not_found=bool(finish_calls), usage=usage)

    async def _act(self, context: RunContext, calls: list[ToolCall]):
        """执行剩余额度内的工具，并把超出额度的调用写为失败观察。

        :param context: 当前运行
        :param calls: 本轮工具调用
        :return: 与调用顺序一致的观察结果
        """
        remaining = max(0, context.runtime.tool_calls - context.tool_calls)
        executed, skipped = calls[:remaining], calls[remaining:]
        results = list(await asyncio.gather(*(self._action.execute(context, call) for call in executed)))
        results.extend(
            ActionResult(
                call_id=call.call_id,
                tool_name=call.name,
                status=ActionStatus.FAILED,
                content="TOOL_CALLS_EXHAUSTED",
                error_category=ActionErrorCategory.INTERNAL,
                diagnostics={"reason": "TOOL_CALLS_EXHAUSTED"},
            )
            for call in skipped
        )
        context.tool_calls += len(executed)
        observations = [self._action.observe(context, result) for result in results]
        reasoning = context.process_view.reasoning_text(context.model_turns)
        context.tool_exchanges.append(
            ToolExchange(calls=list(calls), observations=observations, reasoning=reasoning or None)
        )
        return observations

    async def _check(
        self,
        context: RunContext,
        chain: MiddlewareChain,
        lifecycle: RunLifecycle,
        reply: ModelReply,
        reason: str | None,
    ) -> Verdict:
        """由当前 Agent 核对回复并发出核对 Trace。

        :param context: 当前运行
        :param chain: 中间件调用链
        :param lifecycle: 当前生命周期
        :param reply: 模型回复
        :param reason: 最后一轮收束原因
        :return: 核对结论
        """
        await lifecycle.transition(RunState.VERIFYING)
        verdict = context.agent.check(context, reply, repair_exhausted=context.revised or reason is not None)
        await chain.invoke(Hook.AFTER_VERIFY, context, verdict)
        return verdict

    def _tools(self, context: RunContext, terminal_only: bool = False) -> list[dict]:
        """返回当前轮工具定义，收束轮只保留无参数未找到终态工具。

        :param context: 当前运行
        :param terminal_only: 是否排除全部业务工具
        :return: 模型请求携带的工具定义
        """
        tools = [] if terminal_only else self._registry.definitions(context.agent.tools)
        if context.agent.terminal_tool:
            tools.append({
                "type": "function",
                "function": {
                    "name": context.agent.terminal_tool,
                    "description": "没有找到相关内容时结束本次运行。",
                    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
                },
            })
        return tools

    @staticmethod
    def _model_payload(context: RunContext, prepared, reply: ModelReply, reason: str | None) -> dict:
        """构造单轮模型 Trace 属性。"""
        return {
            "turn": context.model_turns,
            "textLength": len(reply.text),
            "toolCalls": len(reply.tool_calls),
            "usage": reply.usage.model_dump(mode="json", by_alias=True),
            "dispatchId": prepared.visual_dispatch.dispatch_id if prepared.visual_dispatch else None,
            "wrapUp": reason,
        }

    @staticmethod
    async def _add_usage(context: RunContext, events: EventBus, usage: TokenUsage) -> None:
        """累计并发出模型用量。"""
        context.usage = context.usage.plus(usage)
        await events.emit("usage", context.usage.model_dump(mode="json", by_alias=True))

    @staticmethod
    def _check_cancelled(context: RunContext) -> None:
        """在取消请求已到达时中断当前运行。"""
        if context.cancelled:
            raise asyncio.CancelledError()
