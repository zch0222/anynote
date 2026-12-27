# Changelist：上下文只设一个总上限，由模型供应商配置

> 分支：`dev` | 完成日期：2026-12-27 | 契约：[`2026-12-27-context-max-tokens.md`](../../.claude/openspec/changes/2026-12-27-context-max-tokens.md)

## 概览

Harness 不再每轮把上下文裁到 24000 token 以内，改为完整携带历史和全部工具轮次，只受一个总上限约束。上限放在模型供应商配置里，默认 500000；超过时停止本次运行并提示新建会话。

- **改动范围**：新增 **4** 个文件、修改 **56** 个文件、删除 0 个文件，合计 **+940 / −982** 行，不含本清单。以提交前的 `git diff HEAD --numstat` 和未跟踪文件行数为准。
- **不在范围内**：未跟踪的 `agent-review/`、`generated-images/` 在开工前已存在，没有改动，也不提交。

### 按模块分布

| 模块 | 新增 | 修改 | 删除 | 行数变化 |
|---|---:|---:|---:|---:|
| `ai-service`（Harness） | 0 | 7 | 0 | `+70 / -244` |
| `services/ai`、`infra/sql`、`openapi` | 1 | 10 | 0 | `+51 / -3` |
| `apps/web` | 0 | 2 | 0 | `+2 / -0` |
| `apps/manage` | 0 | 4 | 0 | `+32 / -0` |
| `ai-service/evals` | 0 | 3 | 0 | `+4 / -2` |
| 测试 | 2 | 23 | 0 | `+656 / -691` |
| 文档 | 1 | 7 | 0 | `+125 / -42` |

### 验证结果

单测在宿主机运行，E2E 使用本机 Docker 全栈和脚本化供应商，没有调用真实模型。

| 检查项 | 方式 | 实际结果 |
|---|---|---|
| 新用例先失败 | 新用例跑旧实现（5 个上下文与循环测试文件） | **19 failed / 61 passed** |
| Python 单测 | `ai-service` 每个测试文件一个 `pytest` 进程，不含 `test_pdf_ocr.py` | **846 passed / 22 skipped / 1 failed**；失败的是 `test_evals_corpus_v2.py` 的真实 RapidOCR 用例，改动前同样失败 |
| PDF 非真实 OCR | `OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 pytest tests/test_pdf_ocr.py -k 'not real_rapidocr'` | **23 passed / 6 deselected** |
| 结构门禁 | `pytest tests/test_harness_rules.py` | **5 passed** |
| Java 单测 | `mvn -o test -pl ai` | **149 passed** |
| 管理台 | `vitest run`、`nuxt typecheck`、`eslint` | **202 passed**，类型检查与 lint 通过 |
| Web 文案复现 | `vitest run src/lib/ai/__tests__/sse.test.ts` | 修复前 **1 failed / 12 passed**，修复后 **13 passed** |
| Web 单测 | `vitest run`、`tsc --noEmit` | **2310 passed**，类型检查通过；首次与其他任务并行时有 10 条失败，单独重跑全部通过 |
| 契约 | `pnpm openapi:generate` | 只有 `ai.json` 变化，均为预期字段 |
| 真实栈 E2E（首次） | `python -m evals.run_realstack_e2e --groups process,retrieval,content-inline --base-url http://localhost:3000` | `process` **2 passed**；`retrieval` **20 passed / 14 skipped**；`content-inline` **6 passed**。在 `apps/web` 加入新文案之前运行 |
| 真实栈 E2E（最终镜像） | 同上；`retrieval` 另单独重跑 2 次 | `process` **2 passed**；`content-inline` **6 passed**；`retrieval` 三次均为 **19 passed / 1 failed / 14 skipped**，失败的都是「知识库入口问答带引用…」里 Ctrl+点击引用打开新标签页的一步，桌面与移动端轮流出现 |
| 上述失败的对照 | 同一条用例重复 20 次，分别用最终镜像和 `HEAD` 源码构建的 `apps/web` 镜像 | 两边都是 **16 passed / 4 failed**，失败与本次改动无关，未修 |
| E2E 恢复 | 各次运行报告 | `agent_main` 绑定、临时供应商、容器、临时超管全部恢复 |
| 管理台 E2E | `playwright test provider-context-limit.spec.ts` | **1 passed**；表单、表格截图核对过，表单含深浅两态 |
| 上限真实栈验收 | 一次性脚本：在管理台页面改上限，再经网关和用户页面提问 | **8 项全部通过**：默认 500000 时约 4.3 万 token 的提问正常；改为 32000 后下一次运行停止、不调用模型、清单仍含全部历史、页面显示确认文案；新建会话正常；改回后同一会话恢复 |

**未验证**：真实模型下的首字延迟、缓存命中和回答质量，本机没有供应商配置。

## `ai-service`（Harness）

上下文由每轮分配窗口改为完整携带加一个总上限。

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/harness/context/builder.py` | 修改 | +44 / -238 | 删除窗口分配（历史限额与截断、同轮平摊、旧轮次省略、反复试算）、无调用方的 `_evidence_layer` 和模型无法使用的「完整结果引用」；历史、问题、全部工具轮次完整编译，只追加不裁剪；思考只在配置为原样回传时携带并计量 |
| `ai-service/harness/loop.py` | 修改 | +5 / -4 | 开跑时从供应商快照读取一次上限，用量超过时停止并使用确认过的文案，不调用模型 |
| `ai-service/harness/models.py` | 修改 | +5 / -0 | `RunContext` 新增 `logical_model`，循环与上下文构建取同一个逻辑模型名 |
| `ai-service/models/catalog.py` | 修改 | +15 / -0 | 供应商快照新增必填 `context_max_tokens`；新增按逻辑模型取上限的方法和「是否原样回传思考」判断 |
| `ai-service/core/config.py` | 修改 | +0 / -1 | 删除 `context_tokens`，避免与供应商配置形成两处上限 |
| `ai-service/core/errors.py` | 修改 | +1 / -0 | 新增超限文案常量 |
| `infra/docker/nacos/configs/anynote-ai-harness.yml` | 修改 | +0 / -1 | 模板删除 `context-tokens`；线上残留的键会被忽略 |

## `services/ai`、`infra/sql`、`openapi`

供应商配置新增字段，并下发到内部快照。

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `services/ai/src/main/java/com/anynote/ai/model/po/ModelProviderPO.java` | 修改 | +5 / -0 | 映射新列 |
| `services/ai/src/main/java/com/anynote/ai/model/dto/ModelProviderCreateDTO.java` | 修改 | +7 / -0 | 新增请求的必填字段与 32000–1000000 校验 |
| `services/ai/src/main/java/com/anynote/ai/model/dto/ModelProviderUpdateDTO.java` | 修改 | +7 / -0 | 更新请求的必填字段与 32000–1000000 校验 |
| `services/ai/src/main/java/com/anynote/ai/model/vo/ModelProviderAdminVO.java` | 修改 | +3 / -0 | 管理视图返回上限供列表与表单回填 |
| `services/ai/src/main/java/com/anynote/ai/model/vo/ModelProviderSnapshotVO.java` | 修改 | +6 / -0 | 内部快照的供应商条目带上限，Python 才能读到 |
| `services/ai/src/main/java/com/anynote/ai/service/impl/ModelProviderServiceImpl.java` | 修改 | +4 / -0 | 新增、更新、管理视图和内部快照四处传递上限 |
| `services/ai/src/main/java/com/anynote/ai/service/impl/AgentRunServiceImpl.java` | 修改 | +5 / -0 | `BUDGET_CONTEXT_TOKENS` 单独映射为确认过的文案；原先与其他 `BUDGET_*` 共用一句，会让用户误以为要拆问题 |
| `services/ai/src/main/resources/mapper/ModelProviderMapper.xml` | 修改 | +3 / -2 | resultMap 与列清单补新列 |
| `infra/sql/anynote.sql` | 修改 | +1 / -0 | 建表语句补新列，默认 500000 |
| `infra/sql/migrations/2026-12-27-model-provider-context-max-tokens.sql` | 新增 | +9 / -0 | 已有库的迁移，手动执行；已有供应商取默认值 |
| `openapi/specs/ai.json` | 修改 | +1 / -1 | **生成物**：`pnpm openapi:generate` 产出，CI 卡 diff；只新增 `contextMaxTokens` 及其必填声明，评审请看 Java DTO |

## `apps/web`

用户看到的超限提示。

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `apps/web/src/lib/ai/sse.ts` | 修改 | +1 / -0 | 错误文案允许列表加入超限文案；缺少时页面会换成「服务暂时不可用，请稍后重试」 |
| `apps/web/src/lib/ai/__tests__/sse.test.ts` | 修改 | +1 / -0 | 复现用例：超限文案原样保留 |

## `apps/manage`

管理台可以查看和修改上限。

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `apps/manage/app/lib/schemas/model-provider.ts` | 修改 | +18 / -0 | 契约、默认值 500000、解析与越界提示 |
| `apps/manage/app/composables/ai/useModelProviders.ts` | 修改 | +2 / -0 | 保存时以整数提交上限 |
| `apps/manage/app/components/ai/models/ProviderFormSlideover.vue` | 修改 | +8 / -0 | 表单新增字段与说明 |
| `apps/manage/app/components/ai/models/ProviderTable.vue` | 修改 | +4 / -0 | 表格新增「上下文上限」列 |

## `ai-service/evals`

评测与真实栈脚本适配新的必填字段。

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/evals/realstack.py` | 修改 | +1 / -0 | 临时脚本化供应商的创建请求补 `contextMaxTokens`，否则被 Java 必填校验拒绝 |
| `ai-service/evals/run_agent_eval.py` | 修改 | +2 / -2 | 离线快照补上限；解析工具结果时不再剥离已删除的「完整结果引用」 |
| `ai-service/evals/run_indexing.py` | 修改 | +1 / -0 | 离线索引替身的供应商快照补必填上限 |

## 测试

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/tests/conftest.py` | 修改 | +26 / -4 | 新增 `make_catalog` 构造可指定上限的模型目录，删除计数器的截断方法 |
| `ai-service/tests/test_context.py` | 修改 | +96 / -17 | 历史完整携带、换行密集历史只计数一次、历史引用编号说明、思考仅在回传时计量 |
| `ai-service/tests/test_context_invariants.py` | 修改 | +39 / -113 | 改写：随机流程下每轮只追加，历史、思考、结果全部完整，调用与结果成对 |
| `ai-service/tests/test_context_tool_exchange.py` | 修改 | +42 / -526 | 删除只测裁剪的用例，新增全部轮次完整携带、并行六个嵌套目录全部可见；处理见「旧用例处理」 |
| `ai-service/tests/test_harness_loop.py` | 修改 | +77 / -2 | 上限取自供应商、等于上限放行、超过即停、工具轮后超限不丢历史、未绑定模型时失败 |
| `ai-service/tests/test_harness_knowledge_agent.py` | 修改 | +38 / -16 | 早期读取到最后一轮仍完整可见；1.3 万字提问加漏标来源的长草稿能完成退回修改 |
| `ai-service/tests/test_models.py` | 修改 | +31 / -0 | 上限按绑定供应商解析，缺失或非正数拒绝 |
| `ai-service/tests/test_runtime.py` | 修改 | +42 / -2 | 改配置后下一次新运行生效，已创建的运行不受影响 |
| `ai-service/tests/test_clients.py` | 修改 | +2 / -0 | 快照客户端能解析 `contextMaxTokens` |
| `ai-service/tests/test_evals_realstack.py` | 修改 | +1 / -0 | 临时供应商请求体包含上限 |
| `ai-service/tests/test_evals_agent_runner.py` | 修改 | +2 / -2 | 去掉对已删除引用尾注的剥离 |
| `ai-service/tests/test_harness_view.py` | 修改 | +2 / -3 | 改用带供应商的模型目录 |
| `ai-service/tests/test_auth_api.py` | 修改 | +2 / -2 | 改用带供应商的模型目录 |
| `ai-service/tests/knowledge_fakes.py` | 修改 | +1 / -1 | 供应商替身补必填上限 |
| `ai-service/tests/test_evals_indexing_admin.py` | 修改 | +1 / -0 | 供应商替身补必填上限 |
| `ai-service/tests/test_indexing_models_embedding.py` | 修改 | +1 / -0 | 供应商替身补必填上限 |
| `ai-service/tests/test_indexing_pipeline.py` | 修改 | +1 / -0 | 供应商替身补必填上限 |
| `ai-service/tests/test_kb_view_doc.py` | 修改 | +1 / -0 | 供应商替身补必填上限 |
| `ai-service/tests/test_visual_channel.py` | 修改 | +1 / -0 | 供应商替身补必填上限 |
| `services/ai/src/test/java/com/anynote/ai/controller/ModelProviderAdminControllerTest.java` | 修改 | +90 / -3 | 新增与更新的越界、缺失、边界值校验，断言文案且只有该字段报错 |
| `services/ai/src/test/java/com/anynote/ai/service/impl/ModelProviderServiceImplTest.java` | 修改 | +9 / -0 | 新增、更新、列表、快照都带出上限 |
| `services/ai/src/test/java/com/anynote/ai/service/impl/AgentRunServiceImplTest.java` | 修改 | +1 / -0 | 超限类别返回确认过的文案 |
| `apps/manage/test/app/model-provider.test.ts` | 修改 | +24 / -0 | 解析边界、越界提示、预填与回填 |
| `apps/manage/test/app/save-provider.test.ts` | 新增 | +57 / -0 | 新增与编辑的提交体，编辑留空的 API Key 不提交 |
| `apps/manage/e2e/provider-context-limit.spec.ts` | 新增 | +69 / -0 | 真实栈浏览器用例：默认值、越界提示、保存回显、刷新后保留；结束时删除自建供应商 |

## 文档

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `.claude/openspec/changes/2026-12-27-context-max-tokens.md` | 新增 | +55 / -0 | 接口变更提案：字段、行为、文案、部署顺序与验证计划 |
| `CLAUDE.md` | 修改 | +2 / -2 | Harness 边界注明上限只取供应商配置；同步简化方案的指针描述 |
| `docs/ai-refactor/AI_REFACTOR_PLAN.md` | 修改 | +12 / -16 | 「压缩与大结果」改为总上限规则，删除窗口分配描述与旧预算值 |
| `docs/ai-refactor/AI_MILESTONES.md` | 修改 | +34 / -1 | 新增本次实施与验证记录，更新 M16.8 参数校准条目 |
| `docs/ai-refactor/harness-dev-guide/HARNESS_DEV_GUIDE.md` | 修改 | +9 / -10 | 规则登记表改写第 4 条、删除历史限额，后续编号前移 |
| `docs/ai-refactor/harness-simplification/HARNESS_SIMPLIFICATION_PLAN.md` | 修改 | +9 / -9 | D5、§4.2、§4.4、A14 与风险表同步为总上限规则 |
| `docs/manage/MANAGE_PLAN.md` | 修改 | +3 / -3 | 供应商列表、表单与测试范围补上限字段 |
| `docs/manage/README.md` | 修改 | +1 / -1 | 功能概述补上限字段 |

## 旧用例处理

删除或替换 24 个测试函数，它们断言的窗口分配、历史限额或截断已不存在。

| 原用例（`test_context_tool_exchange.py`，除注明外） | 处理 |
|---|---|
| `test_shrink_result_*`（4 个）、`test_unshrinkable_result_is_replaced_by_a_note_instead_of_being_returned_whole`、`test_same_round_result_budget_is_shared_fairly`、`test_tiktoken_counter_truncates_text_to_token_budget` | 删除：只测收缩、平摊与截断算法 |
| `test_builder_truncates_oldest_tool_results_but_keeps_pairs`、`test_builder_shrinks_oldest_json_result_by_whole_rows_and_keeps_count`、`test_exchange_keeps_latest_round_and_drops_older_ones_when_budget_is_short`、`test_slight_exchange_overflow_keeps_more_than_half_the_results`、`test_empty_history_returns_all_unused_budget_to_tool_exchanges`、`test_short_history_returns_its_unused_budget_and_keeps_manifest_consistent` | 由 `test_all_rounds_are_sent_in_full_and_match_manifest` 替代 |
| `test_parallel_document_results_keep_all_calls_with_legal_json` | 由 `test_parallel_nested_outlines_are_all_visible` 与随机流程用例替代 |
| `test_long_history_uses_quarter_window_and_short_tools_leave_budget`、`test_long_history_and_tools_keep_pairs_layer_budget_and_final_gate`、`test_long_history_and_long_tool_exchanges_both_fit_window`、`test_context_invariants.py` 的 `test_allocation_rules_hold_for_random_flows` | 由 `test_context_only_appends_across_rounds` 替代 |
| `test_context.py` 的 `test_history_is_capped_at_quarter_window_without_calling_another_model`、`test_latest_oversized_history_is_truncated_and_marked` | 由 `test_history_is_sent_in_full` 替代 |
| `test_truncated_history_preserves_citation_notice_and_source_titles` | 由 `test_history_citation_numbers_are_marked_as_expired` 替代 |
| `test_minimum_envelope_regression_terminates_and_keeps_tool_result`、`test_newline_dense_history_and_reads_fit_with_bounded_counts`、`test_large_question_bounds_history_and_counts` | 由 `test_newline_dense_history_is_counted_once` 替代 |

## 审计要点

1. **历史没有单独限额**：长会话每次请求都带全部历史，费用、首字延迟和 `trace.context` 落库体量随会话增长，直到供应商上限为止。
2. **上限要按模型填写**：默认 500000 会超过部分模型的真实上下文长度，超出后供应商拒绝请求，用户看到的是「模型服务暂时不可用，请稍后重试」。
3. **部署顺序**：SQL → Java → Python、管理台与 `apps/web`。Python 对 `contextMaxTokens` 没有默认值，先于 Java 部署会让新运行全部失败。
4. **超限文案要经过三层**：Python 事件、Java 按类别映射、`apps/web` 允许列表。漏掉任何一层，用户都看不到确认过的文案。
5. **会话不锁定**：超限后同一会话仍可提问，但会继续停止，直到调高上限或新建会话。刷新页面后，这类失败显示原有的通用提示「这次没有生成内容，可以换个说法再试。」，本次没有改。
