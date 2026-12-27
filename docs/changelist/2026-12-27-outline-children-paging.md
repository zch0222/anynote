# Changelist：目录下级续页提示与管理台 fast 卡片文案

> 分支：`dev` | 完成日期：2026-12-27 | 前一批：[`2026-12-27-context-limit-follow-ups.md`](./2026-12-27-context-limit-follow-ups.md)

## 概览

`kb_outline` 展开下级时只取一页，没取完也不告诉模型，现在附上总数和续页标记；管理台 `fast` 卡片不再介绍已删除的历史压缩。

- **改动范围**：新增 0 个文件、修改 **6** 个文件、删除 0 个文件，合计 **+68 / −13** 行，不含本清单。以提交前的 `git diff HEAD --numstat` 为准。
- **不在范围内**：未跟踪的 `agent-review/`、`generated-images/` 不提交。

### 验证结果

| 检查项 | 方式 | 实际结果 |
|---|---|---|
| 新用例先失败 | `pytest tests/test_knowledge_tools.py -k more_pages` | 修复前 **1 failed**（`KeyError: 'childrenTotal'`），修复后通过 |
| Python 单测 | 每个测试文件一个 `pytest` 进程，BLAS 单线程 | **864 passed / 22 skipped / 7 failed**；失败的 7 条真实 RapidOCR 用例与上一批相同 |
| 管理台 | `vitest run`、`eslint` | **203 passed**，lint 通过 |
| 管理台真实栈 | 浏览器核对 `fast` 卡片；`playwright test provider-context-limit.spec.ts` | 新文案显示、旧文案消失，截图已核对深色主题；用例 **1 passed** |
| 真实栈 E2E | `python -m evals.run_realstack_e2e --groups process,retrieval,content-inline` | `process` **2 passed**；`retrieval` **20 passed / 14 skipped**；`content-inline` **6 passed**；模型绑定已恢复 |

**未执行**：真实模型验证。`stepfun` 返回 402 `quota_exceeded`，账户额度不足；工具描述的变化也要等这次验证一并核对。

## 逐文件说明

| 文件 | 状态 | 行数 | 作用与原因 |
|---|---|---:|---|
| `ai-service/tools/knowledge/kb_outline.py` | 修改 | +21 / -10 | 下级没取完时附总数和续页标记，并在工具描述里说明翻页方式；原先超过一页的小节会无提示消失 |
| `ai-service/tests/test_knowledge_tools.py` | 修改 | +29 / -0 | 复现用例：一章 73 节只返回 50 节时必须带总数与续页标记，取完的章节不带 |
| `apps/manage/app/lib/schemas/model-provider.ts` | 修改 | +2 / -2 | `fast` 卡片标题与说明改为评测评分用途 |
| `apps/manage/test/app/model-provider.test.ts` | 修改 | +9 / -0 | 断言确认过的卡片文案 |
| `docs/ai-refactor/AI_MILESTONES.md` | 修改 | +6 / -0 | 记录本批修复和真实模型验证受阻的原因 |
| `docs/manage/MANAGE_PLAN.md` | 修改 | +1 / -1 | `fast` 的用途说明同步 |

## 审计要点

1. **工具结果多了两个字段**：只有下级没取完时才出现 `childrenTotal` 与 `childrenHasMore`，取完时结果与原来相同。
2. **工具描述会影响模型行为**：新增一句翻页说明，真实模型下的效果尚未核对。
3. **`childrenTotal` 是接口返回的总数**：超管默认范围会再按普通成员口径过滤，展示条数可能小于总数，与顶层 `total` 的口径一致。
