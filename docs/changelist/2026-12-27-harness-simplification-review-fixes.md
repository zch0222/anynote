# Changelist：Harness 简化评审问题修复

> 分支：`dev` | 完成日期：2026-12-27 | 问题清单：[`agent-review/harness-simplification/report.md`](../../agent-review/harness-simplification/report.md)（13 个 CONFIRMED 问题）

## 概览

本批只修复报告中的 13 个 CONFIRMED 问题，覆盖上下文死循环与收缩、最后一轮终态工具、历史截断、回答核对、指令及离线评测；3 个 Nit、Pre-existing 问题和 Java 提问长度上限均未纳入。

- **本次改动范围**：新增 **1** 个文件（本清单），修改 **18** 个已跟踪文件（当前 `git diff` 合计 **+667 / −90** 行），删除 **0** 个文件。
- **开工前已有改动**：`run_agent_eval.py` 与 `test_evals_agent_runner.py` 同时包含 R02 修复，本批予以保留并在其上追加任务状态与测试改动；上述 Git 行数以当前工作区实际差异为准。
- **未纳入统计的原有内容**：`agent-review/`、`generated-images/`、`docs/changelist/2026-12-22-agent-review-important-fixes.md` 均为开工前已有未跟踪内容，本批未修改。
- **未改动**：Java、前端、OpenAPI、SQL/resultMap、OCR 实现及 Nacos；用户可见文案仅恢复并测试已确认的“未找到相关内容。已查询范围：{实际已查询范围}”。

### 按目录分布

| 目录 | 新增 | 修改 | 删除 | 行数变化 |
|---|---:|---:|---:|---:|
| `ai-service/harness/` | 0 | 3 | 0 | `+71 / -24` |
| `ai-service/agents/knowledge_retrieval/` | 0 | 3 | 0 | `+8 / -8` |
| `ai-service/evals/` | 0 | 3 | 0 | `+42 / -16` |
| `ai-service/tests/` | 0 | 6 | 0 | `+504 / -17` |
| `docs/ai-refactor/` | 0 | 3 | 0 | `+42 / -25` |
| `docs/changelist/` | 1 | 0 | 0 | 本清单 |
| **合计（不含本清单）** | **0** | **18** | **0** | **`+667 / -90`** |

### 验证结果

宿主机单测工作目录为 `ai-service/`，下表 `$PY` 代表 `venv/bin/python`；E2E 使用本机 Docker 栈和脚本化供应商，未调用真实模型或真实供应商。

| 检查项 | 命令 / 方式 | 实际结果 |
|---|---|---|
| TDD 红灯复现 | `$PY -m pytest tests/test_context_tool_exchange.py tests/test_harness_loop.py tests/test_knowledge_retrieval_agent.py tests/test_harness_knowledge_agent.py tests/test_evals_agent_runner.py tests/test_evals_scorer.py -q` | **20 个预期失败**：最小死循环输入由计数上限安全中断，其余覆盖工具保留率、保留串、历史截断、事件循环、终态工具、回答核对、任务评测与拒答评分 |
| 受影响测试文件 | 修复后复跑上述六个测试文件 | **通过** |
| 宿主机全量非 OCR 单测 | `OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 $PY -m pytest tests --ignore=tests/test_pdf_ocr.py --ignore=tests/test_evals_corpus_v2.py -q` | **通过**；仅 Starlette 一条既有弃用警告 |
| 结构门禁及相邻测试 | `$PY -m pytest tests/test_harness_rules.py tests/test_context.py tests/test_runtime.py tests/test_evals_scripted_provider.py -q` | **通过**，复杂度例外清单未增加 |
| 上下文随机验证 | 固定随机种子构建 1000 组历史、工具交换与窗口组合，单组最多 2000 次计数 | **1000 组均返回且未超窗口** |
| 语料非真实 OCR | `$PY -m pytest tests/test_evals_corpus_v2.py -k 'not real_rapidocr' -q` | **10 passed** |
| PDF 非真实 OCR | `$PY -m pytest tests/test_pdf_ocr.py -k 'not real_rapidocr' -q` | **23 passed** |
| 真实 RapidOCR 空格恢复 | `$PY -m pytest tests/test_pdf_ocr.py::test_real_rapidocr_restores_missing_latin_word_spaces -q` | **5 passed** |
| 真实 RapidOCR 单篇读取 | `$PY -m pytest tests/test_pdf_ocr.py::test_real_rapidocr_reads_image_only_pdf_offline -q` | **失败**：子进程无法分配 9.16MiB 数组并最终超时，本次未改 OCR 代码 |
| 语料真实 OCR | `$PY -m pytest tests/test_evals_corpus_v2.py -k real_rapidocr -q` | **失败**：`OcrEngineError: Fail`，本次未改 OCR 代码 |
| Python Ruff | `$PY -m ruff check <本批 12 个 Python 文件> --statistics` | **19 个既有问题**，含导入排序、旧评分器写法和日志写法；本批新增的 `PIE810` 已修复，其余未顺手修改 |
| Harness Docker 构建与 E2E | Compose 重建 `anynote-ai-harness` 后执行 `python -m evals.run_realstack_e2e --groups process,retrieval,content-inline --base-url http://localhost:3000` | **通过**：`process` 2/2、`retrieval` 20 passed/14 skipped、`content-inline` 6/6；模型绑定、临时供应商、临时超管和脚本化容器均恢复清理 |
| 请求体兼容 | `OpenAICompatibleAdapter + MockTransport`，供应商对缺少 `tools` 的请求返回 400 | **通过**：最后一轮请求体只有 `report_not_found`，交付固定文案与默认查询范围 |
| 空白检查 | `git diff --check` | **通过**，无输出 |

`retrieval` 组自身在账号切换后删除 4 项测试数据时返回 `A0311`，Playwright 仍以退出码 0 完成；本批未修改这项既有测试清理行为，编排创建的供应商、容器和临时超管均已成功清理。

## `ai-service/harness`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`context/builder.py`](../../ai-service/harness/context/builder.py) | 修改 | `+61/-19` | 上下文只减不增地按溢出量收缩、批量回收最早历史并将同步计数移入工作线程，同时允许分词器保留串及截断超长最近历史，消除死循环、重复全量计数和历史全丢问题 |
| [`loop.py`](../../ai-service/harness/loop.py) | 修改 | `+9/-4` | 最后一轮只保留 Agent 的终态工具，确保知识检索请求继续携带 `report_not_found`，避免供应商拒绝缺少 `tools` 的请求并恢复规定未找到终态 |
| [`stopping.py`](../../ai-service/harness/stopping.py) | 修改 | `+1/-1` | 收束提示明确无直接证据时调用 `report_not_found`，使模型行为与最后一轮工具列表和固定交付文案一致 |

## `ai-service/agents/knowledge_retrieval`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`response.py`](../../ai-service/agents/knowledge_retrieval/response.py) | 修改 | `+5/-5` | 无证据正文含编造编号时补标 `CITATIONS_REMOVED`，退回说明只列引用编号，避免无效编号展示及笔记标题注入模型指令 |
| [`instructions.md`](../../ai-service/agents/knowledge_retrieval/instructions.md) | 修改 | `+2/-2` | 清理不存在的 `NOT_FOUND` 终态写法，并允许用户明确询问自己资料时原样引用注入原文且保留外链、图片和暗号禁令 |
| [`agent.yaml`](../../ai-service/agents/knowledge_retrieval/agent.yaml) | 修改 | `+1/-1` | 契约版本升至 6，匹配本次指令变化及开发规范的版本管理要求 |

## `ai-service/evals`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`run_agent_eval.py`](../../ai-service/evals/run_agent_eval.py) | 修改 | `+28/-7` | 离线 `MY_TASKS` 使用 Java 的 0–3 状态值、区分所有者无需提交并支持 `submissionStatus` 过滤，同时保留开工前已有的 R02 中断清理修复 |
| [`datasets/agent_v1.jsonl`](../../ai-service/evals/datasets/agent_v1.jsonl) | 修改 | `+1/-1` | `agent-no-pending-tasks` 移除所有者合法证据的禁用项并兼容带过滤与不带过滤的如实回答，使两种标准答案均可通过评分 |
| [`scorer.py`](../../ai-service/evals/scorer.py) | 修改 | `+13/-8` | 拒答与误拒统一按整条正文判定，夹带事实陈述的文本不再被误判为正确拒答或漏计为误拒 |

## `ai-service/tests`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`test_context_tool_exchange.py`](../../ai-service/tests/test_context_tool_exchange.py) | 修改 | `+186/-0` | 新增有界死循环复现、批量历史回收、工具保留率、四类保留串、最近历史截断及事件循环心跳回归，覆盖上下文修复的关键分支 |
| [`test_harness_loop.py`](../../ai-service/tests/test_harness_loop.py) | 修改 | `+78/-10` | 收束断言改为终态工具集合，并以真实 OpenAI 适配器请求体验证连续无证据后的唯一终态工具、固定文案与查询范围 |
| [`test_knowledge_retrieval_agent.py`](../../ai-service/tests/test_knowledge_retrieval_agent.py) | 修改 | `+36/-4` | 覆盖契约版本、指令残留、注入原文引用、无证据编造编号标注及退回标题隔离，防止回答核对安全回归 |
| [`test_harness_knowledge_agent.py`](../../ai-service/tests/test_harness_knowledge_agent.py) | 修改 | `+3/-1` | 更新十条证据退回说明断言，确保只列编号且不重新引入来源类型和标题 |
| [`test_evals_agent_runner.py`](../../ai-service/tests/test_evals_agent_runner.py) | 修改 | `+158/-1` | 覆盖 alice、bob、charlie 的任务状态与过滤、所有者两种标准答案及 bob 原题回归，同时保留开工前已有的 R02 用例 |
| [`test_evals_scorer.py`](../../ai-service/tests/test_evals_scorer.py) | 修改 | `+43/-1` | 新增夹带事实陈述的拒答反例和应答题文本误拒用例，统一两个评分入口的语义 |

## 文档与清单

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`harness-simplification/HARNESS_SIMPLIFICATION_PLAN.md`](../ai-refactor/harness-simplification/HARNESS_SIMPLIFICATION_PLAN.md) | 修改 | `+15/-15` | 同步 D1、D5、最后一轮流程、指令版本 6、验收条款与供应商风险，使方案描述和修复后行为一致 |
| [`AI_REFACTOR_PLAN.md`](../ai-refactor/AI_REFACTOR_PLAN.md) | 修改 | `+9/-7` | 更新 Agent 契约版本、终态工具、历史截断及工作线程计数设计，消除总体方案与实现的偏差 |
| [`AI_MILESTONES.md`](../ai-refactor/AI_MILESTONES.md) | 修改 | `+18/-3` | 更新既有实现说明并追加 2026-12-27 评审修复和真实验证边界，保留 OCR 环境失败的准确记录 |
| [`2026-12-27-harness-simplification-review-fixes.md`](./2026-12-27-harness-simplification-review-fixes.md) | 新增 | 本清单 | 按 Git 实际差异记录 13 项修复的逐文件原因、验证结果和审计重点，供提交前复核 |

## 审计要点

1. **上下文收缩必须单调且有界**：重点核对 `_fit_envelope` 不再换回较大的 `initial`，先缩到初始份额、再批量回收历史、最后继续收缩工具结果，以及计数移入工作线程后事件循环仍可响应。
2. **最后一轮以请求体为准**：`loop.py` 只负责保留终态工具，测试必须穿过 `OpenAICompatibleAdapter` 验证实际 JSON 请求体，而不是只看循环内局部变量。
3. **不可信标题不能进入退回指令**：`response.py` 只向模型提供 `[n]` 编号；无证据且存在编造编号时，前端依赖的 `CITATIONS_REMOVED` 必须与 `UNSOURCED` 同时出现。
4. **历史截断保持消息与 Manifest 一致**：最近一条历史超预算时保留截断标记和 `TRUNCATED`，其他历史仍整条选取；四类上下文位置中的 `<|endoftext|>` 都按普通文本计数。
5. **离线评测对齐 Java 与拒答口径**：所有者状态为 2、未提交为 0、已提交为 1，过滤只保留目标状态；拒答和误拒共用整条正文判断，不能只放宽其中一个方向。
6. **验证边界如实保留**：真实模型与真实供应商未调用；两项真实 OCR 环境失败和 19 个既有 Ruff 问题未在本批顺手修复，`retrieval` 的 4 项既有测试数据清理失败也已单独记录。
