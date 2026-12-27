"""知识检索回答的引用核对、结果标注与退回说明。

@author 称霸幼儿园
"""

from harness.models import EvidenceItem, RunContext, RunOutcome
from harness.verdict import ModelReply, Verdict, VerificationIssue

from agents.knowledge_retrieval.citations import AnswerScan, scan_answer


def check_answer(run: RunContext, reply: ModelReply, repair_exhausted: bool = False) -> Verdict:
    """核对正文与引用编号，并在最后一次核对时确定标注。

    :param run: 当前知识检索运行
    :param reply: 模型本轮回复
    :param repair_exhausted: 是否已用完唯一一次退回机会
    :return: 回答核对结论
    """
    if reply.not_found:
        return Verdict(outcome=RunOutcome.NOT_FOUND, answer=_not_found_answer(run.scope_summary))
    answer = reply.text.strip()
    parsed = scan_answer(answer)
    diagnostics = parsed.trace_attributes()
    if not answer:
        return _empty_answer(run, parsed, repair_exhausted)
    evidence = run.workspace.evidence
    if not evidence and run.tool_calls > 0:
        notices = ["UNSOURCED"]
        if parsed.indices:
            notices.append("CITATIONS_REMOVED")
        return Verdict(
            outcome=RunOutcome.NOT_FOUND,
            answer=answer,
            answer_notices=notices,
            diagnostics=diagnostics,
        )
    if not evidence:
        return Verdict(
            outcome=RunOutcome.ANSWERED,
            answer=answer,
            answer_notices=["NOT_FROM_KNOWLEDGE"],
            diagnostics=diagnostics,
        )

    citations, invalid = _valid_citations(parsed, evidence)
    issues = _citation_issues(citations, invalid)
    notices = []
    if repair_exhausted:
        if not citations:
            notices.append("UNSOURCED")
        if invalid:
            notices.append("CITATIONS_REMOVED")
    return Verdict(
        outcome=RunOutcome.ANSWERED,
        answer=answer,
        citations=citations,
        issues=issues,
        answer_notices=notices,
        diagnostics=diagnostics,
        problem=_repair_hint(issues, evidence) if issues and not repair_exhausted else None,
    )


def _empty_answer(run: RunContext, parsed: AnswerScan, repair_exhausted: bool) -> Verdict:
    """构造空回复结论，保留既有缺失来源核对顺序。"""
    evidence = run.workspace.evidence
    issues = []
    if evidence:
        issues.append(VerificationIssue(code="MISSING_CITATION", detail="回答用到了工具结果，但没有标注来源"))
    issues.append(VerificationIssue(code="EMPTY_ANSWER", detail="回答正文为空"))
    return Verdict(
        outcome=RunOutcome.FAILED,
        issues=issues,
        diagnostics=parsed.trace_attributes(),
        problem=_repair_hint(issues, evidence) if not repair_exhausted else None,
    )


def _valid_citations(
    parsed: AnswerScan,
    evidence: list[EvidenceItem],
) -> tuple[list[tuple[int, EvidenceItem, str | None]], list[int]]:
    """返回存在的唯一引用编号与不存在的编号。"""
    evidence_by_id = {item.evidence_id: item for item in evidence}
    citations = []
    invalid = set()
    seen = set()
    for index in parsed.indices:
        item = evidence_by_id.get(f"E{index}")
        if item is None:
            invalid.add(index)
        elif index not in seen:
            snippet = item.content or None if item.structured else _highlight_snippet(item)
            citations.append((index, item, snippet))
            seen.add(index)
    return citations, sorted(invalid)


def _citation_issues(
    citations: list[tuple[int, EvidenceItem, str | None]],
    invalid: list[int],
) -> list[VerificationIssue]:
    """把无效编号和缺失来源整理为结构化问题。"""
    issues = []
    if invalid:
        details = "；".join(f"[{index}] 对应的证据 E{index} 不存在" for index in invalid)
        issues.append(VerificationIssue(code="INVALID_CITATION", detail=details, indices=invalid))
    if not citations:
        issues.append(VerificationIssue(code="MISSING_CITATION", detail="回答用到了工具结果，但没有标注来源"))
    return issues


def _repair_hint(issues: list[VerificationIssue], evidence: list[EvidenceItem]) -> str:
    """把一次核对问题整理成给模型的退回说明。"""
    lines = ["上一次回答没有通过校验，请修改后重新提交："]
    for issue in issues:
        if issue.code == "INVALID_CITATION":
            lines.extend(f"- [{index}] 不存在：本次运行没有证据 E{index}，请删除或改成正确的编号。" for index in issue.indices)
        elif issue.code == "MISSING_CITATION":
            available = "、".join(f"[{item.evidence_id[1:]}]" for item in evidence[:10])
            if len(evidence) > 10:
                available += f"；共 {len(evidence)} 条证据，仅列前 10 条"
            lines.append(f"- 回答用到了工具结果，但没有标注来源。可以引用的证据：{available}。在用到对应证据的句子后写 [n]。")
        elif issue.code == "EMPTY_ANSWER":
            lines.append("- 回答为空，请重新给出回答。")
    return "\n".join(lines)


def _highlight_snippet(item: EvidenceItem) -> str | None:
    """返回检索提供的来源片段。

    :param item: 已授权证据
    :return: 检索高亮片段或空值
    """
    highlight = (item.retrieval or {}).get("highlight")
    if not isinstance(highlight, str) or not highlight:
        return None
    return highlight


def _not_found_answer(scope_summary: str | None) -> str:
    """生成既有未找到结果文案。

    :param scope_summary: 检索范围摘要
    :return: 未找到结果文案
    """
    return f"未找到相关内容。已查询范围：{scope_summary or '默认范围'}"
