"""运行收束判断、证据停滞统计与逐轮提示。

@author 称霸幼儿园
"""

from harness.models import RunContext

WRAP_UP_HINT = "请使用本次运行已经获得的证据直接作答，不再调用业务工具；没有直接相关证据时调用 report_not_found。"
NO_PROGRESS_HINT = "上一轮没有新增证据，请更换方法或参数。"


def wrap_up_reason(run: RunContext) -> str | None:
    """按固定顺序返回最后一轮原因，未到线时返回空值。

    :param run: 当前运行
    :return: 既有预算或无进展错误类别
    """
    if run.elapsed_s >= run.runtime.wall_clock_s:
        return "BUDGET_WALL_CLOCK"
    if run.model_turns >= run.runtime.model_turns - 1:
        return "BUDGET_MODEL_TURNS"
    if run.tool_calls >= run.runtime.tool_calls:
        return "BUDGET_TOOL_CALLS"
    if run.stalled_rounds >= 3:
        return "NO_PROGRESS"
    return None


def record_action_progress(run: RunContext) -> None:
    """按工作区证据条数更新连续无新证据轮数。

    :param run: 已完成一轮工具观察的当前运行
    """
    evidence_count = len(run.workspace.evidence)
    if evidence_count > run.evidence_seen:
        run.stalled_rounds = 0
    else:
        run.stalled_rounds += 1
    run.evidence_seen = evidence_count


def turn_notes(run: RunContext, reason: str | None) -> list[str]:
    """从当前状态生成位于消息末尾的收束或停滞提示。

    :param run: 当前运行
    :param reason: 本轮收束原因
    :return: 至多一条模型提示
    """
    if reason is not None:
        return [WRAP_UP_HINT]
    if run.stalled_rounds > 0:
        return [NO_PROGRESS_HINT]
    return []
