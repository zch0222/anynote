"""收束原因与证据停滞统计的单元测试。

@author 称霸幼儿园
"""

import time

import pytest

from core.config import HarnessRuntimeSettings
from harness.models import EvidenceItem
from harness.stopping import record_action_progress, wrap_up_reason
from tests.conftest import make_run


def test_wall_clock_has_priority_over_other_wrap_up_reasons():
    """时长到线时优先返回时长原因，即使同时已连续停滞。

    @author 称霸幼儿园
    """
    run = make_run(runtime=HarnessRuntimeSettings(wall_clock_s=1))
    run.monotonic_started = time.monotonic() - 2
    run.stalled_rounds = 3

    assert wrap_up_reason(run) == "BUDGET_WALL_CLOCK"


@pytest.mark.parametrize(("stalled_rounds", "expected"), [(2, None), (3, "NO_PROGRESS")])
def test_wrap_up_reason_stops_after_three_stalled_rounds(stalled_rounds, expected):
    """连续三轮没有新证据才收束，两轮时继续。

    :param stalled_rounds: 连续无新证据轮数
    :param expected: 预期收束原因
    @author 称霸幼儿园
    """
    run = make_run()
    run.stalled_rounds = stalled_rounds

    assert wrap_up_reason(run) == expected


def test_wrap_up_reason_ignores_turn_and_call_counts():
    """轮次与工具调用计数只用于统计，再大也不触发收束。

    @author 称霸幼儿园
    """
    run = make_run()
    run.model_turns = 100
    run.tool_calls = 1000

    assert wrap_up_reason(run) is None


def test_action_progress_counts_only_rounds_without_new_evidence():
    """只有证据条数未增加时才累计停滞，新增证据会清零。

    @author 称霸幼儿园
    """
    run = make_run()
    run.workspace.add_evidence([
        EvidenceItem(evidence_id="E1", source_type="note", source_id="note:1", content="一")
    ])
    record_action_progress(run)
    assert run.stalled_rounds == 0

    for expected in (1, 2, 3):
        record_action_progress(run)
        assert run.stalled_rounds == expected

    run.workspace.add_evidence([
        EvidenceItem(evidence_id="E2", source_type="note", source_id="note:2", content="二")
    ])
    record_action_progress(run)
    assert run.stalled_rounds == 0
    assert run.evidence_seen == 2
