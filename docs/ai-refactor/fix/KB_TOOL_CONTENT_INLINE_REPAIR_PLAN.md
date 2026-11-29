# 知识工具正文内联审查问题修复方案

> 文档版本：v1.2 | 创建：2026-11-28 | 修订：2026-11-28（实施与验收）
> 状态：**已实施；定向 145 条通过，第二次全量 578 passed、21 skipped；真实模型重放与真实栈 e2e 已于 2026-11-29 通过（见 [AI 里程碑 M16.8 B 验收记录](../AI_MILESTONES.md#m168-b-验收记录2026-11-29)）**
> 验收记录：[AI_MILESTONES.md](../AI_MILESTONES.md)
> 审查依据：[refuter.md](../../report/fix-kb-read/refuter.md)（5 条 Important 均 CONFIRMED，另含 1 条 Pre-existing 安全问题）
> 被修复契约：[2026-11-28-kb-tool-content-inline.md](../../../.claude/openspec/changes/2026-11-28-kb-tool-content-inline.md)
> 范围：`ai-service` 的 Python Harness、知识检索工具与对应单测；不改 Java REST/OpenAPI、数据库、前端和权限规则。

## 1. 结论

不撤回“正文随对应 `role="tool"` 结果返回”的方向，也不恢复问题前的独立 `user` 证据层。当前 5 条 Important 都发生在正文内联后的**快照一致性、结构化预览和上下文预算**环节，应作为同一批回归修复；定界符逃逸虽然标为 Pre-existing，但修复点与工具消息出口相同，建议同批实施、单独验收。

采用以下六项决策：

| 编号 | 决策 | 结论 |
|---|---|---|
| D1 | 长命中如何预览 | **先保留全部可保留条目的元数据和定位，再公平收缩各条 `content`；只有元数据骨架也放不下时才省略尾部条目** |
| D2 | 如何按 token 找预览 | **预览生成器接收统一 `measure` 函数；ContextBuilder 用 token 计数直接评价完整候选，不再对可能返回 `None` 的字符预算做外层二分** |
| D3 | 工具与历史如何分预算 | **保留初始工具份额，但增加反向二次分配：历史未用完的额度必须还给工具，工具未用完的额度直接给历史；exchange 按调用层和转义包装后的结果层核算实际用量** |
| D4 | 同一位置内容变化怎么办 | **证据按“位置 + 版本 + 正文摘要”去重；内容变化分配新证据编号，绝不覆盖旧编号；工具始终返回登记后的 `EvidenceItem.content`** |
| D5 | 展示裁剪如何表达 | **新增独立于源读取分页的 `contentTruncated` / `contentNextOffset`；原 `truncated` / `nextOffset` / `notices` 不改写** |
| D6 | 定界符如何防伪造 | **在唯一包装出口把正文中的定界符起始 `<` 转为 JSON Unicode 转义 `\u003c`；工作区原文不变，模型消息里不再出现伪造的字面定界符** |

只提高 `RESULT_FULL_CHARS`、只把二分中的 `None` 反向处理、只把旧证据正文重新塞回返回值，或只在裁剪后把原 `truncated` 改为 `true`，都不能完整解决问题，本文不采用这些局部补丁。

## 2. 问题与根因对应

| 编号 | 审查问题 | 根因 | 修复落点 |
|---|---|---|---|
| F1 | 单条长 `kb_grep` 命中使定位和其他命中一起消失 | 列表预览以“完整条目”为最小单位，第一条超长后 `pop + break`；没有先收缩条目正文 | `harness/action/preview.py` 的列表预览 |
| F2 | 有合法预览仍退回字符截断，产生破损 JSON | `structured_preview` 的字符预算与 ContextBuilder 的 token 预算不是同一量纲；外层二分把“元数据放不下”的 `None` 错当成“继续缩小” | `preview.py` 与 `harness/context/builder.py::_fit_tool_result` |
| F3 | 空历史时工具仍只能用剩余窗口一半 | 工具首轮固定拿 `remaining // 2`，剩余全给历史，历史的未用额度没有回流 | `ContextBuilder.build` 的两阶段分配 |
| F4 | 重读后模型正文与证据编号所指正文不同 | 注册表只按位置复用旧证据，工具却返回本次局部 `text` / `hit.text` | `EvidenceRegistry`、`kb_read.py`、`kb_grep.py`、`retrieval/search.py` |
| F5 | 正文被 ContextBuilder 裁短但仍显示 `truncated=false` | 预览只替换 `content`，没有独立的“模型可见正文被裁剪”元数据 | 单文档和列表条目的结构化预览 |
| F6 | 文档可字面闭合 `<untrusted-evidence>` | 工具内容未经定界符转义就直接包裹 | ContextBuilder 的唯一不可信内容包装出口 |

## 3. 必须保持的不变式

1. **正文只随对应工具消息出现**：不倒插独立 `user` 证据消息，不恢复首轮预取。
2. **证据与正文同源**：某个 `evidenceId` 在模型消息、工作区、引用核验和引用事件中始终指向同一份正文快照。
3. **定位优先**：预算紧张时优先保留 `evidenceId`、`ref`、`subtype`、`title`、`locator` 和工具级分页元数据。
4. **合法结构优先**：只要最小结构化预览能放进实际预算，就返回合法 JSON，不退回按字符切断 JSON。
5. **裁剪不可伪装成完整**：模型可见正文不是完整登记正文时，必须有机器可读标志；能计算续读位置时必须给出。
6. **分层预算守恒且不可闲置**：exchange 的 assistant 调用层与转义包装后的 tool 结果层不得超过其实际分配额；若还有被省略的可放入层，另一侧不得留下足以容纳它的未用额度。完整消息信封和工具定义仍由 `CompiledContext.token_count` 与既有 `BudgetMiddleware` 做最终权威校验，不能用层预算代替总预算。
7. **工具交换完整**：重选工具交换时保持 assistant tool call 与对应 tool 结果成对，不产生孤儿消息。
8. **安全边界不改权限**：只阻止伪造定界符，不声称已经消除所有提示注入；权限过滤、只读工具集和引用核验保持原样。
9. **原文不被安全转义改写**：工作区始终保存原文，转义只发生在发给模型的序列化表示中。

## 4. 修复后的数据流

```text
kb_read / kb_grep / kb_search
        │ 读取当前授权内容
        ▼
EvidenceRegistry.register
        │ 同位置 + 同版本 + 同正文：复用编号
        │ 同位置但正文或版本变化：分配新编号，旧快照保留
        ▼
ToolOutput.content 使用登记后的 item.content
        │
        ▼
ActionPlane.observe
        │ 超完整展示上限：调用统一结构化预览（字符计量）
        ▼
run.tool_exchanges（保存未做上下文 token 裁剪的结构化观察）
        │
        ▼
ContextBuilder
        ├─ 历史与工具交换双向回收预算
        ├─ 工具超预算：调用统一结构化预览（token 计量）
        └─ 最终出口转义伪造定界符并包裹 role="tool" 消息
        │
        ▼
模型看到的正文是工作区证据的前缀或完整内容，且裁剪状态可续读
```

`result_ref` 仍可用于 Trace/工作区诊断，但本方案不新增“按 result_ref 读取”的工具，也不把它当作模型恢复正文的唯一手段。恢复路径必须回到已有的 `kb_read`：保留原 `ref/subtype` 和原读取范围，在适用时使用展示续读 offset；locator 不能直接映射为 `KbReadArgs` 时，先通过大纲或限定检索取得受支持的范围，不能假装任意 locator 都可原样传入。

## 5. 详细设计

### 5.1 F4：先保证证据快照一致，再生成工具 JSON

#### 5.1.1 注册表改为快照去重

保留现有对外的 `register` 调用方式、证据编号格式、`item_key + normalized locator` 位置键，以及注册前补授权 `moocId` 的逻辑。调整后的内部快照键为：

```text
现有位置键（item_key + normalized locator，保留现有规范化）
+ snapshot_version（显式 position_version 优先，否则 EvidenceItem.version）
+ SHA-256(正文的 UTF-8 编码字节)
```

`kb_view_doc` 已传 `position_version=current_version`，该参数必须继续参与快照身份，不能在重构时删除或与默认版本重复拼接。没有显式 `position_version` 的调用才回退到 `EvidenceItem.version`。

规则如下：

- 同一位置、同一快照版本、同一正文：复用原 `EvidenceItem` 和编号，避免正常重复检索制造重复证据。
- 同一位置但正文不同：分配新的 `E<n>`，把新快照追加到工作区；旧 `E<n>` 不可覆盖、不可改正文、不可重新编号。
- 同一位置但快照版本变化：即使正文碰巧相同，也分配新编号，使 Trace 能准确表达版本。
- 内容摘要只作为注册表内部键，不进入工具 JSON、Trace 或公开契约。
- `RunWorkspace` 继续按证据编号保存条目；新增编号自然避免 `setdefault` 保留旧正文的问题。
- 同步修改 `retrieval/evidence.py` 的类和 `register()` docstring，以及 `test_retrieval_evidence_text.py` 中当前明确断言“同位置不同正文仍复用 E1”的相反用例；`kb_view_doc` 既有版本变化用例必须继续通过。

不能只把当前位置映射改成“覆盖最新值”，因为较早模型轮次和引用仍可能引用旧编号。

#### 5.1.2 三个工具统一使用登记后的正文

以下三处都先取得 `item = register(...)`，再构造模型 payload：

- `ai-service/tools/knowledge/kb_read.py`
- `ai-service/tools/knowledge/kb_grep.py`
- `ai-service/retrieval/search.py`

统一使用 `item.content`，禁止分别使用局部 `text`、`hit.text` 或其他未登记副本。当前读取产生新快照时，`item.content` 就是当前正文；正常重复读取时则与复用编号严格一致。

读取分页、定位和标题仍由当前已授权结果生成；由于变化快照会得到新编号，新正文及其定位会一起登记，不会出现“新正文配旧编号”或“新正文配旧分页”的组合。

#### 5.1.3 不采用“永远返回第一次读取的旧快照”

仅把 payload 改成旧 `item.content` 虽能消除引用不一致，却会让调用方明明读到了更新内容仍看到旧正文，而且新读取计算出的 `nextOffset` 未必适用于旧正文。快照版本化同时解决一致性和时效性，因此作为正式方案。

### 5.2 F1、F2、F5：合并为一个可计量的结构化预览器

这三条不能分开打补丁。列表收缩、单文档续读和 token 适配必须共用同一套候选生成与计量逻辑，否则 ActionPlane 和 ContextBuilder 会继续产生不同语义。

#### 5.2.1 统一预览接口

将 `structured_preview` 调整为兼容现有调用的形式：

```text
structured_preview(content, budget, measure=len) -> str | None
```

- `content`：完整 JSON 对象字符串。
- `budget`：在 `measure` 量纲下的上限。
- `measure`：对**完整候选序列化结果**计量的函数。
- ActionPlane 使用默认 `len`，维持字符上限。
- ContextBuilder 传入基于 `self._counter.count` 构造的 `context_measure`，直接用 token 上限评价候选。该函数必须评价转义和包装后的最终 tool 内容；若实现选择先扣除固定包装开销，也必须把转义膨胀计入，不能又按未包装正文估算。
- 所有“是否放下”的判断，包括空正文骨架、列表元数据、省略提示和裁剪标志，都必须调用同一个 `measure`，不能一部分用 `len`、一部分用 token。

`None` 只允许表示两类结果：

1. 输入不是本预览器支持的 JSON 对象形态；
2. 连最小结构化骨架也超过本次实际预算。

它不再参与外层二分的方向判断。

#### 5.2.2 ContextBuilder 删除外层字符二分

`_fit_tool_result` 对支持的 JSON 对象只调用一次：

```text
structured_preview(raw_content, token_budget, measure=context_measure)
```

预览器内部对“正文保留多少字”搜索，但每个候选都直接序列化并计算 token。这样“元数据是否放得下”和“正文能放多少”在同一个量纲里判断。空正文最小骨架先作为可行解；每个返回候选在采用前必须再次验证 `context_measure(candidate) <= token_budget`。

BPE 合并使 token 数不保证关于正文前缀严格单调，因此内部二分只承诺返回**搜索到的最大可行候选**，不承诺数学意义上的最大前缀。正确性验收以“最小骨架可放时必返回合法且不超预算的预览”为准，不把严格 maximal 当作本批目标。

若返回预览，直接采用；若返回 `None`，只执行一次既有非结构化降级。不得再因为较小字符候选返回 `None` 就继续降低上界，也不得在已经证明元数据可装下时输出破损 JSON。

实施时保留一条明确边界：**只有最小骨架本身超过预算，才允许既有的字符降级**。本方案不承诺在连几个元数据字节都放不下时仍构造合法 JSON。

#### 5.2.3 单文档 `kb_read`：保留元数据并生成可续读预览

对含字符串 `content` 的单文档对象：

1. 原始正文非空，或已经带 `contentTruncated=true`（包括可见正文已为 `""`）时，都进入该预览路径；原始正文本来就为空且未裁剪时不虚构截断状态。
2. 先构造 `content=""` 的最小骨架，保留所有非正文字段，并从第一次预算判断起就计入必要的展示裁剪字段。
3. 最小骨架可放下时，对正文前缀长度做搜索，以 `measure(dumps(candidate)) <= budget` 找可展示前缀。
4. 只有实际展示长度小于当前登记正文长度时才添加裁剪字段，不改动源读取字段。

新增内部工具结果字段：

| 字段 | 类型 | 含义 |
|---|---|---|
| `contentTruncated` | `true` | 当前模型消息里的 `content` 只是登记正文的展示前缀；未裁剪时字段省略 |
| `contentNextOffset` | integer \| null | 在**原读取范围内**从当前展示终点继续 `kb_read` 的 offset；无法从 locator 计算时为 `null` |

既往预览仅在 `contentTruncated=true` 且旧 `contentNextOffset` 缺失、为非负整数或为 `null` 时进入二次预览；旧终点不累加，
始终按原 `locator.offset` 与当前可见前缀重算。`contentTruncated=false`、非布尔值、单独出现 `contentNextOffset`、负数或其他类型均为冲突输入，
返回 `None`。单文档与列表条目共用该校验；列表无法计算 offset 时省略 `contentNextOffset`。

`contentNextOffset` 必须沿用对应读取实现的现有 offset 单位，不能全仓统一成一种算法：

```text
ref 以 doc: 开头  → locator.offset + len(visible_content)
其他 ref          → locator.offset + utf16_length(visible_content)
```

原因是 `doc:` 当前直接按 Python 字符串切片，源 `nextOffset` 也使用 `len(piece)`；非 `doc:` 的 note `/content` 链路使用 Java UTF-16 code unit。若未来要统一单位，必须另开契约修改 `_read_doc` 的切片和源分页，不属于本批最小修复。

其他约束：

- `locator.offset` 不是整数时，字段为 `null`。
- `locator.offset` 是选定范围内的偏移，不保证是相对整篇文档的绝对位置。续读必须重复原 `subtype` 及原范围参数：`heading`、`startLine/endLine`、`startPage/endPage` 或 `startTimeMs/endTimeMs`，不能只传 `ref + contentNextOffset`。
- 原 `truncated`、`nextOffset`、`notices` 描述工具原始读取页，全部保留，避免把旧续读提示改到互相矛盾。
- 工具 DESCRIPTION 补充规则：当 `contentTruncated=true` 时，当前正文不是完整证据；续读当前展示优先使用 `contentNextOffset`，不得把原 `nextOffset` 误认为展示终点。
- `KbReadArgs.offset` 的 schema 描述同步改为“使用源 `nextOffset` 或展示 `contentNextOffset`”，不能只更新 DESCRIPTION。
- 重复预览已经裁过的观察时，保留 `contentTruncated=true`，并基于原 `locator.offset` 与当前仍可见前缀重新计算；即使当前前缀为空也如此，不能把上次终点当新起点再累加。

#### 5.2.4 `kb_grep` / `kb_search` 列表：定位优先、正文公平收缩

仅当结果中的每个对象列表都由“直接含字符串 `content` 的对象”组成时，替换“逐条完整放入，第一条放不下就停止”的算法；混合列表、
部分条目无正文的列表与嵌套正文继续沿用既有整条预览规则：

1. **元数据骨架阶段**：为当前所有条目保留全部非 `content` 字段，正文先置空。
2. **全保留优先**：若所有骨架能放下，则所有命中都保留，先不因某个长正文增加 `omitted`。
3. **正文分配阶段**：在剩余预算内对各条正文前缀做公平分配。短正文完整保留，长正文共享剩余空间；不允许第一条长命中独占预算并让后续命中消失。
4. **裁剪标记**：每个被裁短条目增加 `contentTruncated=true`。恢复完整上下文时只使用 `KbReadArgs` 明确支持的定位映射，例如 grep 的 `pageNo` 转为 `startPage=endPage=pageNo`；`chunkStart/chunkEnd/sectionPath` 等并非 `KbReadArgs` 字段，不得原样透传，应先通过大纲或限定检索取得受支持范围。locator 本身带可用 offset 时才按对应 ref 的单位给 `contentNextOffset`。
5. **尾部省略阶段**：只有所有条目的元数据骨架合计确实超预算时，才按原顺序保留前面的条目并省略尾部，累加已有 `omitted` 计数和 `omittedHint`。不得遇到第一条长正文就 `break`。
6. **无正文列表不变**：`kb_list`、`kb_outline`、`kb_query`、`kb_related` 等原有整条预览规则保持原行为，只把预算评价统一到 `measure`。

公平分配不要求增加新配置项，也不要求每篇正文一样长。可采用“统一正文中位数上限 + 短正文释放余额”的水位填充；验收看不变式，不看某个固定分配字数。

#### 5.2.5 与引用核验的关系

预览只能取 `item.content` 的前缀，不能改写、摘要、实体解码或重新高亮正文。因此：

- 模型引用可见前缀时，逐字引用仍能在工作区原证据中核验通过。
- 模型需要未展示部分时，可在保留原范围的前提下凭 `contentNextOffset` 续读；列表条目仅在 locator 能明确映射到 `KbReadArgs` 时直接恢复，否则先导航或缩小检索范围，不承诺任意 `ref/locator` 可直接调用。
- `omitted.results` 只表示整条省略，`contentTruncated` 只表示单条正文展示裁短，二者不得混用。

### 5.3 F3：历史与工具交换双向回收预算

保留现有“先给工具一个初始份额，再安排历史”的主流程，但把 `remaining // 2` 降为**初始保留额，而非工具硬上限**：

1. 计算固定层和视觉附件后的 `remaining`。
2. 以 `exchange_initial = remaining // 2` 首次选择完整工具交换。适配时必须保证 `assistant call_layers + 转义包装后的 tool result_layers <= exchange_initial`，不能再用未包装正文代表实际结果层；记这些最终层的实际 token 总量为 `exchange_used`。
3. 以 `remaining - exchange_used` 选择历史；因此工具首轮没用完的额度已经直接给历史。
4. 记历史实际使用为 `history_used`。若还有余额且首轮工具发生过正文收缩或整交换省略，则用 `remaining - history_used` 从原始 `run.tool_exchanges` 重新选择整份工具交换，仍按第 2 步的最终表示口径适配。
5. 最终只采用第二轮工具结果和已选历史，重新计算实际总量；不能简单把两轮层列表相加。`selected`、Manifest 和最终 messages 必须全部使用同一轮结果，并保留 `exchange.reasoning`、调用顺序及 observation 对应关系。
6. 先收缩最早工具结果；若调用层与最小转义包装仍超额，则从最早开始省略完整 assistant/tool 交换，直到层预算满足，不产生孤儿消息。

效果：

- 历史为空：`history_used=0`，工具第二轮获得全部 `remaining`。
- 历史很短：只扣实际历史用量，其余全部返给工具正文。
- 工具很少：历史在第 3 步已经能使用工具未用的额度。
- 历史和工具都很大：仍保留双方初始保障，不让旧历史无条件挤掉本轮工具证据。

第二轮选择必须是纯函数式重算，保持交换配对、原时间顺序和 Manifest 一致。不得通过复制首轮消息再追加的方式扩容。

两轮分配保证的是可变层的实际预算守恒。完整 `json.dumps(messages)` 的消息信封、工具定义等仍可能产生额外 token，因此继续以 `CompiledContext.token_count` 为完整口径，并保留 `AFTER_PREPARE` 的 `BudgetMiddleware` 最终拒绝兜底；本方案不额外承诺 Builder 在任意信封开销下都绝不会触发该门禁。可容纳的审查复现和新增测试同时满足层预算与完整 `token_count <= context_tokens`；双侧饱和专项验证层守恒及最终门禁拒绝，不扩大为消息信封预算算法。

验收不硬编码“窗口利用率必须等于 100%”，而是检查：**仍存在被省略层时，另一侧剩余额度不足以完整放入该层；不得出现约一半窗口无原因闲置**。

### 5.4 F6：在唯一出口中和伪造定界符

在 ContextBuilder 建立一个唯一的不可信内容包装函数，所有 `role="tool"` 内容都必须经过它；若保留其他不可信内容包装辅助函数，也必须复用同一出口，不能各写一份。

对内容里的开始、结束定界符做起始字符转义：

```text
<untrusted-evidence>   →  \u003cuntrusted-evidence>
</untrusted-evidence>  →  \u003c/untrusted-evidence>
```

这里的 `\u003c` 是消息文本中的六个 ASCII 字符，不是提前解码后的 `<`。对 JSON 工具结果而言，该替换发生在 JSON 字符串内部时仍是合法 JSON，`json.loads` 后得到原始 `<`，所以逻辑正文和工作区原文一致；对非 JSON 文本，也不会再出现字面的伪造闭合标签。

实施约束：

- 至少精确处理两种现有定界符；可用大小写不敏感、允许闭合前空白的小型匹配防止等价变体，不转义所有普通 `<`，避免破坏代码和 HTML 可读性。
- 只转义最终模型消息，不改 `ToolOutput`、`EvidenceItem.content`、引用事件或持久化数据。
- 同一定界符规则保持跨轮稳定，不引入每 Run 随机数，避免降低 Prompt Cache 命中率。
- `_exchange_messages` 的 overflow 判断和 `_fit_tool_result` 都必须接入同一最终表示计量：评价**转义和包装后的 tool 内容**，再与 assistant call layers 合计，防止大量伪造标签经转义膨胀后绕过 exchange budget。消息 JSON 序列化还会再次转义反斜杠，最终完整 token 数继续由 `CompiledContext.token_count` 和 BudgetMiddleware 校验。
- 最终转义包装文本应直接放入 layer；现有 `_manifest_entry()` 会对 layer 内容计算 token/hash，Trace 因而记录模型实际输入，工作区证据仍是原文。

该措施只修复“伪造边界”向量。文档中的其他恶意指令仍按不可信资料处理，并继续受只读能力、固定范围和引用核验约束。

## 6. 模型可见契约示例

### 6.1 单文档被上下文裁短

原始工具结果已经完整读完，因此原分页字段保持不变；展示字段单独说明当前消息只保留前缀：

```json
{
  "evidenceId": "E3",
  "ref": "note:1",
  "locator": { "offset": 500 },
  "content": "只展示到这里",
  "truncated": false,
  "nextOffset": null,
  "notices": [],
  "contentTruncated": true,
  "contentNextOffset": 506
}
```

模型下一次应在重复原 `subtype` 和原读取范围的同时使用 `offset=506`，而不是认为笔记在“只展示到这里”之后已经结束。若原读取带 heading/行/页/时间范围，这些参数一个都不能丢。

### 6.2 长 grep 命中

```json
{
  "results": [
    {
      "evidenceId": "E1",
      "ref": "note:1",
      "locator": { "line": 2 },
      "content": "长命中的可见前缀……",
      "contentTruncated": true
    },
    {
      "evidenceId": "E2",
      "ref": "note:2",
      "locator": { "line": 8 },
      "content": "较短命中完整保留"
    }
  ],
  "truncated": false,
  "notices": []
}
```

只要两条元数据骨架能放入预算，就不能再返回 `results: []` 或只留下不可读取的结果引用。

## 7. 测试先行计划

先把 refuter 中的复现固化为仓库单测，并在未修复工作树上确认失败，再实施代码。不得用提高阈值、减少正文或放大测试预算让复现消失。

### 7.1 单元与组件测试矩阵

| 编号 | 建议测试落点 | 必写场景与断言 |
|---|---|---|
| F1 | `tests/test_action_preview.py`、`tests/test_knowledge_tools.py` | 10000 字单行命中；前后 context 含超长行；按 kb_id 和 ref 两种范围；第一长、第二短。断言合法 JSON、两条 `evidenceId/ref/locator` 均保留，长条目有 `contentTruncated`，不是 `results=[]`，其他短命中不被连坐；另补 `kb_search` 长结果用例，覆盖同一预览路径 |
| F1 | `tests/test_action_preview.py` | 元数据骨架可全放与不可全放两组。前者 `omitted` 不增加；后者只省略尾部且累计既有 omitted，不把“正文裁短”计成整条省略；无正文列表的既有整条前缀与二次 omitted 用例不回归 |
| F2 | `tests/test_action_preview.py`、`tests/test_context_tool_exchange.py` | 移植 1990 字正文、空正文元数据约 147 字的用例；CharacterCounter 下覆盖 149–265 的每个预算，至少显式回归 200/250；以**含新增展示字段的最小骨架 + measure** 动态判断可行性，凡最小骨架可放下时全部可 `json.loads` 且不超预算，不能机械沿用旧元数据大小 |
| F2 | 同上 | 使用生产 `TiktokenCounter` 回归 48–165 token 区间；独立枚举用于校准回归，但不断言 token 非单调条件下的数学最大前缀；断言至少保留已验证可行骨架、最终候选复验不超预算且不退回破损 JSON |
| F2 | `tests/test_action_preview.py` | 非 JSON、顶层非对象、保留字段冲突、元数据骨架本身超预算边界，明确区分 `None` 与合法预览，防止用异常或空字符串掩盖 |
| F3 | `tests/test_context.py` 或 `test_context_tool_exchange.py` | 移植 8 次默认 `kb_read`、空历史场景；工具总量在剩余窗口 50%–100% 之间。断言早期读取不再变空、最终总量不超限、历史为 0 时工具获得全部可用余额 |
| F3 | 同上 | 三组双向回收：短历史 + 长工具、长历史 + 短工具、两者都长；断言 assistant/tool 配对、顺序、reasoning、Manifest 来源一致；`call_layers + wrapped result layers` 不超 exchange 分配额；可容纳场景的 `CompiledContext.token_count <= context_tokens` 并通过 BudgetMiddleware，双侧饱和专项验证既有门禁拒绝 |
| F4 | `tests/test_retrieval_evidence_text.py`、`tests/test_kb_view_doc.py` | 改写当前“同位置不同正文仍复用 E1”的相反断言：同位置同快照同正文复用 E1；同位置不同正文分配 E2；版本变化即使正文相同也分配新编号；旧 E1 不变，第三个相同新快照复用 E2；显式 `position_version` 与 kb_view_doc 既有版本用例不回归 |
| F4 | `tests/test_knowledge_tools.py` | `kb_read` 第一次返回旧文，更新后用同 ref/range/offset 再读返回新文和新编号；用新编号 + 新文逐字引用通过 `validate_answer`，旧编号 + 新文仍应失败 |
| F4 | `tests/test_knowledge_tools.py` / 检索测试 | `kb_grep` 与 `kb_search` 同样更新后重读，断言 payload content 恒等于返回证据的 `item.content`，未变化时仍正常去重 |
| F5 | `tests/test_action_preview.py` | 2500 字完整正文被收缩：原 `truncated=false/nextOffset=null` 保留，`contentTruncated=true`，`contentNextOffset` 指向展示终点，content 是原证据前缀 |
| F5 | 同上 | 非 0 起始 offset、已有源分页、重复二次预览、空可见前缀；note 中 emoji 按 UTF-16，doc 中 emoji 按 Python `len`；heading/行/页/时间范围续读参数完整保留，不累加旧终点、不改写旧 notices |
| F5 | `tests/test_action_preview.py` | 列表单条裁短标志精确落在被裁条目；未裁条目不加标志；受支持 locator 的恢复映射正确，不支持的 chunk/section 定位不会被伪装成 KbReadArgs |
| F6 | `tests/test_context_tool_exchange.py` | 正文同时含伪造开始、结束标签和注入指令；最终 tool 消息只有包装器自身一个字面开/闭定界符，伪造内容以 `\\u003c` 形式存在 |
| F6 | 同上 | 对转义后的 JSON 去掉外层包装再 `json.loads`，逻辑 content 与原文一致；工作区 EvidenceItem 仍保存原文，逐字引用原正文通过核验；普通无标签消息的精确断言不变，大量标签场景同时满足 exchange budget、完整 token_count 和 BudgetMiddleware |

### 7.2 Harness 端到端回归

在 `tests/test_harness_knowledge_agent.py` 增加脚本化模型链路，不调用真实 LLM：

1. 模型先 `kb_read` 长文，再执行多次读取制造预算压力，最后引用可见正文。
2. 断言每一轮 tool JSON 可解析，早期读取没有被裁成空壳，裁剪结果带续读字段。
3. 模型按 `contentNextOffset` 续读并完整重复原 `subtype` 与 heading/行/页/时间范围，得到后续正文；引用核验通过。
4. 同一 Run 中更新文档后重读，模型以新编号引用新正文，旧证据仍可供审计。
5. 全文仍只存在于对应 `role="tool"` 消息，问题前没有独立证据 `user` 消息，首轮没有自动检索。

### 7.3 执行门禁

在 `ai-service` 目录执行：

```bash
python -m pytest tests/test_action_preview.py tests/test_context.py tests/test_context_tool_exchange.py tests/test_retrieval_evidence_text.py tests/test_kb_view_doc.py tests/test_knowledge_tools.py tests/test_harness_knowledge_agent.py -q
python -m pytest --disable-warnings
git diff --check
```

实现完成后补一次脚本化真实 Harness 重放；真实模型重放建议覆盖对话 369 的“正文为空”原问题、长 grep 命中和裁剪续读。若未执行真实模型重放，交付记录必须明确写“未验证”，不能用单测代替声明。

## 8. 实施顺序与文件清单

### 阶段 0：固化失败用例

- 将 F1–F6 复现加入对应测试，记录修复前失败结果。
- 不修改现有审查报告；它们是本次修复的输入和历史证据。

### 阶段 1：证据快照一致性（F4）

- 修改 `retrieval/evidence.py` 的快照去重逻辑与 docstring，保留 `position_version`、位置规范化和授权 `moocId` 语义。
- 修改 `tools/knowledge/kb_read.py`、`tools/knowledge/kb_grep.py`、`retrieval/search.py`，统一从登记项生成 `content`。
- 改写 `tests/test_retrieval_evidence_text.py` 中同位置不同正文仍复用的旧预期，并跑 `tests/test_kb_view_doc.py` 防止既有版本快照行为回归。
- 先跑证据与知识工具定向测试，保证后续预览测试的输入本身一致。

### 阶段 2：统一结构化预览（F1、F2、F5）

- 修改 `harness/action/preview.py`：引入 `measure`、单文档裁剪字段、列表正文优先收缩，并更新“所有列表都整条保留”的旧 docstring。
- 修改 `harness/context/builder.py::_fit_tool_result`：删除外层非单调二分，直接以最终表示的 token 计量调用预览器。
- 更新 `kb_read`、`kb_grep`、`kb_search` 的 DESCRIPTION 和 `tools/knowledge/args.py::KbReadArgs.offset` schema，说明裁剪字段、双 offset 单位、原范围保留与受支持的恢复映射。
- 同步修改 `harness/action/plane.py::observe` 与 `builder.py::_exchange_messages` 的同类注释，避免仍宣称列表只整条省略。
- 跑 ActionPlane、ContextBuilder 和知识工具测试。

### 阶段 3：上下文预算回收（F3）

- 调整 `ContextBuilder.build` 的分配与重选，不改消息角色和最终顺序；`_exchange_messages` 以 assistant 调用层加最终转义包装结果层计算实际用量。
- 验证交换配对、reasoning、Manifest、视觉附件、完整 `CompiledContext.token_count` 与 BudgetMiddleware 不回归。

### 阶段 4：不可信边界加固（F6）

- 在 ContextBuilder 收拢包装与转义，确保所有不可信内容路径复用。
- 将最终包装表示纳入 token 计量，跑安全与预算交叉用例。

### 阶段 5：契约、文档与全量验收

至少同步：

| 文件 | 更新内容 |
|---|---|
| `.claude/openspec/changes/2026-11-28-kb-tool-content-inline.md` | 快照去重、统一 measure、列表预览、展示裁剪字段、预算回收与定界符转义；明确源分页字段不变、旧证据编号不可变而新快照追加编号 |
| `docs/ai-refactor/KNOWLEDGE_RETRIEVAL_PLAN.md` | “同一位置合并”修订为“同一位置同一快照合并”；同步修改工具结果“列表一律整条省略”的旧描述，补充展示裁剪、受支持恢复映射及 doc/非 doc 的 offset 单位差异 |
| `docs/ai-refactor/AI_REFACTOR_PLAN.md` | 同步修改“压缩与大结果”中的列表整条省略描述，并在注入防护章节补充定界符转义，避免继续描述为原样包裹 |
| `docs/ai-refactor/AGENT_OUTPUT_TEXT_PLAN.md` | 将 §9 的定界符遗留问题标记为已修复并链接本次契约，保留历史发现说明 |
| `docs/ai-refactor/AI_MILESTONES.md` | 记录修复前后失败/通过数据和未验证项 |
| `docs/changelist/2026-11-28-kb-tool-content-inline-review-fixes.md` | 按实际改动列文件、测试和审计结果 |

不需要修改 `packages/api-client`、OpenAPI specs、Nacos 配置或前端代码。若实施中发现必须扩大到这些范围，应先停下重新确认，不以本方案默认授权。

## 9. 完成标准

只有同时满足以下条件才能关闭本批问题：

- [x] F1–F6 的审查复现均有对应自动化测试，并有修复前失败、修复后通过记录。
- [x] 长命中不再吞掉定位或其他可保留命中，列表省略只发生在元数据骨架确实无法保留时。
- [x] 所有“最小骨架可放下”的预算点都产生合法 JSON；CharacterCounter 与生产 token counter 的审查区间均通过。
- [x] 空历史时工具可使用全部剩余窗口；历史与工具任一方向有剩余时均能回收；exchange 实际层用量含最终包装且不超分配额，可容纳回归场景通过完整 token_count 与 BudgetMiddleware，双侧饱和专项由既有门禁拒绝。
- [x] 同一 Run 内文档变化后重读会产生新证据快照；任何证据编号对应的正文不会被后一次读取覆盖。
- [x] 每次展示裁剪都有明确标志；可计算时给出续读 offset（doc 按 Python 字符、非 doc 按 UTF-16），且续读保留原 subtype 和范围参数。
- [x] 恶意正文不能在模型消息中伪造字面定界符，JSON 解码后的逻辑正文与引用核验原文一致。
- [x] 工具交换仍成对、正文仍只在对应 tool 消息、无独立证据倒插、无首轮预取。
- [x] `ai-service` 全量 pytest 与 `git diff --check` 通过；真实模型是否执行及结果如实记录。

## 10. 风险与取舍

| 风险/取舍 | 应对 |
|---|---|
| 列表公平收缩会让第一条长正文比旧策略展示得更少 | 这是有意的公平性变化；先保证所有定位可见，再用 `kb_read` 深读，比只留下第一条更符合检索工具职责 |
| 内容变化会增加一个 Run 内的证据编号数量 | 只有正文或版本真的变化才增加；正常重复读取仍去重，换取引用不可变性和正确性 |
| token 计数下搜索候选比字符计数昂贵，且 BPE 非严格单调 | 只对超预算结构化结果搜索，避免原外层二分与内层搜索叠加；以可行骨架保底，返回前复验完整候选，只承诺搜索到的最大可行候选而非数学最大前缀 |
| 极小预算仍可能无法保留结构化元数据 | 明确保留既有非结构化降级边界；验收要求只覆盖“含展示字段的最小骨架可放下”的情况，不作不可能的全预算合法 JSON 承诺 |
| `contentNextOffset` 与原 `nextOffset` 同时出现可能误读，且 doc/非 doc 单位不同 | DESCRIPTION 与 KbReadArgs schema 明确二者用途、原范围保留和 doc=Python 字符/非 doc=UTF-16；分别用 emoji 用例验收 |
| Unicode 转义使原始 Trace 文本与正文表象不同 | Trace 应忠实记录模型实际输入；测试用 JSON 解码证明逻辑正文未变，工作区不做转义 |
| 转义不能消除广义提示注入 | 文档和指令继续把内容标为不可信资料，不以此替代权限、能力和引用约束 |

## 11. 明确不采用的其他方案

1. **恢复独立证据层**：重新引入角色与时间线错位，不能解决根本问题。
2. **只调大结果阈值**：只能推迟触发，无法解决任意长正文和固定上下文窗口。
3. **继续外层二分，只把 `None` 当成另一个方向**：字符与 token 混合、候选非单调，仍可能漏掉合法预览；应统一计量后搜索。
4. **覆盖旧证据为最新正文**：破坏已发送消息和旧引用的可审计性。
5. **永远展示第一次读取的旧正文**：一致性虽恢复，但隐藏同一 Run 内的真实更新，并可能让分页错位。
6. **只把 `truncated` 改成 true**：若没有按展示终点计算的恢复位置，模型仍可能把源 `nextOffset` 当作续读点而跳过未展示正文。
7. **每轮随机定界符**：可增加实现与缓存复杂度；本批采用确定性的序列化转义，并用最终消息安全测试验收。
