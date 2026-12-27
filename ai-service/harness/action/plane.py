"""工具行动面：校验、身份绑定、策略、执行与观察。

@author 称霸幼儿园
"""

import asyncio
import time

from pydantic import BaseModel, ValidationError

from harness.action.policy import BoundAction, ReadOnlyActionPolicy
from harness.action.preview import structured_preview
from harness.action.registry import ToolOutput, ToolRegistry, ToolSpec
from harness.models import (
    ActionErrorCategory,
    ActionResult,
    ActionStatus,
    Observation,
    RunContext,
    ToolCall,
)


class ToolExecutionError(RuntimeError):
    """工具主动声明的分类错误。"""

    def __init__(
        self,
        category: ActionErrorCategory,
        message: str = "",
        retryable: bool = False,
    ):
        super().__init__(message)
        self.category = category
        self.retryable = retryable


class FatalActionError(RuntimeError):
    """不可降级的工具错误，行动面不吞掉，由循环直接结束运行。

    @author 称霸幼儿园
    """

    def __init__(self, category: str, message: str = ""):
        super().__init__(message)
        self.category = category


class ActionPlane:
    """统一执行模型发起的工具请求。

    @author 称霸幼儿园
    """

    def __init__(self, registry: ToolRegistry, policy: ReadOnlyActionPolicy | None = None):
        self._registry = registry
        self._policy = policy or ReadOnlyActionPolicy()

    async def execute(self, run: RunContext, call: ToolCall) -> ActionResult:
        """执行一次工具调用并返回分类结果。

        :param run: 当前运行
        :param call: 模型工具请求
        :return: 行动结果
        """
        started = time.monotonic()
        spec = self._registry.get(call.name)
        if spec is None:
            result = self._failure(call, ActionErrorCategory.NOT_FOUND, started)
            result.content = self._unknown_tool_error(run, call.name)
            return result
        try:
            arguments = self._validated(spec, call)
        except ValidationError as error:
            result = self._failure(call, ActionErrorCategory.INVALID_ARGUMENTS, started)
            result.content = error.json()
            return result
        action = BoundAction(
            run_id=run.run_id,
            agent_version=run.agent.version,
            access_token=run.access_token,
            tool=spec,
            arguments=arguments,
            scope=run.request.scope,
            model_snapshot=run.model_snapshot,
            runtime=run.runtime,
            workspace=run.workspace,
            ocr_enabled=run.ocr_enabled,
            call_id=call.call_id,
        )
        policy = self._policy.evaluate(run, action)
        if not policy.allowed:
            result = self._failure(call, ActionErrorCategory.PERMISSION_DENIED, started)
            result.content = policy.reason or "DENIED"
            return result
        try:
            output = await asyncio.wait_for(
                spec.handler(arguments, action),
                timeout=spec.timeout_s or run.runtime.tool_timeout_s,
            )
            return ActionResult(
                call_id=call.call_id,
                tool_name=call.name,
                status=ActionStatus.PARTIAL if output.partial else ActionStatus.SUCCESS,
                content=output.content,
                duration_ms=self._duration(started),
                evidence=output.evidence or [],
                visuals=output.visuals or [],
                diagnostics=output.diagnostics or {},
            )
        except TimeoutError:
            return self._failure(call, ActionErrorCategory.TOOL_TIMEOUT, started, retryable=True)
        except ToolExecutionError as error:
            result = self._failure(call, error.category, started, retryable=error.retryable)
            result.content = str(error)
            return result
        except (asyncio.CancelledError, FatalActionError):
            raise
        except Exception:
            return self._failure(call, ActionErrorCategory.INTERNAL, started)

    def observe(self, run: RunContext, result: ActionResult) -> Observation:
        """将完整行动结果压缩成可写回状态的观察。

        超过展示长度时，JSON 对象结果压成同一长度内的结构化预览，正文列表优先保留定位并收缩正文，
        其他列表逐级保留条目前缀；非 JSON 结果按 ``large_result_preview_chars`` 截取。观察记下本次调用登记的证据编号。

        :param run: 当前运行
        :param result: 完整行动结果
        :return: 紧凑观察
        """
        content = result.content
        limit = self._full_result_chars(run, result.tool_name)
        if len(content) > limit:
            content = structured_preview(content, limit) or content[: run.runtime.large_result_preview_chars]
        run.workspace.add_evidence(result.evidence)
        for attachment in result.visuals:
            run.workspace.put_visual(attachment)
        observation = Observation(
            call_id=result.call_id,
            tool_name=result.tool_name,
            status=result.status,
            content=content,
            error_category=result.error_category,
            retryable=result.retryable,
            duration_ms=result.duration_ms,
            evidence_ids=[item.evidence_id for item in result.evidence],
            visuals=[item.meta for item in result.visuals],
            diagnostics=result.diagnostics,
        )
        run.observations.append(observation)
        return observation

    def _full_result_chars(self, run: RunContext, tool_name: str) -> int:
        """返回观察中原样保留结果的字符上限：工具声明值与运行参数取较大值。

        :param run: 当前运行
        :param tool_name: 工具名
        :return: 字符上限
        """
        spec = self._registry.get(tool_name)
        declared = spec.full_result_chars if spec is not None else None
        return max(run.runtime.large_result_chars, declared or 0)

    def _unknown_tool_error(self, run: RunContext, name: str) -> str:
        """构造工具不存在时的标准校验报错，列出本次运行可用的工具。

        :param run: 当前运行
        :param name: 模型给出的工具名
        :return: 与参数错误格式一致的报错
        """
        tools = [repr(item) for item in run.agent.tools if self._registry.get(item) is not None]
        expected = f"{', '.join(tools[:-1])} or {tools[-1]}" if len(tools) > 1 else "".join(tools)
        return ValidationError.from_exception_data("ToolCall", [
            {"type": "literal_error", "loc": ("name",), "input": name, "ctx": {"expected": expected}},
        ]).json()

    @staticmethod
    def _validated(spec: ToolSpec, call: ToolCall) -> BaseModel:
        """按工具参数模型校验本次调用。

        :param spec: 工具定义
        :param call: 模型工具请求
        :return: 校验后的参数
        """
        if call.raw_arguments is not None:
            return spec.args_model.model_validate_json(call.raw_arguments)
        return spec.args_model.model_validate(call.arguments)

    @staticmethod
    def _duration(started: float) -> int:
        return int((time.monotonic() - started) * 1000)

    @staticmethod
    def _failure(
        call: ToolCall,
        category: ActionErrorCategory,
        started: float,
        retryable: bool = False,
    ) -> ActionResult:
        return ActionResult(
            call_id=call.call_id,
            tool_name=call.name,
            status=ActionStatus.FAILED,
            error_category=category,
            retryable=retryable,
            duration_ms=ActionPlane._duration(started),
        )
