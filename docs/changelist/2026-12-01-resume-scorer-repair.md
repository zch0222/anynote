# Changelist：续读评分器范围校验与推进判定修复

> 分支：`dev` | 完成日期：2026-12-01 | 方案：[`RESUME_SCORER_REPAIR_PLAN.md`](../ai-refactor/resume-scorer-repair/RESUME_SCORER_REPAIR_PLAN.md) | 里程碑：[`AI_MILESTONES.md` 续读评分器修复记录](../ai-refactor/AI_MILESTONES.md#续读评分器范围校验与推进判定修复记录2026-12-01)

## 概览

本批修复离线续读评分器忽略显式期望行号、标题转行号零推进误判、跨章越界、非法参数与失败调用混入等漏洞；保留既有合法标题续读、标题转行号和首次行号续读模式。按用户确认，既有未跟踪 `agent-review/` 保持不动且不纳入提交。

- **本次改动范围**：新增 **1** 个文件（本清单，64 行），修改 **5** 个已跟踪文件，删除 **0** 个文件；不含本清单合计 **+837 / −53** 行。
- **生产代码规模**：`scorer.py` **+264 / −43**；测试新增 **531** 行。
- **范围外验证边界**：受影响评测模块未排除语料真实 OCR 用例时为 **114 passed / 1 failed**；唯一失败为既有 OCR 环境路径，未修改该测试或 OCR 实现。
- **未改动**：Java、SQL/resultMap、OpenAPI、Agent 运行时/提示词、工具契约、评测数据集、线上配置与用户报错/提示文案。

### 按目录分布（不含本清单）

| 目录 | 新增 | 修改 | 删除 | 行数变化 |
|---|---:|---:|---:|---:|
| `ai-service/` | 0 | 2 | 0 | `+795 / -43` |
| `docs/ai-refactor/` | 0 | 2 | 0 | `+41 / -9` |
| `CLAUDE.md` | 0 | 1 | 0 | `+1 / -1` |
| **合计** | **0** | **5** | **0** | **`+837 / -53`** |

### 验证结果

单元测试均在宿主机运行；下表 `PY` = `/tmp/anynote-indexer-stateless-venv/bin/python`（Python 3.12.14），`RUFF` = `/home/yxlm/.cache/uv/archive-v0/0oi7m_AuAkSJrMF6/bin/ruff`，未使用 Docker 挂载。

| 检查项 | 命令 / 方式 | 实际结果 |
|---|---|---|
| TDD 首批红灯 | 旧实现运行新增续读回归 | **17 failed / 13 passed**，复现期望行号忽略、零推进、错偏移、跨章越界、非法参数与失败调用混入 |
| 独立复核补测红灯 | 旧实现运行首次非法行号范围回归 | **6 failed**；修复后全部通过 |
| 评分器单测 | `$PY -m pytest tests/test_evals_scorer.py -o addopts='' -q -p no:cacheprovider --tb=short` | **77 passed** |
| 受影响评测模块（排除 OCR） | `OPENBLAS_NUM_THREADS=1 $PY -m pytest tests/test_evals_scorer.py tests/test_evals_agent_runner.py tests/test_evals_corpus_v2.py tests/test_evals_scripted_provider.py --deselect tests/test_evals_corpus_v2.py::test_corpus_v2_pdfs_are_valid_and_recognized_by_real_rapidocr_and_renderer -o addopts='' -q -p no:cacheprovider --tb=short` | **114 passed / 1 deselected** |
| 同一组测试（未排除 OCR） | 同上，去掉 `--deselect` | **114 passed / 1 failed**；唯一失败为 `test_corpus_v2_pdfs_are_valid_and_recognized_by_real_rapidocr_and_renderer`，使用默认 `max_memory_mb=512`，出现 `OcrEngineError`，不导入或调用评分器 |
| 静态检查 | `$RUFF check --select F,E9 --isolated evals/scorer.py tests/test_evals_scorer.py`；`git diff --check` | 全部通过 |
| 独立只读复核 | 方案 18 行矩阵、首次非法行号、链式累计与合法范围路径 | **27/27** 通过实际函数复跑，未发现其它明确不变式遗漏 |

## `ai-service`：评分器实现

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`scorer.py`](../../ai-service/evals/scorer.py) | 修改 | `+264/-43` | 新增目录跨度、行号范围与推进校验，严格隔离可见正文和失败调用，修复期望行号被忽略及无进展/越界续读误判 |

## `ai-service/tests`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`test_evals_scorer.py`](../../ai-service/tests/test_evals_scorer.py) | 修改 | `+531/-0` | 新增评分器辅助函数与续读回归测试，覆盖显式行号、双轨推进、目录跨度、链式行数、非法首次行号、失败调用及可见正文隔离 |

## 文档与导航

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`RESUME_SCORER_REPAIR_PLAN.md`](../ai-refactor/resume-scorer-repair/RESUME_SCORER_REPAIR_PLAN.md) | 修改 | `+19/-9` | 更新实施状态、首次非法行号守卫与真实验收结果，保留未通过的 OCR 门禁说明 |
| [`AI_MILESTONES.md`](../ai-refactor/AI_MILESTONES.md) | 修改 | `+22/-0` | 记录修复范围、实现要点、TDD 红灯、宿主机测试结果与未重跑项 |
| [`CLAUDE.md`](../../CLAUDE.md) | 修改 | `+1/-1` | 在 AI 重构导航登记续读评分器方案与已实施状态，避免导航缺失 |
| [`2026-12-01-resume-scorer-repair.md`](./2026-12-01-resume-scorer-repair.md) | 新增 | `64` | 按实际 Git 统计和真实命令输出记录逐文件审计清单，并在任何提交前完成复核 |

## 审计要点

1. **期望行号不可豁免**：`ignored_expected` 只可能包含 `heading`，且必须满足标题归属与合法行号等价读取；`start_line`/`end_line` 始终参与严格比对。
2. **推进判定双轨化**：标题转行号要么越过标题起点并覆盖未读行，要么使用同起点切片并精确匹配期望偏移；`kb_outline` 跨度与可见正文行数共同约束范围。
3. **首次行号调用同样受契约约束**：携带行号字段时要求 `heading` 为空、起点为正整数且结束行不早于起点，非法首次范围不能靠后续同范围偏移递增绕过。
4. **裁剪口径与调用状态隔离**：展示裁剪只统计 `visible_payload["content"]`，源裁剪才回退原始正文；失败调用不进入截断读取集合，无进展行号调用不劫持后续合法续读。
5. **验证与范围边界**：评分器 77 条与受影响模块排除 OCR 后 114 条全绿；全量模块唯一失败是未修改的真实 OCR 环境路径，未写成全量全绿，也未顺手修复范围外问题。
