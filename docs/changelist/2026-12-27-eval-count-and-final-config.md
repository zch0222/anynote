# Changelist：修正计数评测题并记录最终配置复测

> 分支：`dev` | 完成日期：2026-12-27 | 前一批：[`2026-12-27-real-model-verification.md`](./2026-12-27-real-model-verification.md)

## 概览

「评测库甲里我有多少篇笔记」的标准答案随语料增加已过时，由 14 改为 21，并加测试防止再次过时；补记最终配置下的 43 题复测结果。

- **改动范围**：新增 0 个文件、修改 **3** 个文件、删除 0 个文件，合计 **+37 / −3** 行，不含本清单。以提交前的 `git diff HEAD --numstat` 为准。
- **不在提交里的本机配置**：`stepfun` 上限改为 500000；`agent_main` 改为 `reasoning_content` / `original`；Nacos 的 `visual-read-enabled` 改为 `true`。

### 验证结果

| 检查项 | 方式 | 实际结果 |
|---|---|---|
| 新用例先失败 | `pytest tests/test_evals_agent_runner.py -k count_notes` | 改答案前 **1 failed**，改后通过 |
| 相关单测 | `pytest tests/test_evals_agent_runner.py tests/test_evals_scorer.py tests/test_harness_rules.py` | **164 passed** |
| 配置核对 | 真实模型经网关提问 2 题 | PDF 第 2、3 页图像已发送且答对；思考过程流式展示并落库；篇数答 21 |
| 评测集复测 | 43 题各 1 次，最终配置 | 结果类型正确 **41/43**，标注正确 **43/43**；未过的 2 题依赖本机未开启的 OCR |
| 清理 | 接口删除与数据库核对 | 评测知识库、账号和测试会话已删除 |

## 逐文件说明

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/evals/datasets/agent_v1.jsonl` | 修改 | +1 / -1 | 计数题期望与评分说明由 14 改为 21，与语料一致 |
| `ai-service/tests/test_evals_agent_runner.py` | 修改 | +15 / -0 | 期望篇数必须等于语料里该提问人的笔记数，语料增减时会直接报错 |
| `docs/ai-refactor/AI_MILESTONES.md` | 修改 | +21 / -2 | 补最终配置复测，更正「打开思考后参数错误下降」的小样本结论，登记 3 个工具问题 |

## 审计要点

1. **小样本结论已更正**：打开思考解析没有降低全量题目的参数错误率，改善的是首字时间和要点覆盖。
2. **另外两题没有改答案**：核对后期望无误，问题在工具返回的信息不够。
