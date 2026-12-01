# Changelist：续读评分器首轮复核问题修复

> 分支：`dev` | 完成日期：2026-12-01 | 方案：[`RESUME_SCORER_REPAIR_PLAN.md`](../ai-refactor/resume-scorer-repair/RESUME_SCORER_REPAIR_PLAN.md#10-首轮复核修复记录2026-12-01) | 里程碑：[`AI_MILESTONES.md` 续读评分器首轮复核修复记录](../ai-refactor/AI_MILESTONES.md#续读评分器首轮复核修复记录2026-12-01)

## 概览

本批按独立复核结论修复续读评分器 4 项已确认问题（已读区间行号调用抢占后续有效续读、纯数字字符串参数归零、目录分页乱序与跳过前页导致同名标题错绑、放行缺失 `endLine` 的半开行号范围），并同步对齐离线评测客户端 `OfflineKnowledgeClient.content` 的闭区间行号契约。按用户确认，`[Pre-existing]` 的 `LLMJudgeScorer` 提示词注入项、`run_agent_eval.py:60` 既有未使用导入及未跟踪 `agent-review/` 保持原样且不纳入提交。

- **本次改动范围**：新增 **1** 个文件（本清单，62 行），修改 **6** 个已跟踪文件，删除 **0** 个文件；不含本清单合计 **+972 / −80** 行。
- **生产代码规模**：`scorer.py` **+305 / −58**、`run_agent_eval.py` **+26 / −7**；测试合计 **+604 / −13**。
- **未改动**：Java、SQL/resultMap、OpenAPI、Agent 运行时/提示词、工具契约（`KbReadArgs`）、评测数据集、`LLMJudgeScorer` 与面向用户的报错/提示文案。

### 按目录分布（不含本清单）

| 目录 | 新增 | 修改 | 删除 | 行数变化 |
|---|---:|---:|---:|---:|
| `ai-service/` | 0 | 4 | 0 | `+935 / -78` |
| `docs/ai-refactor/` | 0 | 2 | 0 | `+37 / -2` |
| **合计** | **0** | **6** | **0** | **`+972 / -80`** |

### 验证结果

单元测试均在宿主机运行；下表 `PY` = `/tmp/anynote-indexer-stateless-venv/bin/python`（Python 3.12.14），`RUFF` = `/home/yxlm/.cache/uv/archive-v0/0oi7m_AuAkSJrMF6/bin/ruff`，未使用 Docker 挂载。

| 检查项 | 命令 / 方式 | 实际结果 |
|---|---|---|
| TDD 红灯复现 | 旧实现运行新增及收紧的回归用例（`tests/test_evals_scorer.py tests/test_evals_agent_runner.py`） | **26 failed / 108 passed**，复现全部 4 项已确认问题与离线客户端缺端放行 |
| 评分器单测 | `$PY -m pytest tests/test_evals_scorer.py -o addopts='' -q -p no:cacheprovider --tb=short` | **119 passed** |
| 离线运行器单测 | `$PY -m pytest tests/test_evals_agent_runner.py -o addopts='' -q -p no:cacheprovider --tb=short` | **27 passed**（含真实 Harness 链路字符串偏移续读与缺 `endLine` 拒绝端到端用例） |
| 知识工具单测 | `$PY -m pytest tests/test_knowledge_tools.py -o addopts='' -q -p no:cacheprovider --tb=short` | **44 passed** |
| 受影响评测模块（排除 OCR） | `OPENBLAS_NUM_THREADS=1 $PY -m pytest tests/test_evals_scorer.py tests/test_evals_agent_runner.py tests/test_evals_corpus_v2.py tests/test_evals_scripted_provider.py --deselect tests/test_evals_corpus_v2.py::test_corpus_v2_pdfs_are_valid_and_recognized_by_real_rapidocr_and_renderer -o addopts='' -q -p no:cacheprovider --tb=short` | **166 passed / 1 deselected** |
| 静态检查 | `$RUFF check --select F,E9 --isolated evals/scorer.py tests/test_evals_scorer.py tests/test_evals_agent_runner.py`；`git diff --check` | 全部通过；对 `evals/run_agent_eval.py` 单独检查仅报第 60 行既有未动导入 `F401 utf16_length`（范围外未改） |

## `ai-service/evals`：评分器与离线评测客户端

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`scorer.py`](../../ai-service/evals/scorer.py) | 修改 | `+305/-58` | 改为二阶段续读候选筛选、支持非负/正整数字符串归一化与 `locator.offset` 回落、按连续首页前缀和最小起始行绑定同名标题跨度，并强制行号范围为闭区间 |
| [`run_agent_eval.py`](../../ai-service/evals/run_agent_eval.py) | 修改 | `+26/-7` | 收紧 `OfflineKnowledgeClient.content` 行号与标题互斥校验，缺少 `startLine`/`endLine`、非法类型、倒置或越界时与权威后端一致抛出 `A0160` |

## `ai-service/tests`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`test_evals_scorer.py`](../../ai-service/tests/test_evals_scorer.py) | 修改 | `+473/-13` | 新增防抢占、数字字符串参数、`locator.offset` 回落、目录分页前缀与缺失 `endLine` 回归用例，并为新增辅助函数补充独立单测 |
| [`test_evals_agent_runner.py`](../../ai-service/tests/test_evals_agent_runner.py) | 修改 | `+131/-0` | 新增离线客户端行号契约单测与真实 Harness 端到端用例，验证字符串偏移续读通过及缺 `endLine` 返回 `INVALID_ARGUMENTS` |

## 文档与清单

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`RESUME_SCORER_REPAIR_PLAN.md`](../ai-refactor/resume-scorer-repair/RESUME_SCORER_REPAIR_PLAN.md) | 修改 | `+15/-2` | 更新方案版本至 v1.2 并补充首轮复核 4 项修复要点与验证口径 |
| [`AI_MILESTONES.md`](../ai-refactor/AI_MILESTONES.md) | 修改 | `+22/-0` | 追加续读评分器首轮复核修复记录、TDD 红灯数据与宿主机测试结果 |
| [`2026-12-01-resume-scorer-review-fixes.md`](./2026-12-01-resume-scorer-review-fixes.md) | 新增 | `62` | 按实际 Git 统计与真实命令输出记录本批逐文件审计清单，并在提交前完成复核 |

## 审计要点

1. **防抢占与回落兼顾**：`_select_resume_followup` 先匹配同切片或合法推进/同起点覆盖未读行的标题转行号调用，仅在无有效候选时回落匹配丢弃范围的偏移调用，既消除已读区间带偏移调用或穿插跨章调用抢占，又保留 `dropped_range` 的 `attempted=True, preserved=False` 语义。
2. **数值参数归一化与类型边界**：`_parse_non_negative_int` 与 `_canonical_args` 仅放行整数与纯 ASCII 非负整数字符串，并在缺省偏移时回落读取成功调用的 `locator.offset`；布尔值、浮点数、负数、非纯数字字符串及非法参数仍被严格拒绝，不被 `locator` 覆盖。
3. **目录分页同名标题一致性**：`_outline_page_range` 与 `_extract_heading_spans` 只对从第 1 页起连续已观测下标前缀内的节点按最小 `start_line` 绑定跨度，确保与 `KnowledgeMarkdownUtil.headingSection` 的文档首个标题语义一致，跳页观测不再错绑。
4. **闭区间行号契约两端对齐**：`_extract_line_range` 与 `OfflineKnowledgeClient.content` 均不再放行缺失 `endLine` 的半开行号范围，避免离线评测返回跨章内容并绕过跨度与已读行数检查。
5. **范围控制与验证边界**：未修改 `[Pre-existing]` 的 `LLMJudgeScorer`、`run_agent_eval.py:60` 既有未使用导入及未跟踪 `agent-review/`；语料真实 OCR 用例、真实模型重放与真实栈 E2E 未重跑，已在验证表如实标注。
