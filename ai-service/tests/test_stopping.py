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
    """时长到线时优先返回时长原因，即使其他上限也已达到。

    @author 称霸幼儿园
    """
    run = make_run(runtime=HarnessRuntimeSettings(wall_clock_s=1, model_turns=1, tool_calls=1))
    run.monotonic_started = time.monotonic() - 2
    run.model_turns = 1
    run.tool_calls = 1
    run.stalled_rounds = 3

    assert wrap_up_reason(run) == "BUDGET_WALL_CLOCK"


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("model_turns", 7, "BUDGET_MODEL_TURNS"),
        ("tool_calls", 16, "BUDGET_TOOL_CALLS"),
        ("stalled_rounds", 3, "NO_PROGRESS"),
    ],
)
def test_wrap_up_reason_uses_existing_error_categories(field, value, expected):
    """轮数、次数与连续停滞到线时返回各自既有错误类别。

    :param field: 要调整的运行状态字段
    :param value: 达到上限的状态值
    :param expected: 预期收束原因
    @author 称霸幼儿园
    """
    run = make_run()
    setattr(run, field, value)

    assert wrap_up_reason(run) == expected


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
