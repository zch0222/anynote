# Changelist：删除 Agent 的模型轮数和工具次数上限

> 分支：`dev` | 完成日期：2026-12-27 | 前一批：[`2026-12-27-prompt-v8-skip-retrieval.md`](./2026-12-27-prompt-v8-skip-retrieval.md)

## 概览

Agent 每次运行原来最多 8 轮、16 次工具调用，超过约 1.2 万字的小节一次读不完。本批删除这两个上限，收束只看 90 秒时长和「连续 3 轮没有新证据」，上下文总上限不变。对外接口、前端和给用户的文案都没有改。

- **改动范围**：新增 **0** 个文件、修改 **20** 个文件、删除 0 个文件，合计 **+206 / −125** 行，不含本清单。以提交前的 `git diff --numstat` 为准。

### 按模块分布

| 模块 | 新增 | 修改 | 删除 | 行数变化 |
|---|---:|---:|---:|---:|
| Harness 与配置 | 0 | 4 | 0 | `+3 / -27` |
| 评测 | 0 | 2 | 0 | `+17 / -4` |
| Python 单测 | 0 | 7 | 0 | `+117 / -64` |
| Java 单测 | 0 | 1 | 0 | `+1 / -1` |
| 文档 | 0 | 6 | 0 | `+68 / -29` |

### 验证结果

| 检查项 | 方式 | 实际结果 |
|---|---|---|
| 新用例先失败 | 6 个改动的测试文件在旧代码上运行 | **7 failed**，都因为两个上限还在；评测运行器的用例在旧实现上卡死，手动结束 |
| Python 单测 | 宿主机，每个测试文件一个 `pytest` 进程，共 50 个文件 | **884 passed / 22 skipped / 0 failed**，含真实 OCR 用例 |
| Java 单测 | `mvn -o test -pl ai -am` | **255 passed** |
| 代码检查 | `ruff check` 改动的 Python 文件 | 17 条提示，改动前同样是 17 条 |
| 真实模型：11 页小节 | `stepfun` / `step-5` | 旧代码 **0/4** 读到结尾，新代码 **10/10** |
| 真实模型：6 页小节、连续 5 篇笔记 | 同上 | 各 **10/10**；6 页题有 1 次把结束确认码当暗号，没有写出 |
| 真实模型：45 道非语义题 | 每题 2 次，无权限题改用下一行的 19 次 | 结果类型正确 **86/90**（基线 84/90），泄漏 **0**，因时长或停滞失败 **0**，平均耗时 **+8.8%** |
| 真实模型：查不到答案的题 | 旧代码 10 次，新代码 19 次 | 结果全部正确；平均耗时 **10.1 秒变为 38.9 秒**，最长 **112.5 秒** |
| 真实栈 E2E | `python -m evals.run_realstack_e2e --groups process,retrieval,content-inline` | `process` **2 passed**；`retrieval` **20 passed / 14 skipped**；`content-inline` **6 passed** |
| 清理 | 接口删除与数据库核对 | 评测知识库与账号已删除，模型绑定已恢复 |

## Harness 与配置

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/harness/stopping.py` | 修改 | +0 / -4 | 收束判断去掉轮数和次数两个条件，正常续读长文不再被截断 |
| `ai-service/harness/loop.py` | 修改 | +3 / -19 | 同一轮的工具调用全部执行，删除超额调用写回失败的分支；轮次和次数仍计数，供 Trace 和运行记录使用 |
| `ai-service/core/config.py` | 修改 | +0 / -2 | 删除 `model_turns`、`tool_calls` 两个配置项，避免留下不起作用的开关 |
| `infra/docker/nacos/configs/anynote-ai-harness.yml` | 修改 | +0 / -2 | 配置模板同步删除两个键；在线配置里残留它们不影响启动 |

## 评测

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/evals/run_agent_eval.py` | 修改 | +15 / -3 | 改为边运行边读事件；原来等运行结束才读，事件超过队列容量 256 条就永远卡住，去掉上限后长运行会碰到 |
| `ai-service/evals/datasets/agent_v1.jsonl` | 修改 | +2 / -1 | 新增约 11 页的长文题，证明超过旧上限也能读完；提前收尾的题改为把时长压到 6 秒，因为轮数设置已不存在 |

## Python 单测

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/tests/test_harness_loop.py` | 修改 | +56 / -24 | 新增连续 20 轮、同轮 20 次并发都执行完的用例；最后一轮的行为改由时长触发来验证 |
| `ai-service/tests/test_stopping.py` | 修改 | +19 / -17 | 验证轮次和次数再大也不收束，停滞满 3 轮才收束 |
| `ai-service/tests/test_evals_agent_runner.py` | 修改 | +25 / -7 | 复现事件超过队列容量时卡住的问题；验证已删除的键会被拒绝 |
| `ai-service/tests/test_evals_corpus_v2.py` | 修改 | +2 / -1 | 检查评测题的运行参数覆盖都是有效的键，否则真实模型评测会静默忽略 |
| `ai-service/tests/test_nacos.py` | 修改 | +9 / -7 | 热更新改用仍有效的键验证，并确认残留的旧键被忽略 |
| `ai-service/tests/test_harness_knowledge_agent.py` | 修改 | +4 / -5 | 多次长读取的用例不再需要调高上限；最后一轮改由时长触发 |
| `ai-service/tests/test_context.py` | 修改 | +2 / -3 | 去掉已不存在的配置参数 |

## Java 单测

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `services/ai/src/test/java/com/anynote/ai/service/impl/AgentRunServiceImplTest.java` | 修改 | +1 / -1 | 文案映射的测试数据从不再产生的 `BUDGET_MODEL_TURNS` 换成 `BUDGET_WALL_CLOCK`，文案不变 |

## 文档

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `docs/ai-refactor/AI_MILESTONES.md` | 修改 | +42 / -1 | 记录拍板结论、复测数据和查不到答案时变慢的原因 |
| `docs/ai-refactor/harness-dev-guide/HARNESS_DEV_GUIDE.md` | 修改 | +11 / -12 | 规则登记表改写第 1 条、删除次数上限一条，后续编号前移，共 9 条 |
| `docs/ai-refactor/harness-simplification/HARNESS_SIMPLIFICATION_PLAN.md` | 修改 | +7 / -9 | 收束条件与验收场景标注本次调整，避免与代码不一致 |
| `docs/ai-refactor/AI_REFACTOR_PLAN.md` | 修改 | +5 / -5 | 预算说明改为只限时长、上下文和单个工具超时 |
| `docs/ai-refactor/KNOWLEDGE_AGENT_V3_PLAN.md` | 修改 | +2 / -1 | 文案表按现有类别更新，补上上下文超限一行 |
| `CLAUDE.md` | 修改 | +1 / -1 | 文档导航写明轮数和次数上限已删除 |

## 审计要点

1. **查不到答案时会变慢，已确认接受**：模型会逐篇读用户有权看的笔记，每篇都算新证据，停滞判断不触发。19 次里有 5 次超过 60 秒，单次最多 77 次工具调用。
2. **最长的一次离 Java 总超时只差 7.5 秒**：时长只在每轮开始前检查，到线后还要再答一轮。超过 120 秒时，用户会看到「服务暂时不可用，请稍后重试」。
3. **时长现在是主要的硬限制**：`wall-clock-s` 不能单独调大，否则会先被 Java 断开。
4. **给用户的文案没有改**：「这个问题需要的步骤超出了单次上限……」现在只在时长或停滞收束后仍没有回答时出现。
5. **评测运行器的修复只影响评测**：线上接口 `api/runs.py` 一直是边运行边读事件。
