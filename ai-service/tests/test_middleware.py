"""中间件顺序与异常传播单元测试。

@author 称霸幼儿园
"""

import pytest

from harness.middleware import HarnessMiddleware, Hook, MiddlewareChain, MiddlewareContext
from tests.conftest import make_run


class Recorder(HarnessMiddleware):
    def __init__(self, name, calls, error=None):
        self.name = name
        self.calls = calls
        self.error = error

    async def handle(self, context: MiddlewareContext):
        self.calls.append((self.name, context.hook, context.payload))
        if self.error is not None:
            raise self.error


async def test_middlewares_observe_the_same_payload_in_order():
    """全部中间件按注册顺序观察同一挂载点与原始载荷。

    @author 称霸幼儿园
    """
    calls = []
    chain = MiddlewareChain([Recorder("first", calls), Recorder("second", calls), Recorder("third", calls)])

    await chain.invoke(Hook.BEFORE_MODEL, make_run(), "original")

    assert [item[0] for item in calls] == ["first", "second", "third"]
    assert all(item[1] == Hook.BEFORE_MODEL and item[2] == "original" for item in calls)


async def test_middleware_exception_stops_later_middlewares():
    """中间件异常直接交给运行生命周期，后续中间件不再执行。

    @author 称霸幼儿园
    """
    calls = []
    chain = MiddlewareChain([
        Recorder("first", calls, RuntimeError("stop")),
        Recorder("second", calls),
    ])

    with pytest.raises(RuntimeError, match="stop"):
        await chain.invoke(Hook.AFTER_ACT, make_run())

    assert [item[0] for item in calls] == ["first"]
