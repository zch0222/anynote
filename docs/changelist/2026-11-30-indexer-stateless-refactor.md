# Changelist：知识索引器内存无状态重构

> 分支：`dev` | 完成日期：2026-11-30 | 方案：[`INDEXER_STATELESS_REFACTOR_PLAN.md`](../ai-refactor/indexer-stateless/INDEXER_STATELESS_REFACTOR_PLAN.md) | 里程碑：[`AI_MILESTONES.md` 索引器内存无状态重构记录](../ai-refactor/AI_MILESTONES.md#索引器内存无状态重构记录2026-11-30)

## 概览

本批删除进程内存失败镜像与 `kn_meta/cursor` 的 200 条失败窗口，统一为 ES 纯水位和 MySQL `n_doc.index_status` 双职责；增量逐页提交完整水位，对账不再读写游标，坏 PDF 在增量、对账和重建中均隔离并清理旧索引。按用户确认，`pipeline.watermark()` 内部保留 `pdf_extractor_version`，`/healthz` 严格只返回 8 个白名单字段；方案本体未修改。

- **本次改动范围**：新增 **1** 个文件（本清单），修改 **9** 个已跟踪文件，删除 **0** 个文件；不含本清单合计 **+602 / −823** 行。
- **生产代码规模**：`pipeline.py`、`es_store.py`、`worker.py` 合计 **+133 / −440，净删 307 行**。
- **既有未跟踪文件（未触碰）**：[`agent-review/`](../../agent-review/) 下 4 个审查 Markdown 文件，不纳入本批统计和提交。
- **范围外验证边界**：全量 Python 套件仍有 **8 条基线 OCR/OpenCV 失败**，与 `HEAD` 对照完全相同；本次未修改这些范围外测试，也不将全量结果写成全绿。

### 按目录分布（不含本清单）

| 目录 | 新增 | 修改 | 删除 | 行数变化 |
|---|---:|---:|---:|---:|
| `ai-service/indexing/` + `ai-service/worker.py` | 0 | 3 | 0 | `+133 / -440` |
| `ai-service/tests/` | 0 | 3 | 0 | `+442 / -378` |
| `docs/ai-refactor/` + `CLAUDE.md` | 0 | 3 | 0 | `+27 / -5` |
| **合计** | **0** | **9** | **0** | **`+602 / -823`** |

### 验证结果

单元测试均在宿主机使用独立 `/tmp` Python 3.12.14 锁定环境执行；真实 ES 使用本机 Docker `elasticsearch:8.7.0`，临时容器与 detached baseline worktree 均已清理。

| 检查项 | 命令 / 方式 | 实际结果 |
|---|---|---|
| 旧实现定向复现 | `PYTHONPATH=/tmp:. python -m pytest tests/test_indexing_pipeline.py tests/test_indexing_worker.py -p anynote_indexer_red_compat --tb=short` | 首轮 **15 条失败**；其中 1 条为测试替身初始化顺序问题并修正，其余 14 条覆盖 PDF 隔离、旧索引清理、对账并发、无状态实例、旧字段兼容及健康白名单 |
| 复核新增时序复现 | `python -m pytest tests/test_indexing_pipeline.py::test_incremental_watermark_failure_does_not_commit_current_page --tb=short` | 修复前 **1 failed**：页水位首次保存失败、错误报告成功后 `cursor=7 != 0`；调整提交顺序后通过 |
| 定向单测 | `python -m pytest tests/test_indexing_pipeline.py tests/test_indexing_worker.py tests/test_indexing_outline_pdf.py -p no:cacheprovider --tb=short` | **71 passed** |
| 当前全量单测 | `OPENBLAS_NUM_THREADS=1 python -m pytest --disable-warnings -p no:cacheprovider --tb=short --maxfail=16` | **711 passed / 22 skipped / 8 failed**；22 条跳过均为未配置 `INDEXING_ES_URL` 的真实 ES 用例，8 条均为未修改的真实 OCR/OpenCV 路径 |
| `HEAD` 基线对照 | 在 `/tmp/anynote-indexer-stateless-baseline/ai-service` 执行同一全量命令 | **710 passed / 21 skipped / 8 failed**；失败名称与当前代码完全相同，本批新增 1 条通过和 1 条 ES 集成用例，无新增失败 |
| 真实 ES 集成 | `INDEXING_ES_URL=http://127.0.0.1:9200 OPENBLAS_NUM_THREADS=1 python -m pytest tests/test_indexing_es_integration.py -p no:cacheprovider --tb=short` | **22 passed**，含旧 `failed_changes*` 覆盖、bulk/删除失败、重建回滚及真实 OCR，非跳过 |
| OCR 环境探针 | 同一既有样本，`OPENBLAS_NUM_THREADS=1`、`max_memory_mb=6144` 调用 `extract_pdf_sections_sync` | 成功解析 **2 个 sections**；原 512MB 默认限制在当前 Linux 宿主环境失败，作为基线失败的环境说明，不改本批范围外配置 |
| 静态检查 | `ruff check --select F,E9 --isolated indexing/pipeline.py indexing/es_store.py worker.py tests/test_indexing_pipeline.py tests/test_indexing_worker.py tests/test_indexing_es_integration.py`；`git diff --check` | 全部通过；集成测试文件内一个未使用变量按 ruff 建议改名，无行为变化 |
| 独立只读复核 | 复核当前 diff 与修复后提交边界 | 第二轮未发现阻断或重要问题；页保存时序与对账入口测试盲区均已修复 |

## `ai-service`：索引器实现

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`pipeline.py`](../../ai-service/indexing/pipeline.py) | 修改 | `+118/-332` | 删除跨轮失败集合与游标字段，统一 PDF 失败清理和资料状态回写，增量仅在页水位保存成功后提交局部游标，重建激活后发布状态，对账全程不读写游标 |
| [`es_store.py`](../../ai-service/indexing/es_store.py) | 修改 | `+5/-78` | 删除失败数组 mapping 与 `save_cursor()`，由 `save_watermark()` 整文档覆盖纯水位并清除旧字段，`get_cursor()` 复用 `get_watermark()` 避免双轨读写 |
| [`worker.py`](../../ai-service/worker.py) | 修改 | `+10/-30` | 健康响应移除失败数组切片和截断推导，只投影与 Java 快照一致的 8 个白名单字段，避免旧水位冗余信息外泄 |

## `ai-service/tests`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`test_indexing_pipeline.py`](../../ai-service/tests/test_indexing_pipeline.py) | 修改 | `+371/-329` | 将失败窗口状态机用例替换为无状态回归，覆盖逐页提交、保存失败不推进、取消恢复、坏 PDF 清旧索引、对账零读写、外部重建、实例状态及日志脱敏 |
| [`test_indexing_worker.py`](../../ai-service/tests/test_indexing_worker.py) | 修改 | `+11/-47` | 健康探针固定只返回 8 个白名单字段，验证旧失败字段、PDF 提取版本与异常正文均被过滤，并删除已废弃的 200 条切片用例 |
| [`test_indexing_es_integration.py`](../../ai-service/tests/test_indexing_es_integration.py) | 修改 | `+60/-2` | 真实 ES 改用统一水位写入并新增旧字段覆盖升级用例，同时按静态检查要求标记一个未使用局部变量 |

## 文档与导航

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`AI_MILESTONES.md`](../ai-refactor/AI_MILESTONES.md) | 修改 | `+24/-2` | 记录本次拍板范围、无状态实现、生产净删 307 行及真实验证结果，明确 8 条基线失败未形成全量全绿结论 |
| [`KNOWLEDGE_RETRIEVAL_PLAN.md`](../ai-refactor/KNOWLEDGE_RETRIEVAL_PLAN.md) | 修改 | `+2/-2` | 将旧失败窗口口径更新为 ES 纯水位与 MySQL 文档状态分责，补充逐页提交、对账解耦、旧字段升级和健康 8 字段契约 |
| [`CLAUDE.md`](../../CLAUDE.md) | 修改 | `+1/-1` | 在 AI 重构导航中登记无状态索引器方案路径与已实施状态，避免导航缺失 |
| [`2026-11-30-indexer-stateless-refactor.md`](./2026-11-30-indexer-stateless-refactor.md) | 新增 | — | 按实际 Git 统计和真实命令输出记录逐文件审计清单，并在任何提交前完成复核 |

## 审计要点

1. **逐页提交顺序**：`page.next_cursor` 先作为候选值写入完整水位，只有 `save_watermark()` 成功返回后才更新 `committed_cursor`、`processed` 与 `last_success_at`；首次保存失败时，异常报告只能保留上一页进度，新增回归已覆盖该时序。
2. **坏 PDF 的基础设施边界**：增量与对账先删 ES 旧条目和分块，再回写 MySQL `FAILED(2)`；删除或状态回写失败继续上抛。重建不提前发布资料状态，必须等待新索引核验、别名激活和水位提交完成。
3. **对账与增量隔离**：对账从方法入口即被测试 guard 拦截 `get_watermark()`、`get_cursor()`、`save_watermark()`，并模拟其他库并发增量推进游标，防止未来重新引入读写或旧快照覆盖。
4. **内外字段口径**：内部 `pipeline.watermark()` 保留含 `pdf_extractor_version` 的 9 个字段，`/healthz` 仅公开 8 个白名单字段；真实 ES 用例证明旧 `failed_changes*` 被整文档覆盖移除。
5. **验证边界**：定向 71 条与真实 ES 22 条全绿；全量 8 条失败已通过正确的 `HEAD` detached worktree 对照确认均为基线问题，不能据此宣称全量全绿，也未顺手修改范围外 OCR 测试。
6. **范围控制**：未修改 Java、OpenAPI、SQL/resultMap、Nacos、前端业务代码、方案本体或既有 `agent-review/`；无新增生成物、依赖文件或代码文件，提交仅包含本清单列出的 Python 实现、测试和文档。
