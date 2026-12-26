"""运行生命周期、状态迁移与唯一终态事件。

@author 称霸幼儿园
"""

from core.errors import BUDGET_EXHAUSTED_MESSAGE, RUN_CANCELLED_MESSAGE
from harness.events import EventBus
from harness.middleware import Hook, MiddlewareChain
from harness.models import RunContext, RunOutcome, RunState
from harness.state import RunStateMachine
from harness.verdict import EMPTY_MODEL_OUTPUT_MESSAGE, Verdict
from harness.view.middleware import RunViewMiddleware


class RunStopped(RuntimeError):
    """以既有错误类别停止一次运行。

    @author 称霸幼儿园
    """

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category
        self.message = message


class RunLifecycle:
    """统一发出运行开始、状态、交付、失败、取消与完成事件。

    @author 称霸幼儿园
    """

    def __init__(
        self,
        run: RunContext,
        events: EventBus,
        chain: MiddlewareChain,
        view: RunViewMiddleware,
    ):
        self._run = run
        self._events = events
        self._chain = chain
        self._view = view
        self._machine = RunStateMachine()
        self._finished = False

    async def start(self) -> None:
        """执行开跑挂载点并发出开始与运行中状态。"""
        pre_run_error = None
        try:
            await self._chain.invoke(Hook.BEFORE_RUN, self._run)
        except Exception as error:
            pre_run_error = error
        await self._events.emit(
            "run.started",
            {
                "agent": self._run.agent.name,
                "agentVersion": self._run.agent.version,
                "model": self._run.request.model or self._run.agent.main_model,
                "scope": self._run.request.scope.model_dump(by_alias=True) if self._run.request.scope else None,
                "scopeSummary": self._run.scope_summary,
            },
        )
        if pre_run_error is not None:
            raise pre_run_error
        await self.transition(RunState.RUNNING)

    async def transition(self, target: RunState) -> None:
        """迁移状态并发出对应事件。

        :param target: 目标运行状态
        """
        payload = {"previousState": self._machine.state.value, "state": target.value}
        await self._chain.invoke(Hook.BEFORE_STATE, self._run, payload)
        self._machine.transition(target)
        self._run.state = target
        await self._events.emit("state", payload)

    async def deliver(self, verdict: Verdict, wrap_up: str | None) -> None:
        """交付核对后的回答，或以既有类别结束空回复。

        :param verdict: Agent 核对结论
        :param wrap_up: 最后一轮收束原因
        """
        if verdict.outcome == RunOutcome.FAILED:
            if wrap_up:
                await self.fail(wrap_up, BUDGET_EXHAUSTED_MESSAGE)
            else:
                await self.fail("EMPTY_MODEL_OUTPUT", EMPTY_MODEL_OUTPUT_MESSAGE)
            return
        self._run.answer = verdict.answer
        self._run.answer_notices = verdict.answer_notices
        self._run.outcome = verdict.outcome
        for index, item, snippet in verdict.citations:
            await self._events.emit(
                "citation",
                {
                    "index": index,
                    "evidenceId": item.evidence_id,
                    "sourceType": item.source_type,
                    "sourceId": item.source_id,
                    "title": item.title,
                    "locator": item.locator,
                    "snippet": snippet,
                    "stale": item.stale,
                    "authority": item.authority,
                    "kbId": item.kb_id,
                    "kbName": item.kb_name,
                    "permissionBasis": item.permission_basis,
                },
            )
        if self._run.answer:
            await self._events.emit("text.delta", {"delta": self._run.answer})
        await self.transition(RunState.COMPLETED)
        await self._finish()

    async def fail(self, category: str, message: str) -> None:
        """以失败终态发出错误与完成事件。

        :param category: 既有错误类别
        :param message: 已确认的错误文案
        """
        self._run.error_category = category
        self._run.error_message = message
        self._run.outcome = RunOutcome.FAILED
        if not self._machine.terminal:
            await self.transition(RunState.FAILED)
        await self._events.emit(
            "error",
            {"category": category, "retryable": False, "message": message},
        )
        await self._finish()

    async def cancel(self) -> None:
        """以取消终态发出错误与完成事件。"""
        self._run.cancel()
        self._run.outcome = RunOutcome.CANCELLED
        self._run.error_category = "CANCELLED"
        self._run.error_message = RUN_CANCELLED_MESSAGE
        if not self._machine.terminal:
            await self.transition(RunState.CANCELLED)
        await self._events.emit(
            "error",
            {"category": "CANCELLED", "retryable": False, "message": RUN_CANCELLED_MESSAGE},
        )
        await self._finish()

    async def close(self) -> None:
        """执行运行结束挂载点并释放临时图像与 PDF 字节。"""
        try:
            await self._chain.invoke(Hook.AFTER_RUN, self._run)
        finally:
            self._run.workspace.clear_transient()

    async def _finish(self) -> None:
        """补发过程收尾并保证本次运行只发一次完成事件。"""
        if self._finished:
            return
        self._finished = True
        await self._view.close(self._run)
        await self._events.emit("trace.dependencies", {"dependencies": self._view.dependencies(self._run)})
        await self._events.emit(
            "run.finished",
            {
                "state": self._run.state.value,
                "outcome": self._run.outcome.value if self._run.outcome else None,
                "evidence": [item.evidence_id for item in self._run.workspace.evidence],
                "answerNotices": self._run.answer_notices,
                "unfinished": [],
                "usage": self._run.usage.model_dump(mode="json", by_alias=True),
                "toolCalls": self._run.tool_calls,
                "firstOutputMs": self._view.first_output_ms(self._run),
                "visualDispatches": [
                    item.model_dump(mode="json", by_alias=True)
                    for item in self._run.visual_dispatches
                ],
            },
        )
