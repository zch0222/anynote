"""模型回复、退回修改与回答核对结论的数据结构。

@author 称霸幼儿园
"""

from dataclasses import dataclass, field
from typing import Any

from harness.models import EvidenceItem, RunOutcome, TokenUsage, ToolCall

EMPTY_OUTPUT_HINT = "本轮没有正文或工具调用，请直接回答或调用所需工具。"
EMPTY_MODEL_OUTPUT_MESSAGE = "模型没有返回内容，请重试"


@dataclass(frozen=True)
class ModelReply:
    """一次模型调用收集到的正文、工具调用与用量。

    @author 称霸幼儿园
    """

    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    not_found: bool = False
    usage: TokenUsage = field(default_factory=TokenUsage)


@dataclass(frozen=True)
class Revision:
    """退回后下一轮需要看到的上一版回答与原因。

    @author 称霸幼儿园
    """

    answer: str
    problem: str


@dataclass(frozen=True)
class VerificationIssue:
    """一项确定性的回答核对问题。

    @author 称霸幼儿园
    """

    code: str
    detail: str
    indices: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class Verdict:
    """Agent 对一次模型回复给出的最终核对结论。

    @author 称霸幼儿园
    """

    outcome: RunOutcome
    answer: str = ""
    citations: list[tuple[int, EvidenceItem, str | None]] = field(default_factory=list)
    issues: list[VerificationIssue] = field(default_factory=list)
    answer_notices: list[str] = field(default_factory=list)
    diagnostics: dict[str, Any] = field(default_factory=dict)
    problem: str | None = None

    @property
    def passed(self) -> bool:
        """返回是否存在核对问题。"""
        return not self.issues

    @property
    def repair_hint(self) -> str | None:
        """返回写入 Trace 的退回原因。"""
        return self.problem
