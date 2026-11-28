# 知识工具第 1 轮验证问题修复清单

## 概览

本批按[第 1 轮验证报告](../report/fix-kb-read/verify-1.md)修复剩余 #3、新增 #7 与 #8：正文列表尾部回退不再丢失省略计数，工具预算回收后为完整消息信封留出空间，避免扩容后的上下文被既有预算门禁拒绝。

开工基线为验证报告 `verified` 字段记录的 Git tree `a05152ffcffff41f26c21f974ef321a4046eca5d`；本清单只统计该基线之后的本轮增量，前批改动的逐文件说明仍见[上一轮修复清单](./2026-11-28-kb-tool-content-inline-review-fixes.md)。

共 **5 个文件：新增 1、修改 4、删除 0**；**新增 163 行、删除 16 行**（含本清单）。目录分布：`ai-service` 实现与测试 4 个文件，`docs/changelist` 1 个文件。不涉及 Java、前端、OpenAPI、SQL、Nacos 或用户可见提示文案，也没有生成物。

### 验证结果

以下 `PY` 均指宿主机 `ai-service\.venv\Scripts\python.exe`（Python 3.12.14），pytest 工作目录为 `ai-service`；未使用 Docker 挂载运行单元测试。

| 命令 / 操作 | 实际结果 |
|---|---|
| #7 新增单列表复现，修复前 | **1 failed**：最后一条骨架回退时抛 `KeyError: 'results'` |
| #8 新增默认窗口 Harness 复现，修复前 | **1 failed**：运行以 `BUDGET_CONTEXT_TOKENS` 失败，模型只调用 9 次而非预期 11 次 |
| `PY -m pytest tests/test_action_preview.py -q`，#7 修复后 | 文件内测试全部通过 |
| `PY -m pytest tests/test_harness_knowledge_agent.py::test_harness_long_reads_fit_default_budget_with_message_envelopes -q`，#8 修复后 | **1 passed** |
| 修复方案原有的 7 个定向测试文件 | **147 passed in 11.72s** |
| 第一次 `PY -m pytest --disable-warnings` | **1 failed、579 passed、21 skipped**；失败为未修改的 `test_models.py` TOTAL 5ms 计时用例，实际得到 `STREAM_IDLE` |
| 上述 TOTAL 用例单独重跑 | **1 passed in 0.20s**；未修改该无关模块 |
| 第二次 `PY -m pytest --disable-warnings` | **580 passed、21 skipped、1 warning in 22.21s** |
| `git diff --check` | 通过；仅前批 `test_config.py` 与 `test_context.py` 的 CRLF 转换提示 |
| 真实模型重放、真实 Docker 栈 e2e | **未执行**；本次执行的是脚本化模型与真实 Harness 循环，不冒充真实模型或真实栈验收 |

## Python Harness

| 文件 | 状态 | 作用与原因 |
|---|---|---|
| `ai-service/harness/action/preview.py` | 修改 | 正文列表尾部骨架回退时按缺省零值恢复省略计数，避免零计数键刚被清理就触发 `KeyError` 并中断运行 |
| `ai-service/harness/context/builder.py` | 修改 | 统一核算完整消息、工具定义与视觉文本的 token，并在预算回收导致总窗口超限时收缩重选或回退到可通过门禁的初始交换，防止消息信封成为漏算开销 |

## Python 测试

| 文件 | 状态 | 作用与原因 |
|---|---|---|
| `ai-service/tests/test_action_preview.py` | 修改 | 增加单列表且既往无 `omitted` 的尾部骨架回退用例，覆盖零计数键被删除后的省略数恢复 |
| `ai-service/tests/test_harness_knowledge_agent.py` | 修改 | 允许测试按场景注入 token 计数器，并以默认 24000 窗口、生产 `TiktokenCounter` 和十次长读取验证完整 Harness 不再被消息信封撑爆预算 |

## 文档

| 文件 | 状态 | 作用与原因 |
|---|---|---|
| `docs/changelist/2026-11-28-kb-tool-content-inline-verify-1-fixes.md` | 新增 | 按验证报告开工树记录本轮逐文件增量、修复前失败证据与宿主机测试结果，便于第 2 轮复核定位 |

## 审计要点

1. **尾部回退状态**：`_drop_empty_omitted` 会清理零计数键，回滚最后一条骨架时必须允许该键已不存在，且最终 `omitted` 与 `omittedHint` 要同时恢复。
2. **扩容不能制造新失败**：只在初始交换本可通过完整门禁时修正回收后的交换；若中间候选无法适配或保留量不优于初始结果，则回退初始交换，原本就超限的饱和场景仍由既有门禁处理。
3. **最终表示一致**：重选后 `messages`、Manifest 和 `token_count` 必须来自同一份交换；视觉文本与工具定义仍计入完整用量，图像字节不重复序列化计数。
4. **测试口径**：新增 #8 用例使用生产计数器并经过真实 `BudgetMiddleware`，但模型与知识客户端均为测试替身；真实模型和 Docker e2e 不在本次已验证范围内。
