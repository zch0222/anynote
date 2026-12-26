"""中间件挂载点与顺序调用链。

@author 称霸幼儿园
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from harness.models import RunContext


class Hook(StrEnum):
    BEFORE_RUN = "before_run"
    AFTER_RUN = "after_run"
    AFTER_PREPARE = "after_prepare"
    BEFORE_MODEL = "before_model"
    AFTER_MODEL = "after_model"
    BEFORE_ACT = "before_act"
    AFTER_ACT = "after_act"
    BEFORE_STATE = "before_state"
    AFTER_VERIFY = "after_verify"


@dataclass
class MiddlewareContext:
    """一次挂载点调用的输入。

    @author 称霸幼儿园
    """

    run: RunContext
    hook: Hook
    payload: Any = None
    events: Any = None


class HarnessMiddleware:
    """只观察和准备运行数据的中间件基类。

    @author 称霸幼儿园
    """

    async def handle(self, context: MiddlewareContext) -> None:
        """处理一个挂载点。

        :param context: 挂载点输入
        """


class MiddlewareChain:
    """按注册顺序执行中间件。

    @author 称霸幼儿园
    """

    def __init__(self, middlewares: list[HarnessMiddleware] | None = None, events: Any = None):
        self._middlewares = middlewares or []
        self._events = events

    async def invoke(self, hook: Hook, run: RunContext, payload: Any = None) -> None:
        """依次调用指定挂载点。

        :param hook: 生命周期挂载点
        :param run: 当前运行
        :param payload: 当前阶段数据
        """
        for middleware in self._middlewares:
            context = MiddlewareContext(run=run, hook=hook, payload=payload, events=self._events)
            await middleware.handle(context)
