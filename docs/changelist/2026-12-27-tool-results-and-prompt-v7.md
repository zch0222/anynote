# Changelist：工具返回补含义与标题，指令升到版本 7

> 分支：`dev` | 完成日期：2026-12-27 | 前一批：[`2026-12-27-eval-count-and-final-config.md`](./2026-12-27-eval-count-and-final-config.md)

## 概览

真实模型评测暴露的三个问题：模型给可选参数填占位值，通过通用指令纠正，不在工具里兼容；任务提交状态和提交的笔记标题由工具直接给出。

- **改动范围**：新增 **0** 个文件、修改 **9** 个文件、删除 0 个文件，合计 **+115 / −17** 行，不含本清单。以提交前的 `git diff HEAD --numstat` 为准。

### 按模块分布

| 模块 | 新增 | 修改 | 删除 | 行数变化 |
|---|---:|---:|---:|---:|
| Agent 指令 | 0 | 2 | 0 | `+2 / -2` |
| 知识工具 | 0 | 3 | 0 | `+33 / -10` |
| 测试 | 0 | 2 | 0 | `+61 / -3` |
| 文档 | 0 | 2 | 0 | `+19 / -2` |

### 验证结果

| 检查项 | 方式 | 实际结果 |
|---|---|---|
| 新用例先失败 | 工具与 Agent 两个测试文件 | 工具 **5 failed / 48 passed**，Agent **2 failed / 21 passed**；修改后全部通过 |
| Python 单测 | 每个测试文件一个 `pytest` 进程 | **873 passed / 22 skipped / 7 failed**；失败的 7 条真实 RapidOCR 用例与之前各批相同 |
| 真实模型评测 | `stepfun` / `step-5`，43 题各 2 次 | 参数错误由 **19/118** 降到 **3/195**；结果类型正确 **80/86**，未过的 6 次里 4 次依赖本机未开启的 OCR |
| 新旧指令对照 | 两道「不需要查知识库」的题，各 48 次 | 版本 7 失败 **13** 次，版本 6 失败 **16** 次，没有变差 |
| 真实栈 E2E | `python -m evals.run_realstack_e2e --groups process,retrieval,content-inline` | `process` **2 passed**；`retrieval` **20 passed / 14 skipped**；`content-inline` **6 passed** |
| 清理 | 接口删除与数据库核对 | 评测知识库与账号已删除，模型绑定已恢复 |

## Agent 指令

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/agents/knowledge_retrieval/instructions.md` | 修改 | +1 / -1 | 把只针对 `kb_grep` 的参数规则合并成所有工具通用的要求：省略用不到的可选参数，不写占位值，不填猜测的编号 |
| `ai-service/agents/knowledge_retrieval/agent.yaml` | 修改 | +1 / -1 | 契约版本 6 升到 7，Trace 可区分新旧指令 |

## 知识工具

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/tools/knowledge/common.py` | 修改 | +14 / -0 | 提交状态附文字含义，两个工具共用；原先只有数字，模型把「无需提交」读成「未提交」 |
| `ai-service/tools/knowledge/kb_query.py` | 修改 | +2 / -2 | 任务清单的提交状态带文字含义 |
| `ai-service/tools/knowledge/kb_related.py` | 修改 | +17 / -8 | 提交记录带笔记标题与状态含义；原先没有标题，模型用正文一级标题代替 |

## 测试

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/tests/test_knowledge_tools.py` | 修改 | +45 / -0 | 四种状态与未知状态、提交记录标题 |
| `ai-service/tests/test_knowledge_retrieval_agent.py` | 修改 | +16 / -3 | 版本号、通用参数要求，以及指令不出现具体模型名 |

## 文档

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `docs/ai-refactor/AI_MILESTONES.md` | 修改 | +17 / -1 | 记录拍板结论、版本 6 与 7 的对照和未改的原有问题 |
| `docs/ai-refactor/harness-dev-guide/HARNESS_DEV_GUIDE.md` | 修改 | +2 / -1 | 指令规范补「适用于不同模型」，更新指令长度 |

## 审计要点

1. **指令影响所有问题**：只改了一处参数规则，全量题没有变差；换模型后要重新跑一遍。
2. **提交记录多一次读取**：`kb_related` 查提交时会读一次笔记正文接口取标题，读取按用户权限进行，正文不返回给模型。
3. **未改的原有问题**：提问写明不查知识库时，模型仍有约三成概率先检索并回答未找到。
