# Changelist：Harness 简化第二轮评审修复

> 分支：`dev` | 完成日期：2026-12-27 | 问题清单：[`agent-review/harness-simplification/report.md`](../../agent-review/harness-simplification/report.md)（3 个 CONFIRMED 问题及交接单指定回归用例）

## 概览

本批修复工具结果超窗时整轮丢失、历史截断丢失引用说明及拒答评分双向误判，并加强交接单指定的两条旧代码回归用例；外链禁令、Java 提问长度上限和其余 Nit 不在本批范围内。

- **本次改动范围**：新增 **1** 个文件（本清单），修改 **5** 个已跟踪文件，删除 **0** 个文件；不含本清单合计 **+256 / −41** 行。
- **统计口径**：以开工前工作区快照为基线，使用 `git diff --no-index --stat/--numstat` 对比本轮前后文件；开工前已有的 18 个已跟踪修改和未跟踪内容不计入本批。
- **既有改动保留**：上一轮 `2026-12-27-harness-simplification-review-fixes.md`、R02 修复、指令版本 6 和其余工作区内容均未由本批改写。
- **未改动**：Java、前端、OpenAPI、SQL/resultMap、OCR、Nacos 和用户可见文案；历史引用说明沿用既有原文，只改变截断时的保留位置。

### 按目录分布

| 目录 | 新增 | 修改 | 删除 | 行数变化 |
|---|---:|---:|---:|---:|
| `ai-service/harness/context/` | 0 | 1 | 0 | `+68 / -19` |
| `ai-service/evals/` | 0 | 1 | 0 | `+31 / -11` |
| `ai-service/tests/` | 0 | 3 | 0 | `+157 / -11` |
| `docs/changelist/` | 1 | 0 | 0 | 本清单 |
| **合计（不含本清单）** | **0** | **5** | **0** | **`+256 / -41`** |

### 验证结果

宿主机单测工作目录为 `ai-service/`，使用 `venv/bin/python`；E2E 使用本机 Docker 栈与脚本化供应商，未调用真实模型或真实供应商。

| 检查项 | 命令 / 方式 | 实际结果 |
|---|---|---|
| 既有基线 | `venv/bin/python -m pytest tests/test_context_tool_exchange.py tests/test_evals_scorer.py tests/test_evals_agent_runner.py tests/test_harness_rules.py -q` | **190 条通过** |
| TDD 红灯复现 | `venv/bin/python -m pytest tests/test_context_tool_exchange.py tests/test_evals_scorer.py -q` | **13 个预期失败**：两种并行读取、token 截断、历史引用说明及 9 条拒答样例 |
| 旧代码对照 | 只读 `git archive e5619d33 ai-service` 到仓库外，运行加强后的两条上下文用例 | **2 个预期失败**：真实分词器 2 万换行和 40 条密集历史均触发计数上限 |
| 极小 JSON 红灯 | `venv/bin/python -m pytest tests/test_context_tool_exchange.py::test_fit_tool_result_never_expands_a_tiny_json_document` | **1 个预期失败**：骨架大于原文，随后加入实际成本守卫 |
| 受影响测试与结构门禁 | `venv/bin/python -m pytest tests/test_context_tool_exchange.py tests/test_context.py tests/test_runtime.py tests/test_evals_scorer.py tests/test_evals_agent_runner.py tests/test_evals_scripted_provider.py tests/test_harness_loop.py tests/test_harness_knowledge_agent.py tests/test_knowledge_retrieval_agent.py tests/test_harness_rules.py` | **298 passed**，复杂度例外清单未增加 |
| 宿主机全量非 OCR 单测 | `OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 venv/bin/python -m pytest tests --ignore=tests/test_pdf_ocr.py --ignore=tests/test_evals_corpus_v2.py` | **851 passed, 22 skipped**；仅 Starlette 一条既有弃用警告 |
| 语料非真实 OCR | `OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 venv/bin/python -m pytest tests/test_evals_corpus_v2.py -k 'not real_rapidocr'` | **10 passed, 1 deselected** |
| 上下文随机验证 | 固定种子 `20261227` 构建 1000 组历史、引用、合法 JSON、普通文本和工具交换组合 | **1000 组均返回、消息配对、JSON 合法且未超窗口** |
| 真实场景探针 | 默认窗口下 12 篇各 2000 字文档，分别按 6 篇两轮和 12 篇一轮构建；另构建 9 条引用的超长历史及 64KB 历史 | 两种形态均保留 **12 条合法 JSON**，正文分别为 **18904 / 18958 字符**；历史说明与 9 个标题完整；64KB 历史构建约 **7.5 秒** |
| Ruff 致命与语法检查 | `venv/bin/python -m ruff check --isolated --select F,E9 harness/context/builder.py evals/scorer.py tests/conftest.py tests/test_context_tool_exchange.py tests/test_evals_scorer.py` | **通过** |
| 完整 Ruff 检查 | `venv/bin/python -m ruff check harness/context/builder.py evals/scorer.py tests/conftest.py tests/test_context_tool_exchange.py tests/test_evals_scorer.py --output-format concise` | **8 个既有问题**，均位于 `scorer.py` 未改动区域；本批未顺手修复 |
| Harness Docker 构建 | `docker compose --env-file infra/.env.dev.local -f infra/docker-compose.yaml -f infra/docker-compose.dev.yaml up -d --build anynote-ai-harness` | **通过**，最终代码镜像构建并启动成功，健康检查 200 |
| 真实栈 E2E | `venv/bin/python -m evals.run_realstack_e2e --state /home/yxlm/code/anynote/apps/web/e2e/.auth/state.json --report /tmp/anynote-harness-round2-e2e.json --groups process,retrieval,content-inline --base-url http://localhost:3000` | `process` **2 passed**、`content-inline` **6 passed**；`retrieval` 首次为 **19 passed / 14 skipped / 1 failed**，失败是前端弹出页导航 15 秒等待超时，后端运行核对通过 |
| E2E 失败组复跑 | 同一编排命令改为 `--report /tmp/anynote-harness-round2-e2e-retry.json --groups retrieval` | **20 passed, 14 skipped**，导航超时未复现；绑定、供应商、临时容器和超管均恢复清理 |
| 空白检查 | `git diff --check` | **通过**，无输出 |

OCR 与真实模型未执行：本批不涉及 OCR 实现，报告已登记其既有环境失败；真实栈验证使用脚本化供应商。Java、前端单测与 Maven/pnpm 构建未执行，因为本批没有对应代码改动。

## `ai-service/harness/context`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`builder.py`](../../ai-service/harness/context/builder.py) | 修改 | `+68/-19` | 放不下的文档结果直接缩为保留引用、范围和续读位置的合法 JSON 骨架并校验成本不增，同时以 token 前缀截断历史正文且把截断标记和引用说明作为固定后缀计入预算，避免整轮工具丢失、来源说明丢失和重复二分计数 |

## `ai-service/evals`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`scorer.py`](../../ai-service/evals/scorer.py) | 修改 | `+31/-11` | 拒答判定先移除引用编号，再按标点、括号和转折分句，仅允许拒答、检索过程与客套说明且至少含一句拒答，使 `refusal_correct` 和 `false_refusal` 不再双向误判 |

## `ai-service/tests`

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`conftest.py`](../../ai-service/tests/conftest.py) | 修改 | `+4/-0` | 字符计数夹具实现与生产 token 计数器一致的直接前缀截断接口，支撑历史截断路径的真实单元测试 |
| [`test_context_tool_exchange.py`](../../ai-service/tests/test_context_tool_exchange.py) | 修改 | `+113/-11` | 新增两种并行读取、极小 JSON 单调收缩、真实 token 截断和引用后缀保留用例，并用 2 万换行与更严格计数上限加强两条旧代码可绕过的回归测试 |
| [`test_evals_scorer.py`](../../ai-service/tests/test_evals_scorer.py) | 修改 | `+40/-0` | 参数化覆盖报告 9 条误判与 5 条防退化样例，同时核对拒答正确率和误拒两个评分入口 |

## 文档与清单

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| [`2026-12-27-harness-simplification-review-round2-fixes.md`](./2026-12-27-harness-simplification-review-round2-fixes.md) | 新增 | 本清单 | 按本轮前后实际 Git 差异记录三项修复、指定回归用例、验证结果及 E2E 波动，供与上一轮改动分开审计 |

## 审计要点

1. **工具结果收缩必须只减不增**：重点核对 `_json_result_fallback` 保留 `evidenceId`、`ref`、`subtype`、`locator` 与 `contentNextOffset`，以及 `_fit_tool_result` 对骨架实际 token 成本的检查；极小 JSON 不得因骨架变大。
2. **历史后缀必须计入预算**：`_history_layer` 记录既有引用说明为固定后缀，`_truncate_history` 只截正文，并在 token 拼接边界导致超预算时继续缩减，确保消息与 Manifest 一致。
3. **拒答两个入口共用同一语义**：14 条参数化用例同时检查 `refusal_correct` 与 `false_refusal`，事实陈述、引用编号、检索过程和建议不得互相误判。
4. **回归测试必须能抓住旧实现**：2 万换行和 40 条密集历史用例已在 `e5619d33` 的仓库外导出副本上验证失败，结构门禁的例外清单没有增加。
5. **E2E 结果保留完整证据**：最终代码的 `retrieval` 首次出现一次导航等待超时，复跑 20/20 通过；既有 `A0311` 测试数据清理日志仍存在，本批未修改该行为，所有临时供应商与账号均已清理。
