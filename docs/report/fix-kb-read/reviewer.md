---
gate-relay: 1
role: reviewer
mode: full
base: 774cdee68e85891e77ca6a7bf1ce13d355c18732
target: 774cdee68e85891e77ca6a7bf1ce13d355c18732
sealed: 2026-11-28T13:17:09+0800
harness: Codex
model: unknown
independence: normal
---

# 审查员结果

候选：5 Important / 0 Nit / 0 Pre-existing

[Important] ai-service/tools/knowledge/kb_grep.py:78 — 单条长命中会连定位信息一起消失 — 触发条件：按 kb_id 查找，命中一行超过 10000 字的正文，即使 context_lines=0 — 依据：新增 content 使整个结果条目超过 RESULT_FULL_CHARS；ActionPlane.observe 调用现有整条省略算法，得到 results=[]、omitted.results=1，evidenceId/ref/locator 均不可见。完整结果引用没有对应读取工具；本次又删除了独立证据层。基线仅返回元数据，仍能提供 ref 和命中行号供 kb_read 定位 — 建议修法：正文类列表先收缩每条 content，至少保留命中的编号和定位，避免第一条过长就把全部结果清空。

[Important] ai-service/harness/action/preview.py:86 — 新单文档预览接入后，真实上下文裁剪仍可能生成破损 JSON — 触发条件：工具内容预算足够容纳元数据，但低于正文预览。例如现有 CharacterCounter 下，1990 个“字”的 kb_read JSON 长 2137，空正文元数据长 147，预算为 200 或 250 — 依据：builder.py:459 调用 structured_preview 的二分先尝试 1068、533、266，随后尝试 132；此时本函数因元数据放不下返回 None，调用方却继续减小上界，永远找不到实际存在的合法预览，最终按原字符串截断。排在 content 后的 truncated/nextOffset/notices 被切掉。基线不含正文的约 134 字 JSON 能直接放下 — 建议修法：同时修正 _fit_tool_result 对 None 的处理，或直接按正文长度搜索并用 token 数判断，不能把“字符预算低于元数据”当作应继续缩小的信号。

[Important] ai-service/harness/context/builder.py:141 — 删除独立证据配额后，工具正文仍被限制为剩余窗口的一半 — 触发条件：历史为空，多个工具结果的总 token 数介于剩余窗口的 50% 与 100% 之间 — 依据：139 行仍只传 remaining // 2 给 _exchange_messages；141 行只把剩余额度交给历史，空历史不会把额度退还给工具。因此会裁空或缩短较早的正文，同时留下大量未使用窗口。基线工具消息仅含紧凑元数据，正文还可使用其后剩余预算的 70%；本次把正文移入工具消息却没有调整这部分分配 — 建议修法：没有历史时允许工具使用全部剩余预算；有历史时也应回收未使用额度，并在正文内联后重新确定分配顺序。

[Important] ai-service/tools/knowledge/kb_read.py:76 — 重复读取同一位置后，模型所见正文可能不属于返回的证据编号 — 触发条件：同一 Run 内第一次读取后内容被更新，再以相同 ref/range/offset 读取；kb_grep.py:78 和 retrieval/search.py:348 也存在同样写法 — 依据：EvidenceRegistry.register 在 evidence.py:84-89 按位置复用已有 EvidenceItem，不覆盖正文；新增 JSON 字段却使用本次局部 text/hit.text，而非返回的 item.content。模型看到新正文与旧 E1，validate_answer 在 response.py:84 使用工作区旧正文核验，逐字引用会被判 INVALID_CITATION，引用摘要也仍取旧证据。基线模型看到的是工作区登记的同一份正文 — 建议修法：内联登记后返回的 EvidenceItem 正文；若要展示新版本，则按版本分配新证据编号，并同步工作区与定位元数据。

[Important] ai-service/harness/action/preview.py:52 — 正文被裁短后仍宣称未截断，且可能没有任何展示裁剪提示 — 触发条件：kb_read 正文完整读完，观察未超过新声明的 10000 字上限，但随后被 ContextBuilder 收缩；例如 read_max_chars=3000、完整正文 2500 字，工具预算只能保留部分正文 — 依据：本函数仅替换 content，继续输出 truncated=false、nextOffset=null；观察没有 result_ref，ContextBuilder 的 TRUNCATED 只进入 Manifest，不提供给模型。模型收到闭合的合法 JSON，却无法知道正文还有未展示部分。基线超过 2000 字的独立证据预览会附“完整结果引用”，本次路径失去该提示 — 建议修法：保留原始读取分页字段时，另加明确的展示截断标志和可恢复范围，或提供按实际展示终点续读的位置，避免把裁剪后的正文呈现为完整内容。

建议人工查看：
ai-service/harness/context/builder.py:138-145 — 正文移入工具结果后，结合实际 tokenizer 核对窗口分配。
ai-service/harness/action/preview.py:36-57 — 区分原文分页截断与展示裁剪的契约。
ai-service/retrieval/evidence.py:84-95 — 明确同一位置内容更新时采用旧快照还是分配新版本证据。

