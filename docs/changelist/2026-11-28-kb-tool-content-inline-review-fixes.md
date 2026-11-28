# 知识工具正文内联审查问题修复清单

## 概览

本批按[审查修复方案](../ai-refactor/fix/KB_TOOL_CONTENT_INLINE_REPAIR_PLAN.md)修复 F1–F6：证据快照不可变、列表定位优先、统一最终表示计量、展示续读、历史与工具双向回收及定界符防伪造。
开工时工作区已有正文内联与删除预取的未提交改动；本清单以保存的开工基线和仓库密封的 `docs/report/fix-kb-read/scope.patch` 为对照，只统计本次修复增量，前批文件仍见[原清单](./2026-11-28-kb-tool-content-inline.md)。

共 **23 个文件：新增 1、修改 22、删除 0**；**新增 1532 行、删除 154 行**。目录分布：`ai-service` 15（实现 10、测试 5），契约与文档 8（含本清单）。不涉及 Java、前端、OpenAPI、数据库或 Nacos 新增改动，也没有生成物。

### 验证结果

以下 `PY` 均指宿主机 `C:\Users\YXLMz\.venvs\anynote-ai-fix\Scripts\python.exe`，pytest 工作目录为 `ai-service`；未使用 Docker 挂载运行单测。

| 命令 / 操作 | 实际结果 |
|---|---|
| 开工基线：相关既有 7 个测试文件 | **105 passed** |
| F4 六条复现，修复前 | **5 failed、1 passed**；失败均为新正文仍复用 E1 |
| F4 修复后：证据、`kb_view_doc` 与三个工具重读 | **28 passed** |
| `PY -m pytest tests/test_action_preview.py -q`，预览修复前 | **14 failed、6 passed** |
| 预览修复后：预览及长 search/grep 定向 | **24 passed** |
| `PY -m pytest tests/test_context_tool_exchange.py -q`，ContextBuilder 修复前 | **9 failed、7 passed** |
| ContextBuilder 修复后：该文件与预览 | **36 passed** |
| 工具说明契约，修改前 / 修改后 | **1 failed** / `test_knowledge_tools.py` **44 passed** |
| 修复方案 §7.3 的 7 个定向测试文件 | **145 passed** |
| 第一次 `PY -m pytest --disable-warnings` | 576 passed、21 skipped、1 failed；既有 `test_models.py` 的 TOTAL/STREAM_IDLE 5ms 竞态 |
| 上述 TOTAL 用例单独重复 | 第 4 次失败，3 次通过、1 次失败；未修改无关模块 |
| 第二次 `PY -m pytest --disable-warnings` | **578 passed、21 skipped、1 warning in 16.13s** |
| `git diff --check` | 通过；仅两个前批测试文件的 CRLF 转换提示 |
| 真实模型重放、真实 Docker 栈 e2e | **未验证**；已执行的是脚本化 Harness，不冒充真实模型或真实栈结果 |

## Python Harness 与知识工具

| 文件 | 状态 | 作用与原因 |
|---|---|---|
| `ai-service/retrieval/evidence.py` | 修改 | 位置键追加快照版本和正文 SHA-256，正文或版本变化时分配新编号，避免旧证据被重读覆盖或错配正文 |
| `ai-service/retrieval/search.py` | 修改 | `kb_search` 结果正文改用登记后的 `item.content`，保证模型正文与证据编号同源 |
| `ai-service/tools/knowledge/kb_read.py` | 修改 | 返回登记正文，并说明展示裁剪、双 offset 单位及续读必须保留原 subtype 和范围 |
| `ai-service/tools/knowledge/kb_grep.py` | 修改 | 返回登记正文，区分单条展示裁剪与整条省略，并限定可恢复的 `kb_read` 定位映射 |
| `ai-service/tools/knowledge/kb_search.py` | 修改 | 说明展示裁剪与 `omitted.results` 的不同语义，禁止把 chunk/section 定位直接伪装成读取参数 |
| `ai-service/tools/knowledge/args.py` | 修改 | `KbReadArgs.offset` 同时接受源 `nextOffset` 与展示 `contentNextOffset`，明确单位和原范围约束 |
| `ai-service/tools/knowledge/common.py` | 修改 | 更新完整展示长度注释，避免继续宣称所有列表只能整条省略 |
| `ai-service/harness/action/preview.py` | 修改 | 统一 `measure`，实现单文档展示续读、严格字段校验、正文列表元数据优先与公平水位收缩 |
| `ai-service/harness/action/plane.py` | 修改 | 同步观察阶段注释，使字符预览与正文列表行为符合统一预览器 |
| `ai-service/harness/context/builder.py` | 修改 | 删除外层字符二分，按最终转义包装计量，双向回收历史/工具预算并收拢唯一安全包装出口 |

## Python 测试

| 文件 | 状态 | 作用与原因 |
|---|---|---|
| `ai-service/tests/test_retrieval_evidence_text.py` | 修改 | 覆盖同快照去重、正文/版本变化追加编号、旧快照不变及显式位置版本优先 |
| `ai-service/tests/test_knowledge_tools.py` | 修改 | 覆盖三个工具更新重读、引用核验、长命中定位保留及模型可见续读说明 |
| `ai-service/tests/test_action_preview.py` | 修改 | 覆盖公平收缩、尾部省略累计、字段冲突、重复/空预览、UTF-16/doc offset 和自定义量纲 |
| `ai-service/tests/test_context_tool_exchange.py` | 修改 | 覆盖 CharacterCounter/TiktokenCounter 区间、双向回收、交换降级、Manifest 与定界符转义预算 |
| `ai-service/tests/test_harness_knowledge_agent.py` | 修改 | 以脚本化模型覆盖八次长读取、动态续读原范围及同 Run 更新后的新证据引用 |

## 契约与文档

| 文件 | 状态 | 作用与原因 |
|---|---|---|
| `.claude/openspec/changes/2026-11-28-kb-tool-content-inline.md` | 修改 | 固定快照、预览、双向预算、安全包装与完整 token 门禁边界，消除“编号不变”的歧义 |
| `docs/ai-refactor/fix/KB_TOOL_CONTENT_INLINE_REPAIR_PLAN.md` | 修改 | 回写拍板规则、实施状态和实际验收结果，保留 F1–F6 设计与测试依据 |
| `docs/ai-refactor/AI_MILESTONES.md` | 修改 | 记录修复前红色数据、修复后定向/全量结果、既有超时抖动及未验证项 |
| `docs/ai-refactor/AI_REFACTOR_PLAN.md` | 修改 | 更新大结果、快照去重、双向预算和注入防护的当前架构描述 |
| `docs/ai-refactor/KNOWLEDGE_RETRIEVAL_PLAN.md` | 修改 | 更新正文列表、快照合并、展示续读和受支持定位恢复契约 |
| `docs/ai-refactor/AGENT_OUTPUT_TEXT_PLAN.md` | 修改 | 将历史定界符伪造问题标记为已修复并链接本次契约 |
| `CLAUDE.md` | 修改 | 同步 AI 文档导航中的定界符修复状态与修复方案入口 |
| `docs/changelist/2026-11-28-kb-tool-content-inline-review-fixes.md` | 新增 | 按开工基线列出本次逐文件增量、真实验证结果与审计重点 |

## 审计要点

1. **证据不可变性**：重点核对 `evidence.py` 的显式版本优先与 UTF-8 摘要，以及三个工具是否都使用登记后的正文；旧 E 编号绝不能被覆盖。
2. **最小骨架与统一量纲**：重点核对 `preview.py` 和 `_fit_tool_result`，所有候选必须按完整序列化及最终转义包装计量，不能回到外层字符二分。
3. **续读正确性**：`contentNextOffset` 必须基于原 locator.offset 重算，doc 使用 Python 字符、其他 ref 使用 UTF-16；源 `nextOffset/notices` 不改写。
4. **预算与配对**：第二轮必须从原始交换重算；最小层仍超额时只能省略完整 assistant/tool 交换，不能留下孤儿 tool 消息。双侧饱和由既有完整门禁拒绝。
5. **安全边界**：伪造定界符只在模型消息中转义，工作区与引用核验保留原文；该措施不代表消除广义提示注入。
6. **验证边界**：定向与第二次全量 pytest 通过，但首次全量及单测重复暴露了未修改的 5ms 超时竞态；真实模型和真实 Docker 栈均未验证。
