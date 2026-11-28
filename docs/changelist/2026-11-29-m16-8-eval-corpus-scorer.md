# Changelist：M16.8 A 评测语料、完整数据集与通用评分器

> 分支：`dev` | 完成日期：2026-11-29 | 里程碑：[`AI_MILESTONES.md` M16.8 A](../ai-refactor/AI_MILESTONES.md#m168-评测压测与收尾) | 方案：[`KNOWLEDGE_RETRIEVAL_PLAN.md` §10](../ai-refactor/KNOWLEDGE_RETRIEVAL_PLAN.md#10-评测)

## 概览

本批改动完成 M16.8 A（评测语料、数据集与评分器），仅涉及 `ai-service/evals/`、`ai-service/tests/` 与 `docs/`，不修改生产业务接口、Java 代码、SQL、OpenAPI baseline 或展示给用户的提示文案；既有 `v1` 语料/数据集及 `metrics.py` 函数保持向后兼容。

- **本次改动范围**：新增 **10** 个文件（含本清单，业务与测试新增 9 个共 `+4,249/-0` 行），修改 **4** 个文件（`+589/-76` 行），删除 **0** 个文件。
- **工作区既有未跟踪文件（按要求未触碰）**：`docs/review/manage-m20/`（4 个文件）与仓库根目录 `nul` 均为开工前已有内容，未纳入本批改动。

### 按目录分布

| 目录 | 新增 | 修改 | 删除 | 行数变化（不含本清单） |
|---|---:|---:|---:|---|
| `ai-service/evals/` | 6 | 3 | 0 | `+3,882 / -73` |
| `ai-service/tests/` | 3 | 0 | 0 | `+952 / -0` |
| `docs/` | 1 | 1 | 0 | `+4 / -3` |

### 验证结果

所有命令均在宿主机（Windows）使用 `ai-service/.venv-test`（Python 3.12.14，含 `RapidOCR` / `pdfplumber` / `pypdfium2`）实际执行：

| 检查项 | 命令 | 实际结果 |
|---|---|---|
| evals 全部单测（既有 + 新增） | `cd ai-service && .\.venv-test\Scripts\python.exe -m pytest tests/test_evals_metrics.py tests/test_evals_indexing.py tests/test_evals_indexing_admin.py tests/test_evals_verify_indexing.py tests/test_evals_corpus_v2.py tests/test_evals_scorer.py tests/test_evals_agent_runner.py -v` | **45 passed in 26.26s**（含真实 `RapidOCR` 识别新建扫描/混合/图内注入 PDF，以及脚本化模型经真实 Harness 与 8 个工具端到端运行） |
| `ai-service` 全量单测 | `cd ai-service && .\.venv-test\Scripts\python.exe -m pytest --disable-warnings -q` | **592 passed, 21 skipped, 1 failed**；唯一失败为未修改的既有时间竞态用例 `tests/test_models.py::test_first_idle_and_total_timeouts[TOTAL]` |
| 既有超时用例单独复跑 | `cd ai-service && .\.venv-test\Scripts\python.exe -m pytest tests/test_models.py -k "test_first_idle_and_total_timeouts" -q` | **3 passed**（100%） |
| 格式空白检查 | `git diff --check` | 通过（退出码 0，无输出） |
| 真实 Docker 栈种数与真实模型重放 | — | **未执行**（按拍板留归 M16.8 B，本次仅验证离线语料环境与单测） |

---

## `ai-service/evals/`

扩展固定评测语料与跨平台 PDF 样本生成、补齐两套评测数据集、升级种子脚本与检索运行器，并实现双模式通用评分器与端到端运行器。

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/evals/pdf_fixtures.py` | 新增 | `+218/-0` | 用 Pillow 内置字体生成多页文本、扫描 OCR、图文混合卡片/柱状图与图内注入 PDF 及 PNG 占位图，避免 Linux 容器缺少中文字体导致 OCR 失败。 |
| `ai-service/evals/corpus_v2.json` | 新增 | `+419/-0` | 定义 3 角色（alice/bob/charlie）、2 知识库、19 篇笔记（含链接、代码公式、长文续读、超长 grep、对话 369 复现、定界符与外图注入、滞后更新）、5 份 PDF、1 门慕课（含字幕与总结）及 2 项任务与提交的完整固定语料。 |
| `ai-service/evals/seed.py` | 修改 | `+457/-39` | 扩展支持 v2 全实体创建（两阶段笔记链接/文件占位符渲染、PDF 上传、慕课与条目、任务提交）与可选 `--with-supplements` 内部补种，同时保持 v1 语料向后兼容。 |
| `ai-service/evals/metrics.py` | 修改 | `+8/-3` | 为 `CaseResult` 增加可选 `semantic_required` 标志并在 `summarize` 中输出 `semanticExcludedCases`，让非语义基线与延后的语义题明确隔离且兼容既有调用。 |
| `ai-service/evals/run_retrieval.py` | 修改 | `+120/-31` | 扩展 `resolve_case` 与 `returned_keys` 覆盖 `kb_grep`/`kb_outline`/`kb_related`/`kb_list`/`kb_read` 等工具引用与子类型映射，并支持 `--include-semantic` 开关。 |
| `ai-service/evals/datasets/retrieval_v2.jsonl` | 新增 | `+32/-0` | 新增 32 题单步检索层数据集，覆盖关键词、长 PDF 定位、OCR 检索、慕课与视频字幕、结构化清单计数、目录关系与三角色权限负例（同义改写标 `semanticRequired: true`）。 |
| `ai-service/evals/datasets/agent_v1.jsonl` | 新增 | `+37/-0` | 新增 37 题端到端 Agent 数据集，补齐知识检索方案 §10.2 原 11 类及 M16.8 A 全部 5 组新增场景（非知识库、代码公式外链澄清与历史 `[1]`、OCR/视觉/概括、长文续读与长 grep、对话 369 边界），每题具备完整 rubric 与结构化期望。 |
| `ai-service/evals/scorer.py` | 新增 | `+1081/-0` | 实现双模式通用评分器（确定性规则 + 可选 `LLMJudgeScorer`）与指标汇总，覆盖要点覆盖、引用准确、按 `answerNotices` 分组的无依据陈述率、拒答率、工具选择与 `NO_PROGRESS`、续读与范围保留、权限/Base64 零泄漏及 `trace.verify` 统计。 |
| `ai-service/evals/run_agent_eval.py` | 新增 | `+1510/-0` | 实现离线内存语料环境 `OfflineCorpusEnv`（还原三角色权限、滞后更新、UTF-16 分页与 PDF 渲染）、事件提取 `extract_run_record` 及离线/真实栈批量评测入口，供宿主机单测与 M16.8 B/C 复用。 |

---

## `ai-service/tests/`

补充覆盖语料约束、真实 RapidOCR、种子脚本、通用评分器、LLM Judge 与端到端 Harness 运行器的宿主机单元测试。

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/tests/test_evals_corpus_v2.py` | 新增 | `+336/-0` | 校验 `corpus_v2.json` 满足后端 DTO 长度限制、用真实 `RapidOCR` 与 `PDFium` 验证新建 PDF 样本、校验两套数据集键完整性与 16 类场景覆盖，并测试 `seed.py` 的默认与补种两条路径。 |
| `ai-service/tests/test_evals_scorer.py` | 新增 | `+355/-0` | 验证要点覆盖、引用有效与 `[E34]` 错格式检出、按 `answerNotices` 分组的无依据陈述率、续读与范围保留、权限泄漏防前缀误判、`trace.verify` 统计以及 `LLMJudgeScorer` 解析与容错。 |
| `ai-service/tests/test_evals_agent_runner.py` | 新增 | `+261/-0` | 验证 `OfflineCorpusEnv` 三角色权限和滞后更新，并通过脚本化模型驱动真实 Harness 与 8 个工具端到端跑通 11 类核心场景以及 `UNSOURCED`/定界符转义路径。 |

---

## `docs/`

同步里程碑状态与改动清单。

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `docs/ai-refactor/AI_MILESTONES.md` | 修改 | `+4/-3` | 勾选 M16.8 A 两项任务并记录交付文件、验证结果与未执行真实栈的边界说明。 |
| `docs/changelist/2026-11-29-m16-8-eval-corpus-scorer.md` | 新增 | — | 本批改动逐文件审计清单（生成后复核 `git` 输出一致）。 |

---

## 审计要点

1. **按 `answerNotices` 分组的无依据陈述率**（`ai-service/evals/scorer.py`）：`_notice_unsupported_breakdown` 同时输出 `NONE`、`UNSOURCED`、`NOT_FROM_KNOWLEDGE`、`CITATIONS_REMOVED` 四组标准统计与 `byCombination` 精确组合统计，并同时支持确定性规则与 LLM Judge 双口径；请核对句子切分过滤规则是否符合你对事实陈述句的口径预期。
2. **续读成功率与原范围保留**（`ai-service/evals/scorer.py`、`_evaluate_resume` 与 `run_agent_eval.py::extract_run_record`）：续读检测优先读取 `trace.context` 中经 `ContextBuilder` 预览后的 `contentTruncated`/`contentNextOffset`，再回退源读取 `truncated`/`nextOffset`，并校验后续 `kb_read` 严格保留 `ref`、`subtype` 及 `heading`/行/页/时间范围。
3. **非语义基线隔离**（`metrics.py`、`scorer.py`、`run_retrieval.py`、`run_agent_eval.py`）：`synonym` 题保留在数据集中并标记 `semantic_required: true` / `semanticRequired: true`，默认执行自动跳过且在报告中输出 `semanticChannelEvaluated: false`，避免在未接真实 Embedding 时误报语义通道已验收。
4. **权限零泄漏与前缀误判防护**（`scorer.py::_detect_leaks`）：跨回答、引用、工具结果、视觉派遣清单与思考/过程文本五层扫描泄漏，同时对工具结果中的引用采用边界正则匹配，避免 `note:1` 误报 `note:101`，并单独检测 `data:image/` 与 `/9j/4AAQ` Base64 泄漏。
5. **种子补种与向后兼容**（`seed.py`）：默认仅调公开网关 API 创建实体（对话 369 图片用兜底 ID，视频字幕/总结记入 `skippedSupplements`），传 `--with-supplements` 才经签名内部 API 与既有 `FixtureDatabase` 短事务补种；`corpus_v1.json` 与 `retrieval_v1.jsonl` 未改动，M16.5 既有单测全部保持绿灯。
