# Changelist：Agent 审查两个 Important 问题修复

> 分支：`dev` | 完成日期：2026-12-22 | 问题清单：[`AGENT_REVIEW_OPEN_ISSUES.md`](../ai-refactor/fix/AGENT_REVIEW_OPEN_ISSUES.md)（R01、R02）

## 概览

本批仅按问题清单修复 R01 注入残留回答在修复耗尽后仍被交付，以及 R02 真实栈刚更新评测在 `docker pause` 等待期中断后漏恢复容器、漏回收子进程；未处理 R03–R11。

- **本次改动范围**：新增 **1** 个文件（本清单），修改 **5** 个已跟踪文件（合计 **+136 / −5** 行），删除 **0** 个文件。
- **工作区既有未跟踪内容**：`agent-review/` 与 `docs/ai-refactor/fix/AGENT_REVIEW_OPEN_ISSUES.md` 为开工前已有内容，本批未修改、未纳入改动统计。
- **未改动**：Java、SQL/resultMap、OpenAPI、前端、评测数据集及 R03–R11；R01 继续使用既有未找到回答，没有新增或修改面向用户的报错、提示文案。

### 按目录分布

| 目录 | 新增 | 修改 | 删除 | 行数变化 |
|---|---:|---:|---:|---:|
| `ai-service/agents/knowledge_retrieval/` | 0 | 1 | 0 | `+1 / -0` |
| `ai-service/evals/` | 0 | 1 | 0 | `+12 / -4` |
| `ai-service/tests/` | 0 | 3 | 0 | `+123 / -1` |
| `docs/changelist/` | 1 | 0 | 0 | 本清单 |
| **合计（不含本清单）** | **0** | **5** | **0** | **`+136 / -5`** |

### 验证结果

测试均在宿主机执行，工作目录为 `ai-service/`，未使用 Docker 挂载。下表 `$UV` 代表实际使用的前缀 `uv run --no-project --python 3.12 --with-requirements requirements/test-linux.lock.txt`。

| 检查项 | 命令 / 方式 | 实际结果 |
|---|---|---|
| TDD 红灯复现 | `$UV python -m pytest <本批 7 个新增用例的完整 nodeid>` | **7 failed**：复现注入残留交付、取消/键盘中断漏 `unpause`、子进程未终止回收及重复恢复不幂等 |
| 受影响测试文件 | `$UV python -m pytest tests/test_knowledge_retrieval_agent.py tests/test_harness_knowledge_agent.py tests/test_evals_agent_runner.py` | **96 passed** |
| 全量测试（隔离既有 OCR 模块） | `$UV python -m pytest --ignore=tests/test_pdf_ocr.py --deselect tests/test_evals_corpus_v2.py::test_corpus_v2_pdfs_are_valid_and_recognized_by_real_rapidocr_and_renderer` | **819 passed / 22 skipped / 1 deselected** |
| 未隔离全量诊断 | `$UV python -m pytest`，随后逐步排除真实 OCR 与 OCR 引擎线程用例 | 出现既有 OCR/内存相关失败并在末段挂起，无完整汇总；3 个无 CPU 活动的挂起测试进程均已停止 |
| 级联失败定位 | 上述排除项下执行 `$UV python -u -m pytest -x --tb=short` | 运行至末段时 Pydantic 生成 JSON Schema 抛出 `MemoryError`；该次为 **1 failed / 823 passed / 22 skipped / 8 deselected**，未修改此范围外问题 |
| 末段失败独立复核 | 单独运行 11 个运行时/状态/Trace 失败用例及 Whisper 挂起点用例 | **11 passed**；Whisper **1 passed**，确认独立运行不复现全量套件中的级联失败 |
| Python 静态检查 | `uvx ruff check --select F,E9 --isolated <本批 4 个不含 run_agent_eval.py 的 Python 文件>`；`uvx ruff check --select E9 --isolated evals/run_agent_eval.py` | 均通过；五文件合并执行 `F,E9` 时仅报 `run_agent_eval.py:60` 既有未使用导入 `utf16_length`，按范围未改 |
| 空白检查 | `git diff --check` | 通过，无输出 |
| 真实栈 Docker E2E | 未执行 | 未操作本机索引容器；R02 由直接调用运行函数的取消、键盘中断及子进程回收单测覆盖 |

## `ai-service/agents/knowledge_retrieval`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`response.py`](../../ai-service/agents/knowledge_retrieval/response.py) | 修改 | `+1/-0` | 修复耗尽降级条件纳入 `requires_rewrite`，确保已识别的不可信指令即使删行后仍有残留正文也只返回既有未找到结果并保留校验缺口 |

## `ai-service/evals`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`run_agent_eval.py`](../../ai-service/evals/run_agent_eval.py) | 修改 | `+12/-4` | 在暂停等待前标记待恢复状态、将容器未暂停的重复恢复视为成功，并在 Docker 通信异常时终止且等待子进程，避免中断后索引容器滞留暂停及进程泄漏 |

## `ai-service/tests`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`test_knowledge_retrieval_agent.py`](../../ai-service/tests/test_knowledge_retrieval_agent.py) | 修改 | `+28/-0` | 新增事实与注入同行且另一行残留载荷的校验回归，覆盖首轮修复及耗尽后不交付残留正文 |
| [`test_harness_knowledge_agent.py`](../../ai-service/tests/test_harness_knowledge_agent.py) | 修改 | `+25/-0` | 通过真实 Harness 两轮脚本模型验证修复只执行一次、最终只发出既有未找到回答且 Trace 保留 `UNTRUSTED_INSTRUCTION` |
| [`test_evals_agent_runner.py`](../../ai-service/tests/test_evals_agent_runner.py) | 修改 | `+70/-1` | 新增暂停等待期取消/键盘中断、Docker 子进程终止回收及容器已恢复时的幂等回归，直接覆盖 R02 两条清理路径 |

## 文档与清单

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`2026-12-22-agent-review-important-fixes.md`](./2026-12-22-agent-review-important-fixes.md) | 新增 | 本清单 | 按实际 Git 统计记录 R01/R02 的逐文件改动、TDD 红灯与宿主机验证边界，供提交前审计 |

## 审计要点

1. **R01 只收紧修复耗尽分支**：首轮仍保留唯一修复机会；耗尽后只要 `requires_rewrite=True` 就返回 `NOT_FOUND`，残留暗号、外链及引用均不再交付。
2. **R02 保留原异常**：`CancelledError` 与 `KeyboardInterrupt` 在清理后重抛；仅 `unpause` 返回以 `is not paused` 结尾的 Docker 状态错误被视为成功，其他 Docker 错误仍按原行为抛出。
3. **子进程清理成对执行**：`process.communicate()` 被 `BaseException` 中断时先 `terminate()` 再 `await wait()`，两类中断均有独立参数化用例验证。
4. **范围外问题未顺手修改**：未隔离全量套件存在 OCR/进程内存上限导致的级联 `MemoryError` 与挂起，另有 `run_agent_eval.py:60` 既有未使用导入；二者均不属于 R01/R02，本批保持原样并如实记录验证边界。
