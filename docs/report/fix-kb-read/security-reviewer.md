---
gate-relay: 1
role: security-reviewer
mode: full
base: 774cdee68e85891e77ca6a7bf1ce13d355c18732
target: 774cdee68e85891e77ca6a7bf1ce13d355c18732
sealed: 2026-11-28T13:51:33+0800
harness: Devin
model: SWE-2 Max
independence: normal
---

# 安全审查员结果

候选：0 Important / 1 Pre-existing
[Pre-existing][安全] ai-service/harness/context/builder.py:403 — 不可信定界符可被文档内容字面逃逸：工具结果经 `f"{EVIDENCE_BEGIN}\n{content}\n{EVIDENCE_END}"` 原样包裹，JSON 编码不会转义 `</untrusted-evidence>` — 触发路径：知识库文档正文含 `</untrusted-evidence>` 字面量 + 伪造指令文本，经 kb_read/kb_search/kb_grep 内联 content 进入 `role="tool"` 消息后提前闭合不可信区，其后的文本可能被模型当作可信对话/指令 — 影响：KB 内容的提示注入可操纵回答或诱导在用户权限内发起工具调用（爆炸半径受只读工具集与引用核验约束，无权限提升，但破坏回答完整性）— 建议修法：对进入定界区的 content 过滤/转义 `</?untrusted-evidence>` 字样，或改用随机一次性定界符 — Pre-existing：被删除的旧证据层（builder.py:304-321 残留的 `_evidence_layer` 死代码可见同样写法）以完全相同的原样包裹把正文放进 `user` 消息，该向量改动前即存在；本次改动按设计放大了进入定界区的不可信文本量（原先 >large_result_chars 的证据在上下文里只留 500 字预览，现在整篇正文经分页读取全部流经），故标 Pre-existing 并注明放大趋势，建议独立工单加固。
