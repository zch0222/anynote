"""运行收束判断与逐轮提示。

@author 称霸幼儿园
"""

from harness.models import RunContext

WRAP_UP_HINT = "请使用本次运行已经获得的证据直接作答，不再调用业务工具；没有直接相关证据时调用 report_not_found。"


def wrap_up_reason(run: RunContext) -> str | None:
    """返回最后一轮的收束原因，未到线时返回空值。

    :param run: 当前运行
    :return: 时长预算错误类别
    """
    if run.elapsed_s >= run.runtime.wall_clock_s:
        return "BUDGET_WALL_CLOCK"
    return None


def turn_notes(reason: str | None) -> list[str]:
    """生成位于消息末尾的收束提示。

    :param reason: 本轮收束原因
    :return: 至多一条模型提示
    """
    return [WRAP_UP_HINT] if reason is not None else []
