# Changelist：上下文总上限的后续修复

> 分支：`dev` | 完成日期：2026-12-27 | 前一批：[`2026-12-27-context-max-tokens.md`](./2026-12-27-context-max-tokens.md) | 契约：[`2026-12-27-chat-message-error-category.md`](../../.claude/openspec/changes/2026-12-27-chat-message-error-category.md)

## 概览

会话超限的提示在刷新后仍然显示，且不再带无效的「重试」；单门大课的目录超过展示上限时逐级保留，不再整门消失；清理裁剪删除后留下的无用代码；修正一条会误报的浏览器用例。

- **改动范围**：新增 **3** 个文件、修改 **27** 个文件、删除 0 个文件，合计 **+549 / −400** 行，不含本清单。以提交前的 `git diff HEAD --numstat` 和未跟踪文件行数为准。
- **不在范围内**：管理台 `fast` 卡片的说明等用户确认文案后再改；未跟踪的 `agent-review/`、`generated-images/` 不提交。

### 按模块分布

| 模块 | 新增 | 修改 | 删除 | 行数变化 |
|---|---:|---:|---:|---:|
| `services/ai`、`infra/sql`、`openapi` | 1 | 6 | 0 | `+27 / -2` |
| `apps/web` | 1 | 5 | 0 | `+52 / -14` |
| `ai-service`（Harness） | 0 | 3 | 0 | `+152 / -269` |
| 测试 | 0 | 10 | 0 | `+264 / -107` |
| 文档 | 1 | 3 | 0 | `+54 / -8` |

### 验证结果

单测在宿主机运行，E2E 使用本机 Docker 全栈和脚本化供应商，没有调用真实模型。

| 检查项 | 方式 | 实际结果 |
|---|---|---|
| 新用例先失败 | Web 3 个文件；Python 2 个文件 | Web **4 failed / 40 passed**；Python **3 failed / 68 passed** |
| Python 单测 | 每个测试文件一个 `pytest` 进程，BLAS 单线程 | **863 passed / 22 skipped / 7 failed**；失败的都是真实 RapidOCR 用例，其中 5 条单独运行通过，另外 2 条在改动前同样失败 |
| 新旧预览对照 | 3000 个随机平铺结果、1500 个随机嵌套结果 | 平铺结果 2939 个一致，61 个因不再计入「省略 0 条」而多放了条目；全部不超限；嵌套结果的顺序与省略条数全部正确 |
| Java 单测 | `mvn -o test -pl ai` | **151 passed** |
| Web 单测 | `vitest run`、`tsc --noEmit` | **2314 passed**，类型检查通过 |
| Ctrl+点击用例 | 重复 20 次 | 修正前 **16 passed / 4 failed**，修正后 **20 passed** |
| 真实栈 E2E | `python -m evals.run_realstack_e2e --groups process,retrieval,content-inline` | `process` **2 passed**；`retrieval` **20 passed / 14 skipped**；`content-inline` **6 passed** |
| 超限真实栈验收 | 一次性脚本，经管理台、网关与用户页面 | **8 项全部通过**；刷新前后都显示确认文案，没有「重试」和通用提示；桌面与移动端截图已核对 |
| 恢复 | 各次运行报告与数据库核对 | 用户配置的 `stepfun` 绑定原样恢复，临时供应商、容器、超管已删除 |

**未执行**：真实模型验证；`apps/web` 产物体积门禁。

## `services/ai`、`infra/sql`、`openapi`

失败类别落库并随会话详情下发。

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `services/api/anynote-api-ai/src/main/java/com/anynote/ai/api/model/po/ChatMessage.java` | 修改 | +5 / -0 | 消息实体映射失败类别 |
| `services/ai/src/main/java/com/anynote/ai/service/impl/AgentRunServiceImpl.java` | 修改 | +5 / -0 | 失败时把错误类别随回答落库，取消不记；刷新后才能知道失败原因 |
| `services/ai/src/main/java/com/anynote/ai/model/vo/ChatMessageVO.java` | 修改 | +4 / -0 | 会话详情下发失败类别 |
| `services/ai/src/main/resources/mapper/ChatMessageMapper.xml` | 修改 | +2 / -1 | resultMap 与列清单补新列 |
| `infra/sql/anynote.sql` | 修改 | +1 / -0 | 建表语句补 `error_category` |
| `infra/sql/migrations/2026-12-27-chat-message-error-category.sql` | 新增 | +9 / -0 | 已有库的迁移，手动执行；已有消息保持为空 |
| `openapi/specs/ai.json` | 修改 | +1 / -1 | **生成物**：`pnpm openapi:generate` 产出，CI 卡 diff；只新增 `ChatMessageVO.errorCategory` |

## `apps/web`

超限提示刷新后保留，且不带重试。

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `apps/web/src/features/ai/use-chat-stream.ts` | 修改 | +8 / -0 | 失败事件的类别记到助手消息，历史恢复时带回 |
| `apps/web/src/features/ai/schemas.ts` | 修改 | +1 / -0 | 会话消息契约补可空的失败类别 |
| `apps/web/src/features/ai/components/chat-error-alert.tsx` | 新增 | +27 / -0 | 从对话面板抽出的失败提示，不传重试回调时不显示按钮 |
| `apps/web/src/features/ai/components/message-item.tsx` | 修改 | +4 / -0 | 超限消息在原位置显示确认过的文案，替换会误导用户的「换个说法再试」 |
| `apps/web/src/features/ai/components/chat-panel.tsx` | 修改 | +7 / -13 | 超限时不再显示底部错误条，避免重复提示和无效的重试；其他失败不变 |
| `apps/web/src/lib/ai/sse.ts` | 修改 | +5 / -1 | 超限类别与文案提为常量，供消息组件与允许列表共用 |

## `ai-service`（Harness）

修复大目录不可见，并清理裁剪删除后的无用代码。

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/harness/action/preview.py` | 修改 | +150 / -243 | 嵌套列表逐级保留前缀并记录省略条数，修复整门课不可见；删除二次预览和计量函数参数，正文与列表共用一套长度查找 |
| `ai-service/harness/action/plane.py` | 修改 | +2 / -5 | 不再保存没有读取方的完整结果 |
| `ai-service/harness/models.py` | 修改 | +0 / -21 | 删除观察上的结果引用和工作区的完整结果存取 |

## 测试

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `apps/web/e2e/support/agent-retrieval.ts` | 修改 | +11 / -7 | 改为等待目标页面的导航响应；原先等待的新页面事件偶尔不触发，用例会误报 |
| `apps/web/src/features/ai/__tests__/use-chat-stream.test.tsx` | 修改 | +45 / -0 | 失败类别记录、取消不记、历史恢复 |
| `apps/web/src/features/ai/components/__tests__/message-item.test.tsx` | 修改 | +34 / -0 | 超限消息的文案与无重试按钮，其他失败沿用通用提示 |
| `apps/web/src/features/ai/components/__tests__/chat-panel.test.tsx` | 修改 | +29 / -0 | 超限只提示一次且无重试，其他失败仍可重试 |
| `services/ai/src/test/java/com/anynote/ai/service/impl/AgentRunServiceImplTest.java` | 修改 | +20 / -1 | 各失败类别随消息落库，连接失败与取消两条路径 |
| `services/ai/src/test/java/com/anynote/ai/model/vo/ChatMessageVOTest.java` | 修改 | +13 / -0 | 失败类别原样下发，没有记录时为空 |
| `ai-service/tests/test_action_preview.py` | 修改 | +76 / -91 | 嵌套目录逐级保留、同级省略计数、能完整放下时不加省略字段；处理见「旧用例处理」 |
| `ai-service/tests/test_knowledge_tools.py` | 修改 | +35 / -2 | 复现用例：8 章 × 7 节的课程经 `kb_outline` 后仍可见；去掉对结果引用的断言 |
| `ai-service/tests/test_action.py` | 修改 | +1 / -5 | 去掉对结果引用的断言 |
| `ai-service/tests/test_harness_rules.py` | 修改 | +0 / -1 | 复杂度例外清单减少一个函数 |

## 文档

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `.claude/openspec/changes/2026-12-27-chat-message-error-category.md` | 新增 | +29 / -0 | 接口变更提案：字段、页面行为与部署顺序 |
| `docs/ai-refactor/AI_REFACTOR_PLAN.md` | 修改 | +7 / -6 | 「压缩与大结果」同步逐级保留规则，删除完整结果留存的描述 |
| `docs/ai-refactor/AI_MILESTONES.md` | 修改 | +17 / -1 | 新增后续修复与验证记录 |
| `docs/ai-refactor/harness-dev-guide/HARNESS_DEV_GUIDE.md` | 修改 | +1 / -1 | 更新允许超标的函数数 |

## 旧用例处理

`test_action_preview.py` 删除 5 个测试函数，它们只测已删除的能力，生产代码没有调用。

| 原用例 | 处理 |
|---|---|
| `test_shrinking_a_preview_again_accumulates_omitted_counts`、`test_document_repreview_recalculates_from_original_offset_including_empty_content`、`test_content_list_omits_only_tail_when_metadata_skeletons_do_not_fit` | 删除：对预览再次压缩 |
| `test_structured_preview_uses_the_supplied_measure_for_all_candidates` | 删除：自定义计量函数 |
| `test_display_reserved_field_conflicts_fall_back` | 删除：识别上一次预览写入的字段 |
| `test_metadata_alone_over_budget_or_reserved_key_falls_back`、`test_content_list_omits_last_skeleton_without_prior_omitted_counts` | 保留仍有效的断言并改名 |

## 审计要点

1. **部署顺序**：先执行 SQL，再部署 Java 和 `apps/web`。列不存在时，读取会话会直接报错。
2. **历史消息**：迁移前已经超限的消息没有类别，刷新后仍显示原来的通用提示。
3. **工具结果的形状**：嵌套目录超过展示上限时，`omitted` 可能出现在任意一级；顶层的 `omittedHint` 说明不变。
4. **浏览器用例的断言**：现在断言新标签页的地址和 200 响应，不再持有新页面对象。
