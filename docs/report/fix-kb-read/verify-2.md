---
gate-relay: 1
role: verifier
round: 2
mode: full
base: 774cdee68e85891e77ca6a7bf1ce13d355c18732
target: 774cdee68e85891e77ca6a7bf1ce13d355c18732
previous: a05152ffcffff41f26c21f974ef321a4046eca5d（verify-1.md 的 verified）
verified: 29bf8db1478d599cd3d08d94269cf86a4fca45b4
inputs: verify-1.md（整文件 sha256 4c60412b4317）
written: 2026-11-28T22:51:43+0800
harness: Claude Code
model: claude-opus-5-5
independence: normal
---

结论：needs_fix — #3、#7、#8 已解决；新问题 1 条（#9），它不是本轮引入的，是与 #8 同根的历史路径超预算

# 验证员结果（第 2 轮）

> 兼容说明：本接力目录由旧版 /gate 生成（`gate-relay: 1`），当前 helper 无法识别和封存（`state` 报 `TASK=missing`），因此本文件沿用第 1 轮的做法：文件头手写，未经 helper 封存。
> `verified` 是 helper `state` 为当前工作区生成的树对象 `29bf8db1…`。`git diff a05152ff 29bf8db1` 共涉及 6 个文件：4 个代码与测试文件，加上修复清单和 verify-1.md。这和修复清单写的"5 个文件"一致，多出来的 verify-1.md 是接力文档本身。
> 本会话在 `/clear` 后新开，只担任验证员，没有参与修复，也没有担任过别的角色。

## 交给验证员的问题

### 待修复（来自 verify-1.md 的修复交接单）

- #3 ai-service/harness/context/builder.py:148-155 — 部分解决：空历史下工具已能回收全部剩余额度，还差消息信封开销没有计入预算，与 #8 是同一处，修 #8 即可一并关闭 — 触发与建议见 #8。
- #7 ai-service/harness/action/preview.py:245-256 — 正文列表"尾部省略"阶段 `_drop_empty_omitted` 原地删除了计数归零的键，回退时 `omitted[key] += 1`（254 行）抛 KeyError，整次运行以 INTERNAL 失败 — 触发：单个正文列表、既往 omitted 没有该键，kb_search/kb_grep 结果分到的 token 预算落在"前 n-1 条骨架 + 省略提示放得下、n 条骨架放不下"的约 33 token 窄区间（例：默认 8 条 kb_search 在 TiktokenCounter 预算 748–780；1 次 kb_search + 4 次 kb_read 在 context_tokens=9115–9147）— 建议：只在副本上去掉零计数再计量，不原地删键（或回退时写 `omitted[key] = omitted.get(key, 0) + 1`）；补测试：单列表、既往无 omitted、最后一条放不下。
- #8 ai-service/harness/context/builder.py:148-155 — 工具回收额度后把层预算正好填满，完整 token_count 因消息信封（role、tool_call_id、tool_calls 结构、工具 JSON 二次转义）超出 context_tokens，BudgetMiddleware（budget.py:39-41）判 BUDGET_CONTEXT_TOKENS 失败，修复前能正常回答 — 触发：默认 context_tokens=24000、历史为空或很短、多次工具结果合计超过剩余窗口（例：每轮 3 次 kb_search 共 2 轮，修复前 ANSWERED、现在 FAILED，token_count 25228；10 次默认 kb_read 时 token_count 24685）— 建议：编译后计算完整 token_count，超出时把工具交换预算减去超出量、从原始交换重新选择（必要时迭代），或在层预算中计入每条 tool/assistant 消息的序列化信封开销；补一条默认 24000 + 生产 TiktokenCounter 的 Harness 回归用例（现有 `test_harness_multiple_long_reads_reuse_empty_history_budget` 用的是 35000）。

### 待你判断

无。

### 用户这次的说明

"核对修复"，并指定修复清单 `docs/changelist/2026-11-28-kb-tool-content-inline-verify-1-fixes.md`。

## 验证结论

验证：3 已解决 / 0 未解决 / 0 部分解决 / 0 无法判断 / 0 用户驳回；新问题 1 条，疑似 0 条

[已解决] #7 ai-service/harness/action/preview.py:254 — 正文列表尾部回退时抛 KeyError — 依据：回退改为 `omitted[key] = omitted.get(key, 0) + 1`，随后 `_drop_empty_omitted` 会把 `omitted` 和 `omittedHint` 一起恢复。第 1 轮的两个复现在 CURRENT 上都不再出错：直接调用 `structured_preview`，预算 494 不再抛异常；默认 8 条 kb_search 走 `_fit_tool_result`，预算 748–780 也不再抛异常。PREVIOUS 上两者仍然抛 `KeyError: 'results'`。另外做了性质扫描：随机生成 300 组单列表和双列表、带或不带既往 `omitted` 的正文结果，逐个预算调用。CURRENT 共 0 次异常、0 个违反性质的结果，检查项是：不超预算、合法 JSON、保留条数加 omitted 等于原条数、提示与计数同时出现、没有残留的零计数。PREVIOUS 同一扫描有 6356 次 KeyError。新增测试 `test_content_list_omits_last_skeleton_without_prior_omitted_counts` 拿到 PREVIOUS 代码上运行，正是在 preview.py:254 抛 KeyError，说明它覆盖了原触发条件。脚本：C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\cf417b8b-a9d3-4942-8a18-5993b971f088\scratchpad\v\v7_scan.py、C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\cf417b8b-a9d3-4942-8a18-5993b971f088\scratchpad\v\v_keyerror.py、C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\cf417b8b-a9d3-4942-8a18-5993b971f088\scratchpad\v\v_keyerror_fit.py

[已解决] #8 ai-service/harness/context/builder.py:159-180、539-562 — 工具回收额度后，消息信封把完整 token_count 撑出 context_tokens — 依据：编译后用 `_count_message_tokens` 计算完整用量，计入完整消息、工具定义和视觉文本。回收后的交换超限且初始交换能通过门禁时，按超出量收缩工具预算后重新选择；仍不行就退回初始交换。messages、Manifest 和 token_count 都取自同一份交换。第 1 轮的触发场景都走真实 Harness 循环（默认 BudgetMiddleware、生产 TiktokenCounter、真实知识检索 Agent、默认 24000），对照如下：每轮 3 次 kb_search 共 2 轮，以及每轮 2 次共 3 轮，PREVIOUS 都是 FAILED / BUDGET_CONTEXT_TOKENS，CURRENT 都是 ANSWERED，各轮 tokenCount 最大 23935；10 次默认 kb_read 直接编译，token_count 从 24685 降到 24000。另外随机扫描了 150 个场景，覆盖读取与检索混合、1–5 轮、历史为空或较短、窗口 12000–32000，统计"初始交换能过门禁、最终结果却超限"的个数：PREVIOUS 有 84 个，CURRENT 为 0。同时检查了收缩循环的副作用：没有一个场景比初始交换少一条工具消息，也没有一个场景的工具正文总字数少于初始交换；每次编译最多重选 3 次交换，单次 build 最长 0.34 秒，不会出现死循环或明显变慢。新增测试 `test_harness_long_reads_fit_default_budget_with_message_envelopes` 用默认 24000 和生产计数器；放到 PREVIOUS 代码上，运行以 BUDGET_CONTEXT_TOKENS 失败，说明它覆盖了原触发条件。脚本：C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\cf417b8b-a9d3-4942-8a18-5993b971f088\scratchpad\v\v3_gate_e2e2.py、C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\cf417b8b-a9d3-4942-8a18-5993b971f088\scratchpad\v\v3_trigger_tiktoken10.py、C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\cf417b8b-a9d3-4942-8a18-5993b971f088\scratchpad\v\v10_scan.py

[已解决] #3 ai-service/harness/context/builder.py:148-180 — 删掉证据层后，工具正文只能用剩余窗口的一半 — 依据：上一轮只差信封开销，已随 #8 一并修好。原场景是 8 次默认 kb_read、context_tokens=24000、空历史，CURRENT 上 r1–r8 全部保留完整的 2091 字，没有 TRUNCATED 条目，token_count 为 18955，与第 1 轮验证时一致。工具用满剩余窗口的场景见 #8，已经不再超限。脚本：C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\cf417b8b-a9d3-4942-8a18-5993b971f088\scratchpad\v\repro3_budget.py

[新问题] ai-service/harness/context/builder.py:152-153、162-180 — 会话历史较长时，历史会把剩余窗口填满，完整 token_count 被消息信封撑出 context_tokens，运行以 BUDGET_CONTEXT_TOKENS 失败，基线能正常回答；最严重时第一次模型调用前就失败 — 原因：从第 0 轮起，历史预算由基线的"剩余额度的 30%"改成了"剩余窗口减去初始工具用量"，见 scope.patch 第 102–106 行。`_fit_layers` 会把这部分额度填满，最旧的一条还会被截断来补齐，所以各层合计正好等于 context_tokens；门禁按完整 messages 的 JSON 计数，每条历史消息的键和换行、引号的转义都多出 token。这和 #8 同根，都是层预算没有计入信封。本轮新增的校正只在"回收后的交换不是初始交换、且初始交换能过门禁"时生效。历史填满时初始交换本身就超限，校正不会触发；如果没有工具调用，交换为空，校正也不会触发。修复清单审计要点 2 把"初始交换就超限"归为"原本就超限的饱和场景"，但这里工具很少甚至为零，历史本身可以截断，并不是双侧饱和。这与修复方案 §5.3 的测试项（"长历史 + 短工具……可容纳场景的 token_count ≤ context_tokens 并通过 BudgetMiddleware"）和 §9 验收项不符。说明：这条不是本轮引入的，PREVIOUS 的结果与 CURRENT 完全相同；第 0 轮审查、复核和第 1 轮验证都没有发现。它是本任务完整范围（BASE → 工作区）相对基线的回归，又与 #8 同根，所以列入待修复。如果决定这次不修，可以用裁决说明。 — 触发条件：默认 context_tokens=24000，保留的历史加上工具结果超过剩余窗口（约 18000 token）。历史条数不需要超过压缩阈值 8，较长的回答就够了。 — 证据：①真实 Harness 循环（默认 BudgetMiddleware、生产 TiktokenCounter、真实知识检索 Agent、默认运行参数），历史为 3 个短问题加 3 段普通 Markdown 回答，共 6 条：回答每段 12000 字、再做 1–3 次 kb_read 时，CURRENT 在第一次模型调用前就 FAILED / BUDGET_CONTEXT_TOKENS（model_calls=0），BASE 都是 ANSWERED，tokenCount 最大 14276；回答每段 8000 字、做 2 次 kb_read 时，CURRENT 在第 3 轮 FAILED / BUDGET_CONTEXT_TOKENS，BASE 是 ANSWERED。②直接编译：6 条历史、每条 8000 字、没有工具调用时，CURRENT 和 PREVIOUS 的 token_count 都是 25221，BASE 是 10751；6 条历史、每条 4000 字、做 1 次读取时，CURRENT 和 PREVIOUS 都是 25191，BASE 是 12800。③#8 的 150 个场景扫描中，CURRENT 仍然超限的 2 个场景都是 4 条历史填满预算、初始交换本身就超限的情形。脚本：C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\cf417b8b-a9d3-4942-8a18-5993b971f088\scratchpad\v\v9_history_e2e.py、C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\cf417b8b-a9d3-4942-8a18-5993b971f088\scratchpad\v\v8_history.py、C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\cf417b8b-a9d3-4942-8a18-5993b971f088\scratchpad\v\v10_scan.py — 建议修法：完整 token_count 超出时，先按超出量收缩历史预算，再重新选择历史（必要时迭代）；历史本来就会从最旧一条开始截断，收缩历史不影响本轮工具证据。或者算 `remaining` 时预先扣掉消息结构的固定开销，例如用骨架消息算出完整计数与各层之和的差值。工具交换的现有校正保留。补一条回归用例：默认 24000 + 生产 TiktokenCounter，历史超过剩余窗口，做 0–1 次工具读取，结果应为 ANSWERED，且每轮 tokenCount ≤ 24000。

我自己跑测试的结果（都在 scratchpad 副本里跑，仓库工作区没有改动，只新增了本文件）：
- 定向 8 个测试文件（test_action_preview、test_config、test_context、test_context_tool_exchange、test_knowledge_tools、test_harness_knowledge_agent、test_retrieval_evidence_text、test_runtime）：CURRENT 140 passed，PREVIOUS 138 passed，差额就是本轮新增的 2 条。
- 全量 `pytest tests --disable-warnings`：580 passed、21 skipped、1 warning，一次通过。
- 本轮新增的 2 条测试拿到 PREVIOUS 代码上运行，都失败，失败原因分别是 KeyError 和 BUDGET_CONTEXT_TOKENS。
- `git diff --check HEAD -- ai-service infra/docker/nacos/configs/anynote-ai-harness.yml`：通过，只有前批两个测试文件的 CRLF 提示。

## 修复交接单

在另一个会话里修复下面的问题，不需要提交；能补回归测试就补上。修完后再运行 `/gate --role verifier` 做第 3 轮验证（Codex 用 `$gate`，Kimi Code 用 `/skill:gate`）。

### 待修复

- #9 ai-service/harness/context/builder.py:152-153、162-180 — 会话历史较长时，历史把剩余窗口填满，完整 token_count 被消息信封撑出 context_tokens，BudgetMiddleware 判 BUDGET_CONTEXT_TOKENS 失败，基线能正常回答，最严重时第一次模型调用前就失败。这条不是本轮引入的：第 0 轮把历史预算从剩余额度的 30% 改成了"剩余窗口减去初始工具用量"，PREVIOUS 结果与 CURRENT 相同。它与 #8 同根，本轮的校正只覆盖"回收后的工具交换"这一种情况 — 触发：默认 24000，保留历史加工具结果超过剩余窗口（约 18000 token）。例一：3 问 3 答、每段回答 12000 字、再做 1 次 kb_read，CURRENT 的 model_calls=0、BUDGET 失败，BASE 是 ANSWERED。例二：每段回答 8000 字、做 2 次 kb_read，CURRENT 在第 3 轮失败，BASE 是 ANSWERED。例三：6 条各 8000 字的历史、没有工具调用，直接编译 token_count 25221，BASE 是 10751 — 建议：完整 token_count 超出时，按超出量收缩历史预算并重新选择历史（必要时迭代），或者在 `remaining` 里预先扣掉消息结构开销；补一条默认 24000 + 生产 TiktokenCounter、长历史 + 0–1 次读取的 Harness 回归用例。如果决定这次不修，运行 `/gate #9 不修，原因……`。

### 待你判断

无。
