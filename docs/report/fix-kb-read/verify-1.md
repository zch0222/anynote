---
gate-relay: 1
role: verifier
round: 1
mode: full
base: 774cdee68e85891e77ca6a7bf1ce13d355c18732
target: 774cdee68e85891e77ca6a7bf1ce13d355c18732
previous: scope.patch 还原（25 个文件与 snapshot.json 的 SHA-256 一致）
verified: a05152ffcffff41f26c21f974ef321a4046eca5d
inputs: refuter.md（整文件 sha256 42141ae8c634）
written: 2026-11-28T22:07:38+0800
harness: Claude Code
model: claude-opus-5-5
independence: normal
---

结论：needs_fix — #3 部分解决，新问题 2 条（#7、#8）；#1、#2、#4、#5、#6 已解决

# 验证员结果（第 1 轮）

> 兼容说明：本接力目录由旧版 /gate 生成（`gate-relay: 1`），当前 helper 无法识别和封存，因此本文件为手写文件头、未经 helper 封存。
> 修复前快照没有 git 对象，由 `git archive HEAD` 加本目录的 `scope.patch` 在临时目录还原，25 个文件逐一与 `snapshot.json` 核对一致（按 LF 行尾比较）。
> `verified` 是 helper `state` 为当前工作区生成的树对象。这一轮的修复增量共 23 个文件，与修复清单所列文件数一致。

## 交给验证员的问题

### 待修复（复核员 CONFIRMED）

- #1 ai-service/tools/knowledge/kb_grep.py:78 — 单条长命中会把定位信息连同其他命中一起丢掉 — 触发：命中行（或 context_lines 范围内任一行）超过 10000 字、context_lines=0 时原始结果长 10170，超过 RESULT_FULL_CHARS(10000)；ActionPlane.observe 走整条省略，输出 {"results":[],"omitted":{"results":1},...} 并带 result_ref，tool 消息里没有 E1、也没有 "line":2；仓库里没有任何工具能读 put_result 存下的引用（只有 plane.py:136 写入）；preview.py:96-103 在第一条放不下时 pop 后直接 break，后面的小命中也全部被省略。按 kb_id 或按 ref 查找都会触发。基线仅返回元数据，能提供 ref 与命中行号供 kb_read 定位 — 建议：正文类列表先收缩每条 content，至少保留命中的编号和定位，避免第一条过长就把全部结果清空。
- #2 ai-service/harness/action/preview.py:87（元数据放不下返回 None 在 46-47 行；调用方 builder.py:457-463 的二分）— 有合法预览可用时仍退回按字符截断，生成破损 JSON — 触发：1990 字的 kb_read 结果 JSON 长 2137，空正文元数据长 147；CharacterCounter 下预算 149–265 共 117 个取值输出非法 JSON，TiktokenCounter 下预算 48–165 token 同样；根因是二分把"返回 None"和"超预算"当成同一种失败，判定不单调 — 建议：修正 _fit_tool_result 对 None 的处理，或按正文长度搜索并用 token 数判断。
- #3 ai-service/harness/context/builder.py:139-141 — 删掉证据层后，工具正文仍只能用剩余窗口的一半，空历史时另一半闲置 — 触发：连续 8 次默认 kb_read（每条 2091 字）、context_tokens=24000、历史为空，编译总量只有 14286/24000，r1、r2 被清空，r3 被收缩 — 建议：没有历史时允许工具使用全部剩余预算；有历史时也回收未使用额度。
- #4 ai-service/tools/knowledge/kb_read.py:76（kb_grep.py:78、retrieval/search.py:348 写法相同）— 同一位置重复读取时，模型看到的正文和证据编号对应的正文不一致 — 触发：同一 Run 内正文被修改后用相同 ref/范围/offset 再读，payload 是 E1 + 新正文，工作区里 E1 仍是旧正文，逐字引用新正文报 INVALID_CITATION — 建议：内联登记后返回的 EvidenceItem 正文；展示新版本时按版本分配新证据编号。
- #5 ai-service/harness/action/preview.py:52 — 正文被收缩后，JSON 仍写着 truncated=false、nextOffset=null，模型看不到任何裁剪提示 — 触发：kb_read 正文完整读完、随后被 ContextBuilder 收缩，tool 消息是合法 JSON 但 truncated=false、nextOffset=null、notices=[] — 建议：另加明确的展示截断标志和可恢复范围，或提供按实际展示终点续读的位置。

### 附加：非交接单条目，用户本轮主动一并修复（原为 Pre-existing，不阻塞通过）

- #6 ai-service/harness/context/builder.py:403（修复前位置）— 文档正文里的 `</untrusted-evidence>` 字面量可提前闭合不可信区 — 触发：知识库正文含该字面量加伪造指令，经 kb_read/kb_search/kb_grep 进入 role="tool" 消息 — 建议：转义 `</?untrusted-evidence>`，或改用一次性定界符。

### 用户这次的说明

"核对这次修复"，并指定修复清单 `docs/changelist/2026-11-28-kb-tool-content-inline-review-fixes.md`（引用修复方案 `docs/ai-refactor/fix/KB_TOOL_CONTENT_INLINE_REPAIR_PLAN.md`）。

## 验证结论

验证：5 已解决 / 0 未解决 / 1 部分解决 / 0 无法判断 / 0 用户驳回；新问题 2 条，疑似 0 条

[已解决] #1 ai-service/harness/action/preview.py:200-259（`_content_lists_preview` / `_fill_content_entries`） — 单条长 kb_grep 命中会把定位和其他命中一起丢掉 — 依据：用复核员的 repro1（命中行 10000 字、context_lines=0、原始结果长 10170）在 CURRENT 上跑，观察和 tool 消息里都保留了 `E1` 和 `"line":2`，长条目带 `contentTruncated=true`，没有再出现 `results:[]`。PREVIOUS 上同一脚本仍是 `{"results":[],"omitted":{"results":1}}`。另造一组"一长一短"列表，短条目正文完整、没有裁剪标志，也没有 `omitted`。新增测试 `test_content_list_preserves_locations_and_shrinks_long_content_fairly` 和 `test_search_long_result_keeps_following_short_result` 覆盖了原触发条件。

[部分解决] #3 ai-service/harness/context/builder.py:148-155 — 删掉证据层后，工具正文仍只能用剩余窗口的一半 — 原场景确实修好了：8 次默认 kb_read、context_tokens=24000、空历史，CharacterCounter 下 r1–r8 全部完整保留，token_count 18955；PREVIOUS 下是 14286，并且 r1、r2 被清空。还差的是：回收的额度只按"层"计算 token，没有给完整消息信封留余量（每条消息的 role、tool_call_id 等键，再加一次 JSON 转义）。工具层一旦填满剩余窗口，完整 token_count 就超过 context_tokens，被 BudgetMiddleware 判定失败。同一场景换生产 TiktokenCounter，token_count 是 23984，离上限只差 16；改成 10 次读取就到 24685 > 24000，PREVIOUS 是 12840。详见下面第二条新问题。

[已解决] #2 ai-service/harness/action/preview.py:111-136、ai-service/harness/context/builder.py:483-514 — 有合法预览时仍退回按字符截断，产生破损 JSON — 依据：外层的字符二分已经删掉，改为用转义包装后的最终表示按 token 计量，只调用一次预览。复核员给的 1990 字 kb_read 结果，在 CharacterCounter 和 TiktokenCounter 下，从"最小骨架代价"到"完整代价"的每一个预算我都逐个试过（另加一组含 emoji 的正文）：非法 JSON 0 个、超预算 0 个、不是原文前缀 0 个，`contentNextOffset` 全部正确。repro2b 端到端在 4000–12000 区间也找不到非法 JSON（PREVIOUS 在 4700–4830 出现）。脚本：C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\0cee6645-48c9-420f-af66-de6cb52de84e\scratchpad\verifier\v2_fit.py

[已解决] #4 ai-service/retrieval/evidence.py:85-90、ai-service/tools/knowledge/kb_read.py:78、ai-service/tools/knowledge/kb_grep.py:81、ai-service/retrieval/search.py:348 — 同一位置重复读取时，模型看到的正文和证据编号对应的正文不一致 — 依据：现在按"位置 + 快照版本 + 正文 SHA-256"去重，三个工具都返回登记后的 `item.content`。三个工具各跑一遍"读旧文 → 重复读 → 内容更新后再读"：编号依次是 E1、E1、E2，payload 正文与工作区一致；用 E2 加新正文引用能通过 validate_answer，用 E1 加旧正文也仍然有效，旧编号没被覆盖。PREVIOUS 上三个工具都是 E1 配新正文，引用报 INVALID_CITATION。kb_view_doc 显式传入的 position_version 仍参与去重。脚本：C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\0cee6645-48c9-420f-af66-de6cb52de84e\scratchpad\verifier\v4_reread.py

[已解决] #5 ai-service/harness/action/preview.py:68-108 — 正文被收缩后，JSON 仍写着 truncated=false、nextOffset=null — 依据：被裁短的正文都会加上 `contentTruncated=true`；`contentNextOffset` 等于 `locator.offset` 加可见前缀长度，note 按 UTF-16 计、doc 按 Python 字符计，我用 offset=500 加 emoji 验证过。原有的 `truncated`、`nextOffset`、`notices` 和范围字段保持不变。对已裁过的结果再裁一次、或用更大预算重新预览，都会重新计算且不累加，标志也一直保留。列表里只有被裁短的条目带标志。KbReadArgs.offset 的 schema 和三个工具的 DESCRIPTION 已同步说明。脚本：C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\0cee6645-48c9-420f-af66-de6cb52de84e\scratchpad\verifier\v5_flags.py

[已解决] #6 ai-service/harness/context/builder.py:317-326、437 — 文档正文里的 `</untrusted-evidence>` 能提前闭合不可信区 — 依据：所有 role="tool" 内容都只经 `_wrap_untrusted` 一个出口输出。正文里放入伪造的开、闭标签加一段注入指令，经 kb_read、kb_grep、kb_search 进入上下文后，在 context 24000 和 1200 两种预算下，每条 tool 消息都只剩包装器自己的一个开标签和一个闭标签（PREVIOUS 是 2–3 个）。去掉外层包装后 `json.loads` 能还原原文，工作区保存的是原文，逐字引用原文能通过核验。残留：只转义了这两个精确的字面量，大小写变体和带空格的变体（如 `</UNTRUSTED-EVIDENCE>`、`</untrusted-evidence >`）仍会原样出现。修复方案把这类变体列为可选，不影响本条结论。脚本：C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\0cee6645-48c9-420f-af66-de6cb52de84e\scratchpad\verifier\v6_delim.py

[新问题] ai-service/harness/action/preview.py:245-256 — 正文列表在"尾部省略"阶段会抛 KeyError，整次运行以 INTERNAL 失败 — 原因：循环里每追加一条就调用一次 `_drop_empty_omitted(preview, omitted)`，它会把计数为 0 的键从 `omitted` 里删掉；追加到该列表最后一条时计数正好归零，键被删除，而这一条放不下需要回退时，第 254 行 `omitted[key] += 1` 找不到键就抛 KeyError。只有一个正文列表、且既往的 omitted 里没有这个键时，追加到最后一条的预览就等于"全部骨架"预览，而进入这一阶段本身说明全部骨架放不下，所以只要"前 n-1 条骨架 + 省略提示"放得下就必然出错。PREVIOUS 的整条预览在循环里不删键，不会这样。 — 触发条件：kb_search 或 kb_grep 的结果在 ContextBuilder 里被分到的 token 预算，落在"前 n-1 条骨架加省略提示放得下、n 条骨架放不下"的窄区间内。 — 证据：①直接调用 `structured_preview`，两条元数据较大的条目在预算 494 时抛 `KeyError: 'results'`；②默认 8 条结果的 kb_search 观察，用生产 TiktokenCounter 调 `_fit_tool_result`，预算 748–780 共 33 个取值都抛 KeyError，PREVIOUS 为 0；③1 次 kb_search 加 4 次 kb_read，`ContextBuilder.build` 在 context_tokens=9115–9147 共 33 个取值都抛异常，调用链是 build → `_compile_exchange_selection`(405) → `_fit_tool_result`(502) → `structured_preview` → `_content_lists_preview`(254)，PREVIOUS 为 0；loop.py:327 把它当成 INTERNAL 失败。现有测试 `test_content_list_omits_only_tail_when_metadata_skeletons_do_not_fit` 用的是既往已带 `omitted.results=2` 的输入，计数永远不会归零，所以没有覆盖到。在默认 24000 下我做的扫参没有命中这个区间（区间只有约 33 个 token 宽），但运行时每条结果分到的预算随其他工具输出连续变化，只是命中概率低。脚本：C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\0cee6645-48c9-420f-af66-de6cb52de84e\scratchpad\verifier\v_keyerror.py、C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\0cee6645-48c9-420f-af66-de6cb52de84e\scratchpad\verifier\v_keyerror_fit.py、C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\0cee6645-48c9-420f-af66-de6cb52de84e\scratchpad\verifier\v_keyerror_e2e_narrow.py — 建议修法：循环里只在副本上做"去掉零计数"再去计量，不要原地删除 `omitted` 的键（或回退时写成 `omitted[key] = omitted.get(key, 0) + 1`）。同时补一条测试：单列表、既往没有 omitted、前 n-1 条放得下而最后一条放不下。

[新问题] ai-service/harness/context/builder.py:148-155 — 工具交换回收额度后会把层预算正好填满，完整 token_count 因消息信封超出 context_tokens，运行被判 BUDGET_CONTEXT_TOKENS 失败，而 PREVIOUS 能正常回答 — 原因：`remaining` 和第二轮给工具的额度都只按各层的 token 数计算；ai-service/harness/budget.py:39-41 的门禁看的却是 `token_count`，它对整个 messages 做 `json.dumps` 后再计数，额外包含每条消息的键、assistant 的 tool_calls 结构，以及工具 JSON 再转义一次的开销。PREVIOUS 下工具最多只用一半，信封开销被闲置的那一半吸收；现在空历史或短历史时工具会用满。 — 触发条件：默认配置（Nacos 中 context-tokens 也是 24000），历史为空或很短，几次工具调用的结果合计超过剩余窗口，也就是工具正文本来就需要收缩的场景。 — 证据：真实 Harness 循环（默认 BudgetMiddleware、生产 TiktokenCounter、真实知识检索 Agent、默认运行参数），同一份脚本化模型和数据，每轮 3 次 kb_search、共 2 轮：PREVIOUS 结果 ANSWERED，CURRENT 结果 FAILED / BUDGET_CONTEXT_TOKENS；每轮 2 次、共 3 轮时同样如此。按失败时的状态重新编译，各层合计正好 24000，token_count 是 25228。不经过循环直接编译：10 次默认 kb_read 时 token_count 是 24685（PREVIOUS 12840）；30 次读取或检索的扫描中，最大 token_count 是上限的 1.2–1.29 倍，PREVIOUS 最大 0.77 倍。这与修复方案 §5.3 和 §9 中"可容纳的回归场景能通过完整 token_count 与 BudgetMiddleware"的说法不符；新增的 Harness 用例 `test_harness_multiple_long_reads_reuse_empty_history_budget` 用的是 context_tokens=35000，没有覆盖默认的 24000。脚本：C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\0cee6645-48c9-420f-af66-de6cb52de84e\scratchpad\verifier\v3_gate_e2e2.py、C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\0cee6645-48c9-420f-af66-de6cb52de84e\scratchpad\verifier\v3_trigger_tiktoken10.py、C:\Users\YXLMz\AppData\Local\Temp\claude\1b4d64e2096c38b0\0cee6645-48c9-420f-af66-de6cb52de84e\scratchpad\verifier\v3_gate.py — 建议修法：编译后先算出完整 token_count；超出时把工具交换预算减去超出量，从原始交换重新选择，必要时迭代。或者在算层预算时，把每条 tool / assistant 消息序列化后的信封开销一起计入，保证工具收缩后完整 token_count 不超过 context_tokens。再补一条默认 24000 加生产计数器的 Harness 回归用例。

我自己跑测试的结果（都在 scratchpad 副本里跑，仓库工作区与开始时一致，没有新增文件）：
- 定向 8 个测试文件：148 passed。
- 全量：第一次 1 failed、577 passed、21 skipped，失败的是本轮没改过的 indexing 用例里一个计时相关的断言，属于既有抖动；第二次 578 passed、21 skipped。全量要读 `services/note/src/test/resources/knowledge/access-matrix.json`，我用 `git show` 把它取到了副本里。
- `git diff --check`：通过，只有两个前批测试文件的 CRLF 提示。

现有测试都通过了，但没有覆盖上面两条新问题的触发条件。

## 修复交接单

在另一个会话里修复下面的问题，不需要提交；能补回归测试就补上。修完后再运行 `/gate --role verifier` 做第 2 轮验证（Codex 用 `$gate`，Kimi Code 用 `/skill:gate`）。

### 待修复

- #3 ai-service/harness/context/builder.py:148-155 — 部分解决：空历史下工具已能回收全部剩余额度，还差消息信封开销没有计入预算，与 #8 是同一处，修 #8 即可一并关闭 — 触发与建议见 #8。
- #7 ai-service/harness/action/preview.py:245-256 — 正文列表"尾部省略"阶段 `_drop_empty_omitted` 原地删除了计数归零的键，回退时 `omitted[key] += 1`（254 行）抛 KeyError，整次运行以 INTERNAL 失败 — 触发：单个正文列表、既往 omitted 没有该键，kb_search/kb_grep 结果分到的 token 预算落在"前 n-1 条骨架 + 省略提示放得下、n 条骨架放不下"的约 33 token 窄区间（例：默认 8 条 kb_search 在 TiktokenCounter 预算 748–780；1 次 kb_search + 4 次 kb_read 在 context_tokens=9115–9147）— 建议：只在副本上去掉零计数再计量，不原地删键（或回退时写 `omitted[key] = omitted.get(key, 0) + 1`）；补测试：单列表、既往无 omitted、最后一条放不下。
- #8 ai-service/harness/context/builder.py:148-155 — 工具回收额度后把层预算正好填满，完整 token_count 因消息信封（role、tool_call_id、tool_calls 结构、工具 JSON 二次转义）超出 context_tokens，BudgetMiddleware（budget.py:39-41）判 BUDGET_CONTEXT_TOKENS 失败，修复前能正常回答 — 触发：默认 context_tokens=24000、历史为空或很短、多次工具结果合计超过剩余窗口（例：每轮 3 次 kb_search 共 2 轮，修复前 ANSWERED、现在 FAILED，token_count 25228；10 次默认 kb_read 时 token_count 24685）— 建议：编译后计算完整 token_count，超出时把工具交换预算减去超出量、从原始交换重新选择（必要时迭代），或在层预算中计入每条 tool/assistant 消息的序列化信封开销；补一条默认 24000 + 生产 TiktokenCounter 的 Harness 回归用例（现有 `test_harness_multiple_long_reads_reuse_empty_history_budget` 用的是 35000）。

### 待你判断

无。
