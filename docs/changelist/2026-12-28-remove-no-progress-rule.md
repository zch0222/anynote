# Changelist：删除 Agent「连续 3 轮无新证据」规则

> 分支：`dev` | 完成日期：2026-12-28 | 前一批：[`2026-12-27-remove-turn-and-call-limits.md`](./2026-12-27-remove-turn-and-call-limits.md)

## 概览

原来连续 3 轮没有新证据就收走业务工具，模型参数写错三次，就会把笔记里有的内容答成「未找到」。本批删除这条规则和配套提示，收束只看 90 秒时长，上下文总上限不变；同时把误带 `subtype` 的报错写清楚。对外接口、数据库、Agent 指令和时长到线的用户文案都没有改。

- **改动范围**：修改 **20** 个文件，没有新增或删除，合计 **+252 / −201** 行，不含本清单。以提交前的 `git diff --numstat` 为准。

### 按模块分布

| 模块 | 新增 | 修改 | 删除 | 行数变化 |
|---|---:|---:|---:|---:|
| Harness 与知识工具 | 0 | 4 | 0 | `+41 / -36` |
| 评测 | 0 | 2 | 0 | `+0 / -10` |
| Python 单测 | 0 | 6 | 0 | `+130 / -121` |
| Java AI 服务与单测 | 0 | 2 | 0 | `+0 / -2` |
| 文档 | 0 | 6 | 0 | `+81 / -32` |

### 验证结果

| 检查项 | 方式 | 实际结果 |
|---|---|---|
| 新用例先失败 | 新用例在旧代码上运行 | **12 failed**；报错改为指向字段时，先改断言再改代码，**9 failed** |
| Python 单测 | 宿主机，每个测试文件一个 `pytest` 进程，共 50 个文件 | **896 passed / 22 skipped / 0 failed**；跳过的都是需要连接 ES 的索引集成用例 |
| Java 单测 | 宿主机 `mvn -o test -pl ai -am` | **254 passed**，其中 `ai` 模块 150 条 |
| 代码检查 | `ruff check` 改动的 Python 文件 | 17 条提示，与改动前一致 |
| 工具参数定义 | 对比改动前后导出的 JSON Schema | 一致 |
| 真实栈 E2E | 用最终代码重建 Harness 容器后，`python -m evals.run_realstack_e2e` | `process` **2 passed**；`retrieval` **20 passed / 14 skipped**；`content-inline` **6 passed** |
| 真实模型：46 道非语义题各 2 次 | `stepfun` / `step-5`，与前一天的记录对比 | 结果类型正确 **89/92**（改动前 88/92），泄漏 **0** |
| 真实模型：5 道无答案题各 10 次 | 同上 | **48/50** 正确，平均 6.3 秒，最长 **12.2 秒**；没过的 2 次是第 1 轮直接拒绝，与本批无关 |
| 真实模型：长文检索 | 同上 | **20/20**；最终代码再跑 **20/20**，其中 1 次因反复填错参数用了 **49.9 秒** |
| 真实模型：两道扫描件题各 10 次 | 同上，本机索引未开 OCR | **3/20** 答对（改动前 0/4），都是模型自己改用页面图像 |
| 清理 | 接口删除、按 ID 删除与数据库核对 | 评测账号、知识库、笔记和补种行已清除，模型绑定已恢复；对象存储里的评测文件没有清理 |

上表的真实模型运行，除「最终代码再跑」外，用的都是报错指向整组参数的第一版；最终版只改变误带 `subtype` 时的报错内容，166 次里有 6 次涉及。各项对比见[里程碑记录](../ai-refactor/AI_MILESTONES.md#连续-3-轮无新证据规则删除实施记录2026-12-28)。

## Harness 与知识工具

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/harness/stopping.py` | 修改 | +6 / -27 | 收束判断只剩时长一个条件，删除停滞统计和「请更换方法或参数」提示，参数写错后模型可以继续改正 |
| `ai-service/harness/loop.py` | 修改 | +2 / -3 | 不再统计停滞轮数，逐轮提示只看是否收束 |
| `ai-service/harness/models.py` | 修改 | +0 / -2 | 删除只供停滞判断使用的 `evidence_seen`、`stalled_rounds` |
| `ai-service/tools/knowledge/args.py` | 修改 | +33 / -4 | 给非视频条目传 `subtype` 时直接说明应去掉该参数，并指向出错字段；原来的报错会引导模型改填另一个错误取值 |

## 评测

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/evals/scorer.py` | 修改 | +0 / -9 | 删除 `no_progress`、`noProgressCount`、`noProgressRate`，该类别不再产生，统计恒为 0 |
| `ai-service/evals/run_agent_eval.py` | 修改 | +0 / -1 | 按题汇总里同步删除 `noProgress` |

## Python 单测

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/tests/test_harness_loop.py` | 修改 | +47 / -70 | 新增连续 5 轮无证据、连续 3 轮参数错误后仍能找到并作答的用例，替换 3 条停滞收束用例；最后一轮改由时长触发 |
| `ai-service/tests/test_stopping.py` | 修改 | +8 / -41 | 只验证时长收束、轮次和次数不收束、只有最后一轮带收束提示 |
| `ai-service/tests/test_knowledge_tools.py` | 修改 | +68 / -0 | 验证三个工具误带 `subtype` 时的报错文案和指向字段，以及合法用法和其他参数错误不受影响 |
| `ai-service/tests/test_evals_agent_runner.py` | 修改 | +4 / -6 | 非基础设施失败不复跑的用例改用仍会产生的时长类别 |
| `ai-service/tests/test_evals_scorer.py` | 修改 | +0 / -3 | 去掉已删除统计项的断言 |
| `ai-service/tests/test_evals_scripted_provider.py` | 修改 | +3 / -1 | 消息末尾提示的样例改用仍存在的收束提示 |

## Java AI 服务与单测

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `services/ai/src/main/java/com/anynote/ai/service/impl/AgentRunServiceImpl.java` | 修改 | +0 / -1 | 删除 `NO_PROGRESS` 的文案分支，Harness 不再产生该类别 |
| `services/ai/src/test/java/com/anynote/ai/service/impl/AgentRunServiceImplTest.java` | 修改 | +0 / -1 | 删除对应的测试数据 |

## 文档

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `docs/ai-refactor/AI_MILESTONES.md` | 修改 | +52 / -0 | 记录拍板结论、复测数据、报错指向字段的对照实验和两个遗留问题 |
| `docs/ai-refactor/harness-dev-guide/HARNESS_DEV_GUIDE.md` | 修改 | +13 / -14 | 规则登记表删除第 2 条并前移编号，共 8 条；控制走向的状态变量降为 1 个 |
| `docs/ai-refactor/harness-simplification/HARNESS_SIMPLIFICATION_PLAN.md` | 修改 | +9 / -10 | 流程图、收束条件和验收场景标注本次调整，避免与代码不一致 |
| `docs/ai-refactor/AI_REFACTOR_PLAN.md` | 修改 | +5 / -5 | 收束说明改为只按时长判断，注明不再做无进展检测 |
| `docs/ai-refactor/KNOWLEDGE_AGENT_V3_PLAN.md` | 修改 | +1 / -2 | 文案表删除不再产生的 `NO_PROGRESS` |
| `CLAUDE.md` | 修改 | +1 / -1 | 文档导航同步收束条件 |

## 审计要点

1. **循环现在只有时长一道硬限制**：模型一直找不到或一直填错参数时，要到 90 秒才收束。`wall-clock-s` 不能单独调大，否则会先被 Java 的 120 秒总超时断开。
2. **模型仍可能反复填错 `subtype`**：最终代码 20 次里有 1 次，用了 49.9 秒才答对。以前会在第 3 轮截断并答「未找到」。
3. **`"None"` 仍然被拒绝**：`args.py` 只改报错内容，没有把占位值当成没填，视频条目的取值校验也没有变化。
4. **升级顺序**：先升级 Java、后升级 Harness 时，旧 Harness 触发的 `NO_PROGRESS` 会显示「服务暂时不可用，请稍后重试」。两个服务一起升级即可避免。
5. **耗时对比不是同一时段**：无答案题这次更快，原因没有查明，不能当作改进结论。
