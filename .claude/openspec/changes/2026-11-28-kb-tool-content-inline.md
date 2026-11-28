# API 变更提案：知识工具正文内联与移除首轮预取

## 背景

对话 369 的复盘确认：`kb_read` 实际读到了正文，但正文只进入独立证据层，并被编译成位于本轮问题之前的 `user` 消息；`role="tool"` 的 JSON 只含 `evidenceId` 等元数据。模型因此把正文误判为用户贴入内容，认为 `kb_read` 返回空。首轮预取已在版本 3 默认关闭，且会在模型决策前替模型检索，不符合 Agent 循环职责。

本契约同时纳入同批审查发现的快照一致性、结构化预览、上下文预算与定界符逃逸修复；修复设计见[知识工具正文内联审查问题修复方案](../../../docs/ai-refactor/fix/KB_TOOL_CONTENT_INLINE_REPAIR_PLAN.md)。

## Harness 工具结果契约

- `kb_read` 返回的 JSON 增加 `content: string`，内容为本次读取并登记后的正文；`evidenceId`、`ref`、`subtype`、`title`、`locator`、`truncated`、`nextOffset`、`notices` 保持不变。
- `kb_grep` 与 `kb_search` 的每个结果对象增加 `content: string`，内容分别为命中上下文和合并后的命中正文；三个工具的 `content` 均取登记后的 `EvidenceItem.content`。
- 证据按“规范化位置 + 快照版本 + 正文 UTF-8 字节的 SHA-256”去重。显式 `position_version` 优先，否则使用内容版本；同位置正文或版本变化时追加新证据编号，旧编号及其正文不可覆盖或重排，重复相同快照仍复用编号。
- 同一份正文仍完整登记到 `run.workspace.evidence`，供引用核验、`citation` 事件与过程视图投影使用；不因为正文进入工具结果而放宽权限或引用校验。
- `kb_read` 声明列表类结果相同的完整展示上限，默认长度一页不进入 workspace result 引用。

### 展示裁剪与列表预览

- 单文档或列表条目的模型可见正文被裁短为当前登记正文的前缀时，增加 `contentTruncated=true`；源读取的 `truncated`、`nextOffset`、`notices` 不改写。
- 单文档同时返回 `contentNextOffset`（整数或 `null`）；列表条目仅在 locator 含整数 `offset` 时返回该字段。`doc:` 使用 Python 字符数，其他 ref 使用 UTF-16 code unit，续读必须重复原 `subtype` 和原读取范围。
- 已带 `contentTruncated=true` 的结果允许再次预览；旧 `contentNextOffset` 只接受非负整数或 `null`，并始终根据原 `locator.offset` 与当前可见前缀重算。非法展示字段组合按不支持的结构化输入处理。
- 对全部条目都直接含字符串 `content` 的对象列表，先保留所有可保留条目的元数据和定位，再按统一正文水位公平收缩；短正文完整保留。只有元数据骨架也放不下时才省略尾部条目，并累计既有 `omitted`。
- `omitted.results` 只表示整条省略，不表示正文裁短；无正文列表、混合列表及嵌套正文继续保持完整条目前缀规则。
- 恢复完整正文使用 `kb_read` 明确支持的参数映射，例如资料 grep 的 `pageNo` 映射为同页 `start_page=end_page=pageNo`；`chunkStart/chunkEnd/sectionPath` 等不得原样透传，应先通过大纲或限定检索取得支持的范围。

## 上下文契约

- 工具结果仍以 `role="tool"` 消息进入模型上下文，并用既有 `<untrusted-evidence>` 定界；同一 Run 内多轮的工具调用 id 前缀规则不变。
- 不再把工具证据编译为位于本轮问题之前的独立 `user` 证据消息。
- ActionPlane 按字符量纲生成结构化观察；ContextBuilder 对支持的 JSON 对象只调用一次统一预览器，并以 token 直接评价转义、包装及完整结果引用后的最终候选，不再使用外层字符二分。最小骨架可放时必须返回合法且不超预算的 JSON；只有不支持或最小骨架也超预算时才使用既有非结构化降级。
- 工具交换初始使用剩余可变窗口的一半。工具未用完的额度直接给历史；历史选择后仍有未用额度且工具发生过收缩或省略时，从原始 `run.tool_exchanges` 重选，工具获得扣除实际历史用量后的余额。最终消息、Manifest 与选中层只使用同一轮结果。
- 工具交换按 assistant 调用层与最终转义包装结果层核算实际用量。先收缩最早结果；不可压缩层仍超额时，从最早开始省略完整 assistant/tool 交换，不产生孤儿消息。
- 分层预算不替代完整消息口径。完整 `CompiledContext.token_count` 继续包含消息信封、工具定义和视觉附件，并由既有 `BudgetMiddleware` 最终校验；双侧饱和时允许该门禁拒绝，不新增信封预算算法。
- 在唯一不可信内容包装出口把正文中字面 `<untrusted-evidence>` 与 `</untrusted-evidence>` 的起始 `<` 转为六个 ASCII 字符 `\u003c`。转义只影响模型消息，JSON 解码后的逻辑正文、工作区原文、引用事件和持久化数据不变。
- `result_ref` 仍只用于 Trace/工作区诊断，不新增按它读取的工具；恢复正文回到 `kb_read`。

## 配置契约

- 删除 `HarnessRuntimeSettings.prefetch_enabled` 与 Nacos `harness.prefetch-enabled`。
- Harness 不再在第一次模型调用前执行任何检索；是否检索、何时检索、使用哪个检索工具全部由模型决定。
- 历史 Nacos 中残留的 `prefetch-enabled` 键按 Pydantic 未声明字段处理，不再产生行为。

## 明确不做

- 不改变引用编号格式、引用核验、权限过滤、范围确认或运行结束释放会话的规则；既有证据编号不可变，新快照只追加编号。
- 不新增或修改终端用户可见文案；工具 DESCRIPTION 与参数 schema 的补充仅属于模型可见契约。
- 不改变 Java REST/OpenAPI 契约；本次只涉及 Python Harness 内部模型上下文与工具返回结构。
- 不恢复独立证据层或首轮预取，不承诺消除广义提示注入，不承诺 token 非单调条件下数学意义上的最大正文前缀。

## 验证计划

- Python 单测覆盖正文内联、快照追加与去重、长命中定位保留、统一字符/token 计量、展示裁剪与重复预览、双向预算回收、完整交换配对、定界符转义及工作区原文不变。
- 使用脚本化 Harness 验证多次长读取、按实际 `contentNextOffset` 保留原范围续读、同 Run 更新重读、无独立证据 `user` 消息和无首轮预取。
- 运行修复方案指定的定向 pytest、`ai-service` 全量 pytest 与 `git diff --check`。真实模型重放若未执行，必须在验收记录中明确标为未验证。
