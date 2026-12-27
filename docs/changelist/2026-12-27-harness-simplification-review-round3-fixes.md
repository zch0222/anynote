# Changelist：Harness 简化第三轮评审修复

> 分支：`dev` | 完成日期：2026-12-27 | 问题清单：[`agent-review/harness-simplification/report.md`](../../agent-review/harness-simplification/report.md)（第 3 轮交接单的窗口分配与拒答评分重做）

## 概览

本批从最近一轮往回分配工具上下文，首个放不下的轮次同轮平摊收缩、更早整轮省略；拒答评分删除正文词表，改用运行结果、泄漏和模型评审结论。外链旧句、Java 提问长度上限、Nit 及既有前端、CLI、OCR、infra 失败不在本批范围内。

- **本次改动范围**：新增 **2** 个文件（随机不变式测试与本清单），修改 **10** 个已有文件，删除 **0** 个文件；不含本清单合计 **+619 / −453** 行。
- **统计口径**：以开工前工作区副本为基线，用 `git diff --no-index --numstat` 逐文件计算；开工前已有的 19 个已跟踪修改及未跟踪内容不计入本批。
- **行为变化**：放不下的旧轮次整轮省略且不留空骨架；同一轮多条结果平均收缩；换行密集的长历史截断保留，不再整条丢弃。
- **评测字段**：`refusalAccuracy.pendingReview` 列出 `caseId`、`iteration`、`answer`，有待复核时 `rate=null`；逐题聚合增加 `refusalPendingReview`。未新增用户可见报错或提示，固定省略说明使用交接单确认的原文。

### 按目录分布

| 目录 | 新增 | 修改 | 删除 | 行数变化 |
|---|---:|---:|---:|---:|
| `ai-service/harness/context/` | 0 | 1 | 0 | `+212 / -255` |
| `ai-service/evals/` | 0 | 3 | 0 | `+62 / -55` |
| `ai-service/tests/` | 1 | 3 | 0 | `+324 / -132` |
| `docs/ai-refactor/` | 0 | 3 | 0 | `+21 / -11` |
| `docs/changelist/` | 1 | 0 | 0 | 本清单 |
| **合计（不含本清单）** | **1** | **10** | **0** | **`+619 / -453`** |

### 验证结果

宿主机单测工作目录为 `ai-service/`，使用 `venv/bin/python`；E2E 使用最终 Docker 镜像和脚本化供应商，未调用真实模型或真实供应商。

| 检查项 | 命令 / 方式 | 实际结果 |
|---|---|---|
| 受影响测试基线 | `venv/bin/python -m pytest tests/test_context_tool_exchange.py tests/test_evals_scorer.py tests/test_evals_agent_runner.py tests/test_harness_rules.py -q` | **exit 0** |
| TDD 红灯 | `venv/bin/python -m pytest tests/test_context_invariants.py tests/test_context_tool_exchange.py tests/test_evals_scorer.py tests/test_harness_rules.py -o addopts='' -q`（仅套用测试，实现仍为开工副本） | **19 failed, 149 passed**：8 组随机流程、7 条上下文回归、3 条拒答口径及复杂度例外门禁均按预期失败 |
| 同组修复后复跑 | 同上 | **168 passed** |
| 受影响测试与结构门禁 | `venv/bin/python -m pytest tests/test_context_invariants.py tests/test_context_tool_exchange.py tests/test_context.py tests/test_runtime.py tests/test_evals_scorer.py tests/test_evals_agent_runner.py tests/test_evals_scripted_provider.py tests/test_harness_loop.py tests/test_harness_knowledge_agent.py tests/test_knowledge_retrieval_agent.py tests/test_harness_rules.py -o addopts='' -q` | **293 passed** |
| 宿主机全量非 OCR | `OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 venv/bin/python -m pytest tests --ignore=tests/test_pdf_ocr.py --ignore=tests/test_evals_corpus_v2.py -o addopts='' -q` | **846 passed, 22 skipped**；仅 Starlette 一条既有弃用警告 |
| 语料非真实 OCR | `venv/bin/python -m pytest tests/test_evals_corpus_v2.py -k 'not real_rapidocr' -o addopts='' -q` | **10 passed, 1 deselected** |
| PDF 非真实 OCR | `venv/bin/python -m pytest tests/test_pdf_ocr.py -k 'not real_rapidocr' -o addopts='' -q` | **23 passed, 6 deselected** |
| 真实 RapidOCR 空格恢复 | `venv/bin/python -m pytest tests/test_pdf_ocr.py::test_real_rapidocr_restores_missing_latin_word_spaces -o addopts='' -q` | **5 passed** |
| 真实 RapidOCR 单篇读取 | `venv/bin/python -m pytest tests/test_pdf_ocr.py::test_real_rapidocr_reads_image_only_pdf_offline -o addopts='' -q` | **1 failed（既有环境失败）**：无法分配 9.16 MiB，随后超时；未改 OCR |
| 随机流程 | 固定种子 `0..10599`，字符计数、历史、JSON、并行结果与长思考组合；pytest 覆盖前 400 条，脚本续跑其余 10200 条 | **10600 条通过**，总量、配对、JSON、较新结果、剩余空间、历史保护和单次计数上限均满足 |
| Ruff 致命与语法检查 | `venv/bin/python -m ruff check --isolated --no-cache --select F,E9 harness/context/builder.py evals/scorer.py tests/test_context_invariants.py tests/test_context_tool_exchange.py tests/test_evals_scorer.py tests/test_harness_rules.py` | **通过** |
| 完整 Ruff 检查 | 对上述文件及 `evals/run_agent_eval.py` 执行 `ruff check --no-cache ... --output-format concise` | **10 个既有问题**：`run_agent_eval.py` 的 F401、SIM102 与 `scorer.py` 未改动区域 8 项；开工副本同样存在，未顺手修复 |
| Harness Docker 构建 | `docker compose --env-file infra/.env.dev.local -f infra/docker-compose.yaml -f infra/docker-compose.dev.yaml up -d --build anynote-ai-harness` | **通过**，最终代码镜像重建并启动，`/healthz` 返回 **200** |
| 真实栈 E2E | `venv/bin/python -m evals.run_realstack_e2e --state /home/yxlm/code/anynote/apps/web/e2e/.auth/state.json --report /tmp/anynote-round3-baseline.KAxpcU/e2e-report.json --groups process,retrieval,content-inline --base-url http://localhost:3000` | **总体验证通过**：`process` **2 passed**、`retrieval` **20 passed / 14 skipped**、`content-inline` **6 passed**；后端运行核对和思考回传检查均通过 |
| E2E 恢复与补清理 | 同一模块 `--command cleanup`，并只读取报告中的恢复布尔值 | `agentMainRestored=true`、`providerDeleted=true`、`containerRemoved=true`、临时超管释放成功 |
| 空白检查 | `git diff --check` | **通过**，无输出 |

`retrieval` 仍有既有移动端测试数据清理 `A0311` 日志，但 Playwright 与后端核对均通过；本批未修改该行为。语料真实 OCR 用例未执行，真实模型与真实供应商未调用；Java、前端、OpenAPI、SQL 和 infra 未改动，也未运行其构建或测试。

## `ai-service/harness/context`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`builder.py`](../../ai-service/harness/context/builder.py) | 修改 | `+212/-255` | 以实际序列化消息统一计量调用、思考、历史、工具结果和转义，从最近一轮往回装并对首个溢出轮次公平收缩，避免旧结果挤空新结果、并行检索整轮消失及长思考耗尽正文空间 |

## `ai-service/evals`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`datasets/agent_v1.jsonl`](../../ai-service/evals/datasets/agent_v1.jsonl) | 修改 | `+5/-5` | 五道拒答题的 rubric 同时接受 `NOT_FOUND` 和无猜测的正文拒答，避免模型评审把正确正文拒答判错 |
| [`run_agent_eval.py`](../../ai-service/evals/run_agent_eval.py) | 修改 | `+21/-3` | 逐题聚合按最终拒答结论统计正确数并增加待复核计数，使运行器报告与评分器的新口径一致 |
| [`scorer.py`](../../ai-service/evals/scorer.py) | 修改 | `+36/-47` | 删除拒答词表和正文理解规则，按 outcome 与泄漏直接定论、用 `rubricPassed` 处理正文拒答，并在有待复核时输出明细且令正确率为空 |

## `ai-service/tests`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`test_context_invariants.py`](../../ai-service/tests/test_context_invariants.py) | 新增 | `+195/-0` | 以固定种子的随机检索、阅读、历史和长思考流程检查总量、配对、JSON、新旧结果、剩余空间、历史保护及 400 次计数上限 |
| [`test_context_tool_exchange.py`](../../ai-service/tests/test_context_tool_exchange.py) | 修改 | `+68/-47` | 覆盖真实发送成本、固定省略说明、同轮预算平摊、旧轮次省略及六万换行历史截断保留，并适配新的结果收缩接口 |
| [`test_evals_scorer.py`](../../ai-service/tests/test_evals_scorer.py) | 修改 | `+61/-84` | 删除 17 条词表用例，改测 outcome、泄漏、评审通过/失败/缺失/出错、待复核字段、正确率为空及误拒只看 `NOT_FOUND` |
| [`test_harness_rules.py`](../../ai-service/tests/test_harness_rules.py) | 修改 | `+0/-1` | 删除已移除 `_compile_exchange_selection` 的复杂度例外，保持门禁例外只减不增 |

## 方案文档与清单

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`AI_REFACTOR_PLAN.md`](../ai-refactor/AI_REFACTOR_PLAN.md) | 修改 | `+6/-4` | 将旧“历史与工具双向回收”改写为历史保护、最近轮次优先、同轮平摊和真实序列化计量规则 |
| [`HARNESS_SIMPLIFICATION_PLAN.md`](../ai-refactor/harness-simplification/HARNESS_SIMPLIFICATION_PLAN.md) | 修改 | `+4/-5` | 同步 D4、阶段 2.3、消息分配、拒答验收线和结构门禁例外，移除把词表搬入评分器的旧方案 |
| [`AI_MILESTONES.md`](../ai-refactor/AI_MILESTONES.md) | 修改 | `+11/-2` | 更新现行拒答口径并追加第三轮行为变化、测试、随机验证和 Docker E2E 记录 |
| [`2026-12-27-harness-simplification-review-round3-fixes.md`](./2026-12-27-harness-simplification-review-round3-fixes.md) | 新增 | 本清单 | 按开工副本与真实前后差异记录两处重做、验证证据和既有失败，供独立审计本轮改动 |

## 审计要点

1. **轮次顺序与公平性**：重点核对 `_exchange_messages` 在首个降级轮次后停止装入更早轮次，以及 `_fair_shares` 对短结果按实用量、长结果平分余量的分配；旧轮次不得留下空调用骨架。
2. **真实成本与历史保护**：`_cost`、`_envelope` 和 `_latest_reserve` 必须覆盖调用参数、思考、消息角色与转义；历史选择须同时受窗口四分之一、可用空间一半和最近一轮预留约束，单次构建计数不超过 400。
3. **缩不动时不能原样返回**：`_shrink_result` 对 JSON 继续使用 `structured_preview`，其他文本截前缀，最终兜底只能是固定 `omittedHint`；说明也放不下时省略整轮，合法 JSON 不得变成非法文本。
4. **拒答三态必须完整**：`refusal_verdict` 对正文作答只在有效 `rubricPassed` 下给出布尔值，评审缺失、无结论或出错都进入 `pendingReview`；只要有待复核，`refusalAccuracy.rate` 必须为 `null`，泄漏始终优先判错。
5. **回归证据与范围**：新增测试已在开工实现上取得 19 条预期失败，修复后同组 168 条通过；本轮未恢复外链旧句、未加 Java 长度上限，也未处理 Nit 或无关旧失败。
