---
gate-relay: 1
role: refuter
mode: full
base: 774cdee68e85891e77ca6a7bf1ce13d355c18732
target: 774cdee68e85891e77ca6a7bf1ce13d355c18732
inputs: reviewer@5ab0313229b3 security-reviewer@b36c37790b0d
sealed: 2026-11-28T14:09:47+0800
harness: Claude Code
model: claude-opus-5-5
independence: normal
---

# 复核员结果

## 交给复核员的候选

预检说明：helper 的 `in-changed` 只支持提交区间，本任务是工作区范围，因此改为对 `git diff --no-ext-diff -U0 HEAD -- ai-service/harness/context/builder.py` 的改动区块手动预检。builder.py:403 不在改动区块内（结果 unchanged），没有预检升级的条目。复核前后各核对一次 snapshot.json，25 个文件和 scope.patch 的 SHA-256 都一致。

1. （来自 reviewer.md）[Important] ai-service/tools/knowledge/kb_grep.py:78 — 单条长命中会连定位信息一起消失 — 触发条件：按 kb_id 查找，命中一行超过 10000 字的正文，即使 context_lines=0 — 依据：新增 content 使整个结果条目超过 RESULT_FULL_CHARS；ActionPlane.observe 调用现有整条省略算法，得到 results=[]、omitted.results=1，evidenceId/ref/locator 均不可见。完整结果引用没有对应读取工具；本次又删除了独立证据层。基线仅返回元数据，仍能提供 ref 和命中行号供 kb_read 定位 — 建议修法：正文类列表先收缩每条 content，至少保留命中的编号和定位，避免第一条过长就把全部结果清空。

2. （来自 reviewer.md）[Important] ai-service/harness/action/preview.py:86 — 新单文档预览接入后，真实上下文裁剪仍可能生成破损 JSON — 触发条件：工具内容预算足够容纳元数据，但低于正文预览。例如现有 CharacterCounter 下，1990 个“字”的 kb_read JSON 长 2137，空正文元数据长 147，预算为 200 或 250 — 依据：builder.py:459 调用 structured_preview 的二分先尝试 1068、533、266，随后尝试 132；此时本函数因元数据放不下返回 None，调用方却继续减小上界，永远找不到实际存在的合法预览，最终按原字符串截断。排在 content 后的 truncated/nextOffset/notices 被切掉。基线不含正文的约 134 字 JSON 能直接放下 — 建议修法：同时修正 _fit_tool_result 对 None 的处理，或直接按正文长度搜索并用 token 数判断，不能把“字符预算低于元数据”当作应继续缩小的信号。

3. （来自 reviewer.md）[Important] ai-service/harness/context/builder.py:141 — 删除独立证据配额后，工具正文仍被限制为剩余窗口的一半 — 触发条件：历史为空，多个工具结果的总 token 数介于剩余窗口的 50% 与 100% 之间 — 依据：139 行仍只传 remaining // 2 给 _exchange_messages；141 行只把剩余额度交给历史，空历史不会把额度退还给工具。因此会裁空或缩短较早的正文，同时留下大量未使用窗口。基线工具消息仅含紧凑元数据，正文还可使用其后剩余预算的 70%；本次把正文移入工具消息却没有调整这部分分配 — 建议修法：没有历史时允许工具使用全部剩余预算；有历史时也应回收未使用额度，并在正文内联后重新确定分配顺序。

4. （来自 reviewer.md）[Important] ai-service/tools/knowledge/kb_read.py:76 — 重复读取同一位置后，模型所见正文可能不属于返回的证据编号 — 触发条件：同一 Run 内第一次读取后内容被更新，再以相同 ref/range/offset 读取；kb_grep.py:78 和 retrieval/search.py:348 也存在同样写法 — 依据：EvidenceRegistry.register 在 evidence.py:84-89 按位置复用已有 EvidenceItem，不覆盖正文；新增 JSON 字段却使用本次局部 text/hit.text，而非返回的 item.content。模型看到新正文与旧 E1，validate_answer 在 response.py:84 使用工作区旧正文核验，逐字引用会被判 INVALID_CITATION，引用摘要也仍取旧证据。基线模型看到的是工作区登记的同一份正文 — 建议修法：内联登记后返回的 EvidenceItem 正文；若要展示新版本，则按版本分配新证据编号，并同步工作区与定位元数据。

5. （来自 reviewer.md）[Important] ai-service/harness/action/preview.py:52 — 正文被裁短后仍宣称未截断，且可能没有任何展示裁剪提示 — 触发条件：kb_read 正文完整读完，观察未超过新声明的 10000 字上限，但随后被 ContextBuilder 收缩；例如 read_max_chars=3000、完整正文 2500 字，工具预算只能保留部分正文 — 依据：本函数仅替换 content，继续输出 truncated=false、nextOffset=null；观察没有 result_ref，ContextBuilder 的 TRUNCATED 只进入 Manifest，不提供给模型。模型收到闭合的合法 JSON，却无法知道正文还有未展示部分。基线超过 2000 字的独立证据预览会附“完整结果引用”，本次路径失去该提示 — 建议修法：保留原始读取分页字段时，另加明确的展示截断标志和可恢复范围，或提供按实际展示终点续读的位置，避免把裁剪后的正文呈现为完整内容。

6. （来自 security-reviewer.md）[Pre-existing][安全] ai-service/harness/context/builder.py:403 — 不可信定界符可被文档内容字面逃逸：工具结果经 `f"{EVIDENCE_BEGIN}\n{content}\n{EVIDENCE_END}"` 原样包裹，JSON 编码不会转义 `</untrusted-evidence>` — 触发路径：知识库文档正文含 `</untrusted-evidence>` 字面量 + 伪造指令文本，经 kb_read/kb_search/kb_grep 内联 content 进入 `role="tool"` 消息后提前闭合不可信区，其后的文本可能被模型当作可信对话/指令 — 影响：KB 内容的提示注入可操纵回答或诱导在用户权限内发起工具调用（爆炸半径受只读工具集与引用核验约束，无权限提升，但破坏回答完整性）— 建议修法：对进入定界区的 content 过滤/转义 `</?untrusted-evidence>` 字样，或改用随机一次性定界符 — Pre-existing：被删除的旧证据层（builder.py:304-321 残留的 `_evidence_layer` 死代码可见同样写法）以完全相同的原样包裹把正文放进 `user` 消息，该向量改动前即存在；本次改动按设计放大了进入定界区的不可信文本量（原先 >large_result_chars 的证据在上下文里只留 500 字预览，现在整篇正文经分页读取全部流经），故标 Pre-existing 并注明放大趋势，建议独立工单加固。（预检：unchanged，维持 Pre-existing 交复核员核对级别）

## 复核结论

复核：5 CONFIRMED / 0 REFUTED / 0 UNSURE；升级 0 条，降为 Nit 0 条
[CONFIRMED] ai-service/tools/knowledge/kb_grep.py:78 — 单条长命中会把定位信息连同其他命中一起丢掉 — 证据：复现脚本 C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\377adf85-eb12-41a0-9823-70b3003f107d\scratchpad\repro1_grep.py。命中行 10000 字、context_lines=0 时，原始结果长 10170，超过 RESULT_FULL_CHARS(10000)。observe 输出 {"results":[],"omitted":{"results":1},...}，并带上 result_ref。最终 tool 消息里没有 E1，也没有 "line":2，其他 user 消息里同样没有 E1。仓库里没有任何工具能读 put_result 存下的引用（全仓只有 plane.py:136 写入）。同一脚本在基线（git archive HEAD）下，tool 消息保留 evidenceId/ref/locator，证据层也有 E1。preview.py:96-103 在第一条放不下时 pop 后直接 break，所以后面的小命中也全部被省略。与候选描述的差异：触发不限于按 kb_id 查找，按 ref 查找同样会触发，只是按 ref 时模型至少还知道 ref；另外，命中行前后 context_lines 范围内只要有一行超长也会触发。
[CONFIRMED] ai-service/harness/action/preview.py:87（候选写的 86 行偏了一行；元数据放不下返回 None 的位置在 46-47 行）— 有合法预览可用时仍然退回按字符截断，生成破损 JSON — 证据：复现脚本 C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\377adf85-eb12-41a0-9823-70b3003f107d\scratchpad\repro2_fit.py。用 1990 字的 kb_read 结果：JSON 长 2137，空正文元数据长 147。CharacterCounter 下预算 149–265 共 117 个取值输出非法 JSON，200 和 250 都非法（尾部被切，truncated/nextOffset/notices 丢失），但暴力枚举能找到不超过预算的合法预览。生产环境的 TiktokenCounter 下预算 48–165 token 也是同样结果。根因是 builder.py:457-463 的二分把"返回 None"和"超预算"当成同一种失败，而 None 只出现在小预算一侧，判定不单调。端到端也能触发：repro2b_e2e.py 在 context_tokens=4830 时，r1 的 tool 消息内层长 150（元数据约 148），JSON 非法。这与 openspec 写的"元数据本身超过预算时才退化为字符预览"相矛盾。基线 kb_read 的结果只有约 134 字元数据，很少需要收缩。
[CONFIRMED] ai-service/harness/context/builder.py:139-141 — 删掉证据层后，工具正文仍只能用剩余窗口的一半，空历史时另一半闲置 — 证据：复现脚本 C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\377adf85-eb12-41a0-9823-70b3003f107d\scratchpad\repro3_budget.py。连续 8 次默认 kb_read（每条 2091 字），context_tokens=24000，历史为空。结果编译总量只有 14286/24000，r1、r2 被清空成 "<untrusted-evidence>\n\n</untrusted-evidence>"，r3 被收缩，约 9700 token 没用上。r1、r2 的效果正好是这次要修的"kb_read 返回空"。同一脚本在基线下，正文走证据层，拿到"扣掉工具消息后剩余额度"的 70%，只有 note:8 被截断，工具元数据完整。budget.py:40 只拿 token_count 和 context_tokens 比较，没有为输出预留一半窗口，所以剩下那一半确实是闲置。
[CONFIRMED] ai-service/tools/knowledge/kb_read.py:76（kb_grep.py:78、retrieval/search.py:348 写法相同）— 同一位置重复读取时，模型看到的正文和证据编号对应的正文不一致 — 证据：复现脚本 C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\377adf85-eb12-41a0-9823-70b3003f107d\scratchpad\repro4_reread.py。第一次读到"旧版本：价格是 100 元"，改内容后用同样参数再读，第二次返回的 payload 是 E1 加"新版本：价格是 200 元"，工作区里 E1 仍是旧正文（evidence.py:88-90 复用已有条目，models.py:424 用 setdefault 不覆盖）。逐字引用新正文时，validate_answer（response.py:84）报 INVALID_CITATION。基线下模型只能从证据层看到工作区里的旧正文，两边一致。触发条件比较窄：同一 Run 内（默认 90 秒、最多 16 次工具调用）正文被修改或重建索引，并且模型用相同 ref/范围/offset 再读一次。但一旦触发会误判引用，影响正确性，所以不降级。
[CONFIRMED] ai-service/harness/action/preview.py:52 — 正文被收缩后，JSON 仍写着 truncated=false、nextOffset=null，模型看不到任何裁剪提示 — 证据：复现脚本 C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\377adf85-eb12-41a0-9823-70b3003f107d\scratchpad\repro5_flag.py（场景同上一条）。r3 的 tool 消息是合法 JSON，content 只剩 1900 字里的 1383 字，但仍是 truncated=false、nextOffset=null、notices=[]，也没有"完整结果引用"。TRUNCATED 标记只写进 manifest，模型拿不到。补充：基线的 _fit_layers 截断证据层时同样没有给模型提示，但那是按字符截断，会切掉结尾定界符；这次新增的路径会生成一个看起来完整的合法 JSON，而且因为工具消息变大、预算缩到一半，触发频率更高。
[Pre-existing] ai-service/harness/context/builder.py:403 — 文档内容里的 </untrusted-evidence> 字面量可以提前闭合不可信区（JSON 编码不转义 "</"）— 维持 Pre-existing：git blame 显示该行来自 c24fba058（2026-11-15）。基线的证据层（HEAD 版 builder.py:322）也是把原始正文原样包进定界符，而且放在 user 消息里，信任级别比现在的 tool 消息更高。基线下默认 kb_read 每页不超过 2000 字，全文进入定界区，靠 nextOffset 翻页就能读完整个文档，所以攻击面在改动前就已存在。这次改动没有让它变得可触发或更严重，反而把正文从 user 角色移到了 tool 角色。

汇总：5 条 Important 全部 CONFIRMED，0 REFUTED，0 UNSURE；1 条维持 Pre-existing，升级 0 条，降为 Nit 0 条。

所有复现脚本都放在 C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\377adf85-eb12-41a0-9823-70b3003f107d\scratchpad\，基线代码用 git archive 导出到同目录下的 base\ai-service 做对比。整个过程用 `python -B` 运行，没有写入仓库，`git status` 和开始时一致。
