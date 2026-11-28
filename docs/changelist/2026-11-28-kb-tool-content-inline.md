# 知识工具正文内联与移除首轮预取变更清单

## 概览

本批按《对话 369 `kb_read` 误报空正文》方案 A 实施：知识工具正文随 `role="tool"` 结果返回，工具证据不再倒插为问题前的 `user` 消息；同时彻底删除首轮预取，检索动作完全由模型决定。
共 **25 个文件：新增 2、修改 23、删除 0**；**新增 263 行、删除 180 行**（含本清单）。目录分布：`ai-service` 16、`infra` 1、契约与文档 8（含本清单）。本批不涉及 Java、前端或 OpenAPI 生成物。

### 验证结果

| 命令 / 操作 | 实际结果 |
|---|---|
| `python -m pytest ai-service/tests/test_action_preview.py ai-service/tests/test_config.py ai-service/tests/test_context.py ai-service/tests/test_knowledge_tools.py ai-service/tests/test_harness_knowledge_agent.py -q`（实现前，使用全局 Anaconda） | 未进入测试：全局环境 `pydantic` / `pydantic_core` 版本不匹配 |
| `/c/Users/YXLMz/.venvs/anynote-ai-fix/Scripts/python.exe -m pytest ai-service/tests/test_action_preview.py ai-service/tests/test_config.py ai-service/tests/test_context.py ai-service/tests/test_knowledge_tools.py ai-service/tests/test_harness_knowledge_agent.py -q`（实现前） | **8 failed**，复现正文未内联、证据倒插、preview 破坏 JSON、prefetch 配置仍存在 |
| 同一定向 pytest 命令（实现后） | **79 passed** |
| `cd ai-service && /c/Users/YXLMz/.venvs/anynote-ai-fix/Scripts/python.exe -m pytest --disable-warnings` | **538 passed, 21 skipped, 1 warning in 11.36s** |
| `git diff --check` | 通过；仅 Git 提示两个测试文件的 CRLF 换行转换警告，无 whitespace error |

## Python Harness 实现

| 文件 | 状态 | 作用与原因 |
|---|---|---|
| `ai-service/tools/knowledge/kb_read.py` | 修改 | 在 `kb_read` 结果 JSON 中内联本次读取正文，并声明完整展示上限，避免默认一页被压成不可读的短预览 |
| `ai-service/tools/knowledge/kb_grep.py` | 修改 | 在每条 grep 命中中内联命中上下文，使模型能从工具结果直接阅读证据 |
| `ai-service/retrieval/search.py` | 修改 | 在 `kb_search` 结果行中内联合并后的命中正文，保持正文与 `evidenceId` 同属同一条工具结果 |
| `ai-service/tools/knowledge/kb_search.py` | 修改 | 更新工具描述为返回命中正文，避免模型仍按“正文在独立证据里”理解返回结构 |
| `ai-service/harness/action/preview.py` | 修改 | 为单文档 JSON 结果增加按 `content` 字段收缩的结构化预览，预算不足时仍保留合法 JSON 与定位元数据 |
| `ai-service/harness/action/plane.py` | 修改 | 修正观察注释，不再把证据编号描述为不进入模型上下文 |
| `ai-service/harness/context/builder.py` | 修改 | 删除问题前独立证据层的收集、预算与编译，工具证据只随对应 `role="tool"` 交换进入上下文 |
| `ai-service/retrieval/session.py` | 修改 | 删除首轮预取状态、构造参数、合成工具事件与 `_prefetch`，保留权限范围准备、历史复核和会话释放 |
| `ai-service/harness/runtime.py` | 修改 | 不再把 `kb_search` 作为预取工具注入检索会话中间件 |
| `ai-service/core/config.py` | 修改 | 删除 `prefetch_enabled` 运行配置，使首轮检索不存在可恢复的开关 |

## Python 单元测试

| 文件 | 状态 | 作用与原因 |
|---|---|---|
| `ai-service/tests/test_knowledge_tools.py` | 修改 | 断言 `kb_search`、`kb_grep`、`kb_read` 返回正文，并复现默认长度 `kb_read` 不应退化成 500 字预览 |
| `ai-service/tests/test_harness_knowledge_agent.py` | 修改 | 覆盖模型自行 `kb_read` 后正文只在 tool 消息出现、无自动首轮检索，以及移除 prefetch 后的运行编排 |
| `ai-service/tests/test_context.py` | 修改 | 将原大证据引用用例改为工作区证据不在问题前单独注入的回归用例 |
| `ai-service/tests/test_action_preview.py` | 修改 | 覆盖单文档 JSON 在预算不足时收缩正文且保留合法 JSON、`evidenceId` 与定位元数据 |
| `ai-service/tests/test_config.py` | 修改 | 验证 `prefetch_enabled` 已删除，历史 Nacos 残留键被 Pydantic 忽略 |
| `ai-service/tests/test_runtime.py` | 修改 | 同步 RunManager 测试说明，移除首轮预取表述 |

## 配置、契约与文档

| 文件 | 状态 | 作用与原因 |
|---|---|---|
| `infra/docker/nacos/configs/anynote-ai-harness.yml` | 修改 | 删除本地种子配置中的 `prefetch-enabled`，与代码删除配置键保持一致 |
| `.claude/openspec/changes/2026-11-28-kb-tool-content-inline.md` | 新增 | 固定工具正文内联、上下文、preview、配置删除与明确不做的契约 |
| `docs/ai-refactor/AI_REFACTOR_PLAN.md` | 修改 | 将注入防护与上下文分层中的独立证据层表述改为随工具结果进入上下文 |
| `docs/ai-refactor/KNOWLEDGE_RETRIEVAL_PLAN.md` | 修改 | 更新证据正文流向、首轮模型决策、示例、消融范围与风险应对，移除预取设计 |
| `docs/ai-refactor/KNOWLEDGE_AGENT_V3_PLAN.md` | 修改 | 在历史版本 3 文档顶部标注 2026-11-28 后预取与独立证据层已被新契约取代 |
| `docs/ai-refactor/README.md` | 修改 | 同步版本 3 导航说明，避免把已删除的预取开关当作当前能力 |
| `docs/ai-refactor/AI_MILESTONES.md` | 修改 | 从待做消融项移除首轮预取并注明其已删除 |
| `CLAUDE.md` | 修改 | 同步 AI 重构导航中的当前状态，防止后续 Agent 按旧预取设计工作 |
| `docs/changelist/2026-11-28-kb-tool-content-inline.md` | 新增 | 按实际 Git 结果汇总本批文件、验证和审计重点 |

## 审计要点

1. **正文与证据同源**：重点看 `kb_read.py`、`kb_grep.py`、`retrieval/search.py`，内联 `content` 必须与登记到工作区的正文一致，权限和引用核验不能因内联而绕开。
2. **上下文时间线**：重点看 `harness/context/builder.py`，证据不得再作为问题前的 `user` 消息出现；`<untrusted-evidence>` 定界仍必须保留在对应 `role="tool"` 消息上。
3. **preview 合法性**：重点看 `harness/action/preview.py`，预算紧张时只能收缩 `content`，不能破坏 JSON 或丢失 `evidenceId/ref/locator/truncated`。
4. **prefetch 彻底性**：重点看 `retrieval/session.py`、`core/config.py` 与 Nacos 种子配置；不应存在自动检索分支、合成工具事件或仍可开启的配置键。
5. **验证边界**：本次只跑宿主机 Python 单测；未做真实模型重放和真实栈 e2e。外部历史 e2e 编排若仍恢复 `prefetch-enabled`，该键现在会被忽略，不代表预取仍可开启。
