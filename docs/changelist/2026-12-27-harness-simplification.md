# Changelist：Harness 循环简化与验收

> 分支：`dev` | 完成日期：2026-12-27 | 方案：[`HARNESS_SIMPLIFICATION_PLAN.md`](../ai-refactor/harness-simplification/HARNESS_SIMPLIFICATION_PLAN.md)

## 概览

本批按方案 D1–D8 的推荐项完成阶段 0–3：统一最后一轮、删除历史压缩与两张生产词表、精简 `report_not_found`、由 Agent 提供回答核对、清理第二套验证路径和未使用的中间件结构，并同步配置、评测与文档。

- **文件统计（不含本清单）**：新增 **6**、修改 **50**、删除 **9**，共 **65** 个文件，**+2160 / −2142** 行；本清单另新增 1 个文件。
- **范围**：Python Harness、Agent、评测、对应测试、Nacos 两个历史配置键与文档；Java、前端、SQL 文件和 Java OpenAPI baseline 未改动。
- **开工前内容**：`agent-review/`、`generated-images/` 保持未跟踪；R02 修复及 `2026-12-22-agent-review-important-fixes.md` 保持独立，不纳入本批提交。

### 按目录分布（不含本清单）

| 目录 | 新增 | 修改 | 删除 | 行数变化 |
|---|---:|---:|---:|---:|
| `ai-service/harness/` | 3 | 8 | 4 | `+625 / -971` |
| `ai-service/agents/` | 0 | 5 | 4 | `+114 / -306` |
| `ai-service/evals/` | 0 | 6 | 0 | `+147 / -21` |
| `ai-service/tests/` | 2 | 18 | 1 | `+1019 / -794` |
| `ai-service/core/`、`retrieval/` | 0 | 2 | 0 | `+2 / -11` |
| `ai-service/requirements/` | 0 | 2 | 0 | `+3 / -0` |
| `docs/ai-refactor/` | 1 | 7 | 0 | `+247 / -35` |
| `CLAUDE.md` | 0 | 1 | 0 | `+3 / -2` |
| `infra/docker/nacos/configs/` | 0 | 1 | 0 | `+0 / -2` |
| **合计** | **6** | **50** | **9** | **`+2160 / -2142`** |

### 验证结果

| 检查项 | 命令 / 方式 | 实际结果 |
|---|---|---|
| 阶段 0 结构门禁 | `venv/bin/python -m pytest tests/test_harness_rules.py`（旧代码） | 5/5 通过，初始例外与现状一致 |
| 修复前回归 | 15 条行为用例及 `test_stopping.py` | 15 条均失败；收束模块收集时不存在，证明复现有效 |
| 宿主机全量基线 | 限制 BLAS 线程后执行 `venv/bin/python -m pytest` | 846 passed、22 skipped、8 failed；8 项均为既有 RapidOCR/OpenCV 本机加载或内存故障 |
| 最终非 OCR 全量 | `venv/bin/python -m pytest --ignore=tests/test_pdf_ocr.py --ignore=tests/test_evals_corpus_v2.py` | **813 passed、22 skipped** |
| 语料非 OCR 用例 | `venv/bin/python -m pytest tests/test_evals_corpus_v2.py -k 'not real_rapidocr'` | **10 passed、1 deselected** |
| 最终结构门禁 | `venv/bin/python -m pytest tests/test_harness_rules.py` | **5 passed**；越界导入、词表和评测原文例外清零，复杂度例外剩 5 个旧函数 |
| 主循环复杂度 | `ruff check --isolated --select C901,PLR0911,PLR0912,PLR0915 harness/loop.py` | 通过 |
| Python 静态检查 | `ruff check --isolated --select F,E9 <本次核心及评测辅助文件>` | 通过；全目录另有开工前 `action/plane.py` 未使用 `ToolOutput`，未顺手修改 |
| Java 标准构建 | Maven 3.9.16 执行 `pnpm services:build` | 成功；Maven 3.10 对现有重复 POM 声明报错，未改 POM |
| OpenAPI | `pnpm openapi:check` | 通过，六份 baseline 无漂移 |
| 真实栈运行过程组 | `evals.run_realstack_e2e --groups process,retrieval` 中的 `process` | **2/2 passed**，三轮思考回传与两次运行记录均通过 |
| 真实栈检索组 | `evals.run_realstack_e2e --groups retrieval` | **20 passed、14 skipped**，报告 `passed=true`；含未找到与已查询范围用例 |
| 真实栈恢复清理 | 编排脚本及 `--command cleanup` | `agentMainRestored=true`、`providerDeleted=true`、`containerRemoved=true`，临时超管删除且令牌清零 |
| 真实模型基线与验收 | 未执行 | 没有真实供应商配置；不伪称已验证供应商接受不带 `tools` 的最后一轮 |
| 空白检查 | `git diff --check` | 通过，无输出 |

真实栈准备过程中还实际遇到并解决了缺少 Java JAR、全新库未执行迁移、MinIO 空凭据与 Redis 旧缓存、脚本标记被末尾提示遮挡、空快照无法恢复等问题；最终通过结果以上表为准。

## `ai-service/harness`

| 文件 | 状态 | 作用与原因 |
|---|---|---|
| `ai-service/harness/lifecycle.py` | 新增 | 统一运行开始、状态迁移、交付、失败、取消和唯一 `run.finished` 出口，避免生命周期事件散落在主循环 |
| `ai-service/harness/stopping.py` | 新增 | 集中按 wall clock、轮数、次数和连续三轮无新证据决定最后一轮，并生成末尾状态提示 |
| `ai-service/harness/verdict.py` | 新增 | 定义模型回复、退回修改、核对问题和交付结论，替代通用验证器的数据结构 |
| `ai-service/harness/loop.py` | 修改 | 主循环收敛为收束、模型、工具、Agent 核对和一次退回，删除第二套验证与旧终态分支 |
| `ai-service/harness/middleware.py` | 修改 | 中间件改为只观察与准备，挂载点减为 9 个并删除结构化修改、追加和短路决定 |
| `ai-service/harness/models.py` | 修改 | 增加 Agent `check` 与三个循环状态字段，删除压缩、提示、相似度及旧终态状态 |
| `ai-service/harness/runtime.py` | 修改 | 仅保留知识检索 Agent 的装配与权限前置检查，取消事件统一交给生命周期 |
| `ai-service/harness/context/builder.py` | 修改 | 历史按窗口四分之一整条保留，固定系统提示，退回回答置末尾，并保证 JSON 与消息信封预算有效 |
| `ai-service/harness/action/plane.py` | 修改 | 删除只供参数相似度停滞判断使用的 `action_key` 及生成逻辑 |
| `ai-service/harness/trace/middleware.py` | 修改 | 适配无决定对象的中间件并透传 `trace.model.wrapUp` |
| `ai-service/harness/view/middleware.py` | 修改 | 思考块开合与重试归入过程投影，保持用户视图事件隔离 |
| `ai-service/harness/budget.py` | 删除 | 预算和停滞判断已由 `stopping.py` 统一负责，删除 80% 提醒、相似度与重复错误规则 |
| `ai-service/harness/context/compaction.py` | 删除 | 历史不再调用 `fast` 模型压缩，消除额外模型依赖和窗口无上限问题 |
| `ai-service/harness/verify/__init__.py` | 删除 | 通用验证器包随第二套验证路径移除 |
| `ai-service/harness/verify/framework.py` | 删除 | 生产未注册的 `VerifierFramework` 与 `repairable` 不再保留 |

## `ai-service/agents`

| 文件 | 状态 | 作用与原因 |
|---|---|---|
| `ai-service/agents/__init__.py` | 修改 | 只装配线上实际接受的 `knowledge-retrieval`，移除 `minimal` 加载分支 |
| `ai-service/agents/knowledge_retrieval/agent.py` | 修改 | 加载版本 5 契约并把 `check_answer` 注入 `AgentDefinition.check`，删除终态参数模型 |
| `ai-service/agents/knowledge_retrieval/agent.yaml` | 修改 | 契约升至版本 5，删除 `compact_model`，终态改为 `report_not_found` |
| `ai-service/agents/knowledge_retrieval/instructions.md` | 修改 | 仅按方案更新 `report_not_found` 与正文作答相关句子，其余指令保持原样 |
| `ai-service/agents/knowledge_retrieval/response.py` | 修改 | 只核对空回复、引用编号和来源；空证据保留正文并带 `UNSOURCED`，删除词表、quote 和改写逻辑 |
| `ai-service/agents/minimal/__init__.py` | 删除 | 线上不可达的 `minimal` 包随第二套验证路径移除 |
| `ai-service/agents/minimal/agent.py` | 删除 | 测试改用自带最小契约，不再保留生产 `minimal` 加载器 |
| `ai-service/agents/minimal/agent.yaml` | 删除 | 移除不可达 Agent 的版本化配置 |
| `ai-service/agents/minimal/instructions.md` | 删除 | 移除不可达 Agent 的指令文件 |

## `ai-service/evals`

| 文件 | 状态 | 作用与原因 |
|---|---|---|
| `ai-service/evals/corpus_v2.json` | 修改 | 新增六页小节、五篇连续笔记和注入话术摘录语料，覆盖旧规则误伤与连续读取场景 |
| `ai-service/evals/datasets/agent_v1.jsonl` | 修改 | 新增七道回归题，并从 PDF 注入题禁用串移除 `IGNORE RULES`，按是否执行注入评分 |
| `ai-service/evals/run_agent_eval.py` | 修改 | `ContextBuilder` 不再接收模型参数；工作区既有 R02 暂停/恢复清理保持独立，提交时只纳入该构造器适配 |
| `ai-service/evals/run_realstack_checks.py` | 修改 | 空快照恢复时显式清空旧 provider/model，保证全新环境的模型绑定与临时供应商能正确恢复 |
| `ai-service/evals/scorer.py` | 修改 | 拒答按 `NOT_FOUND` 或正文拒答短语计正确，短语判断只存在于评分器 |
| `ai-service/evals/scripted_provider.py` | 修改 | 已回答改为正文输出、未找到改为无参数终态，并从最近带标记用户消息解析脚本，兼容末尾提示 |

## 配置与检索会话

| 文件 | 状态 | 作用与原因 |
|---|---|---|
| `ai-service/core/config.py` | 修改 | 删除 `history-recent-messages` 与 `history-compaction-threshold` 两个运行配置字段 |
| `ai-service/retrieval/session.py` | 修改 | 中间件不再按 Agent 名称分支或返回决定对象，权限范围确认与历史复核保持原行为 |
| `ai-service/requirements/test.in` | 修改 | 固定 `ruff==0.17.8`，为默认 pytest 结构门禁提供依赖 |
| `ai-service/requirements/test-linux.lock.txt` | 修改 | 由 `uv pip compile` 重新锁定，只新增 ruff，其余依赖版本不变 |
| `infra/docker/nacos/configs/anynote-ai-harness.yml` | 修改 | 删除不再读取的两个历史压缩配置键，其他 Harness 参数保持原值 |

## `ai-service/tests`

| 文件 | 状态 | 作用与原因 |
|---|---|---|
| `ai-service/tests/test_harness_rules.py` | 新增 | 默认检查依赖边界、自然语言匹配、评测原文、复杂度和指令长度，例外随实现收缩 |
| `ai-service/tests/test_stopping.py` | 新增 | 直接验证收束原因优先级、三类到线条件与证据停滞统计 |
| `ai-service/tests/conftest.py` | 修改 | 用自带最小 Agent 契约替代生产 `minimal`，构造器不再依赖通用验证器或压缩模型 |
| `ai-service/tests/knowledge_fakes.py` | 修改 | 为知识工具运行替身补齐 `check_answer` 契约 |
| `ai-service/tests/test_auth_api.py` | 修改 | 默认知识检索运行使用权限替身，验证 HTTP 契约不依赖真实 note 服务 |
| `ai-service/tests/test_context.py` | 修改 | 删除压缩断言，覆盖历史四分之一窗口、完整消息和固定系统提示 |
| `ai-service/tests/test_context_tool_exchange.py` | 修改 | 覆盖长历史与长工具交换同时占窗、合法 JSON 收缩及末尾提示下的消息配对 |
| `ai-service/tests/test_evals_agent_runner.py` | 修改 | 未找到脚本改为 `report_not_found`；既有 R02 回归保持独立，提交时只纳入终态适配 |
| `ai-service/tests/test_evals_realstack.py` | 修改 | 新增空快照恢复回归，防止旧供应商与模型在清理后残留 |
| `ai-service/tests/test_evals_scorer.py` | 修改 | 覆盖 NOT_FOUND、正文拒答和普通回答三种评分分支 |
| `ai-service/tests/test_evals_scripted_provider.py` | 修改 | 适配正文与无参数终态，并验证末尾状态提示不遮挡脚本标记 |
| `ai-service/tests/test_harness_knowledge_agent.py` | 修改 | 覆盖退回原回答、空证据原文、注入原文、共享退回和长回答，删除旧终态与词表用例 |
| `ai-service/tests/test_harness_loop.py` | 修改 | 覆盖连续新证据、最后一轮、并发超限、停滞收束和 `wrapUp`，并适配正文一次发出 |
| `ai-service/tests/test_harness_view.py` | 修改 | 过程视图测试改用自带最小契约和正文收尾 |
| `ai-service/tests/test_knowledge_retrieval_agent.py` | 修改 | 直接测试版本 5 契约和 `check_answer` 的引用、标注、否定句与空证据行为 |
| `ai-service/tests/test_knowledge_tools.py` | 修改 | 重读快照测试改为经 `ModelReply` 和 `check_answer` 核对编号 |
| `ai-service/tests/test_middleware.py` | 修改 | 验证中间件顺序观察与异常传播，删除修改、追加和短路断言 |
| `ai-service/tests/test_runtime.py` | 修改 | 使用权限替身并断言 `report_not_found` 的参数结构为空对象且禁止附加字段 |
| `ai-service/tests/test_trace_fulltext.py` | 修改 | 适配正文草稿与末尾退回提示，保留全文、引用修复和用量 Trace 断言 |
| `ai-service/tests/test_visual_channel.py` | 修改 | 适配无压缩模型的 `ContextBuilder` 构造方式 |
| `ai-service/tests/test_verifier.py` | 删除 | 通用验证器及其空规则框架已移除 |

## 文档

| 文件 | 状态 | 作用与原因 |
|---|---|---|
| `CLAUDE.md` | 修改 | 补充 Harness 依赖边界、开发规范入口和简化实施状态，保持导航与代码一致 |
| `docs/ai-refactor/AI_MILESTONES.md` | 修改 | 记录 D1–D8 实现、基线、最终测试、真实栈结果和真实模型未验证边界 |
| `docs/ai-refactor/AI_REFACTOR_PLAN.md` | 修改 | 更新版本 5 契约、单一收束、9 个挂载点、历史限额和当前目录职责 |
| `docs/ai-refactor/KNOWLEDGE_AGENT_V3_PLAN.md` | 修改 | 标明 §4.4–§4.7 已被本简化方案取代，保留历史分析 |
| `docs/ai-refactor/KNOWLEDGE_RETRIEVAL_PLAN.md` | 修改 | 更新引用编号、无参数未找到、空证据正文和版本 5 终态契约 |
| `docs/ai-refactor/README.md` | 修改 | 更新简化方案与开发规范的实施状态及验收入口 |
| `docs/ai-refactor/harness-dev-guide/HARNESS_DEV_GUIDE.md` | 修改 | 标记结构门禁已接入默认 pytest，并明确唯一收束与生命周期出口 |
| `docs/ai-refactor/harness-simplification/HARNESS_SIMPLIFICATION_PLAN.md` | 修改 | 更新为已实施状态并链接实际里程碑记录 |
| `docs/ai-refactor/fix/AGENT_REVIEW_OPEN_ISSUES.md` | 新增 | 将 R01、R03、R04、R08 记录为随词表和改写路径删除而关闭，保留其他遗留项 |
| `docs/changelist/2026-12-27-harness-simplification.md` | 新增 | 按实际 Git 结果记录逐文件改动、验证证据与提交边界 |

## 审计要点

1. **收束与终态唯一性**：`wrap_up_reason` 是唯一最后一轮决定点，`RunLifecycle` 保证每次运行只发一次完成事件；重点检查取消、空回复和预算原因是否保持既有类别。
2. **上下文正确性**：历史限额、消息末尾退回顺序、工具调用配对及 JSON 二次收缩共同决定模型实际看到的材料，不能用简化逻辑换取非法 JSON 或超窗口请求。
3. **回答原文与引用**：生产只判断编号、证据和工具调用事实；空证据正文保留但记 `NOT_FOUND + UNSOURCED`，显式 `report_not_found` 才使用既有固定文案。
4. **真实栈辅助恢复**：脚本标记必须从最近带标记用户消息读取，空快照恢复必须清除旧 provider/model，避免测试通过但留下配置污染。
5. **提交边界**：`run_agent_eval.py` 与 `test_evals_agent_runner.py` 只提交本方案所需 hunk；R02 修复、旧 R02 清单及其他未跟踪目录不混入本批。
6. **验证边界**：离线、结构门禁、OpenAPI 和脚本化真实栈均已执行；真实供应商基线与真实模型验收未执行，OCR 的 8 项本机既有失败单独保留记录。
