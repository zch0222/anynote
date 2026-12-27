"""收束原因与逐轮提示的单元测试。

@author 称霸幼儿园
"""

import time

from core.config import HarnessRuntimeSettings
from harness.stopping import WRAP_UP_HINT, turn_notes, wrap_up_reason
from tests.conftest import make_run


def test_wrap_up_reason_reports_wall_clock_when_time_is_up():
    """已用时长达到上限时返回时长原因。

    @author 称霸幼儿园
    """
    run = make_run(runtime=HarnessRuntimeSettings(wall_clock_s=1))
    run.monotonic_started = time.monotonic() - 2

    assert wrap_up_reason(run) == "BUDGET_WALL_CLOCK"


def test_wrap_up_reason_ignores_turn_and_call_counts():
    """轮次与工具调用计数只用于统计，再大也不触发收束。

    @author 称霸幼儿园
    """
    run = make_run()
    run.model_turns = 100
    run.tool_calls = 1000

    assert wrap_up_reason(run) is None


def test_turn_notes_only_carry_wrap_up_hint_on_final_turn():
    """只有最后一轮附收束要求，其余轮次没有提示。

    @author 称霸幼儿园
    """
    assert turn_notes("BUDGET_WALL_CLOCK") == [WRAP_UP_HINT]
    assert turn_notes(None) == []
