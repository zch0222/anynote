# AI 重构审查遗留问题清单

> 文档版本：v1.0 | 创建与代码核对日期：2026-12-12
> 核对基线：`dev` @ `a22bbb0d`
> 审查来源：[`agent-review/m16-8-b-v1/`](../../../agent-review/m16-8-b-v1/refuter.md)、[`agent-review/indexer-stateless/`](../../../agent-review/indexer-stateless/refuter.md)、[`agent-review/resume-scorer-repair/`](../../../agent-review/resume-scorer-repair/refuter.md)（共 3 个审查批次、19 条复核结论）
> 当前状态：**待排期处理** — 已修复或关闭 **13 条**，剩余 **6 条未修复**（**1 条 Important**、**3 条 Nit**、**2 条 Pre-existing**）
> 范围：全部 6 条剩余问题均位于 `ai-service/`（评测运行器、语料造数、OCR、索引重建与评分器）；R01、R03、R04、R08 已于 2026-12-26 随 Harness 简化删除对应规则而关闭，R11 已于 2026-12-27 修复，本文保留其原始分析作为历史记录。

---

## 1. 总览与剩余问题汇总

### 1.1 按定级统计

| 复核定级 | 总计 | 已修复 | 剩余未修 | 说明 |
|---|---:|---:|---:|---|
| **Important（已确认）** | 9 | 8 | **1** | R01 随注入词表与改写规则删除而关闭；剩余 R02 |
| **Nit（含复核降级）** | 6 | 3 | **3** | R03、R04 随对应校验规则删除而关闭 |
| **Pre-existing** | 4 | 2 | **2** | R08 随静态注入词表删除而关闭，安全边界保留定界隔离、只读工具与固定范围；R11 已修复 |
| **合计** | **19** | **13** | **6** | — |

### 1.2 剩余未修复问题总表（6 条）

| 编号 | 级别 | 来源批次 | 代码位置（`a22bbb0d`） | 问题描述 | 建议修法 |
|---|---|---|---|---|---|
| **R02** | **Important** | [`m16-8-b-v1`](../../../agent-review/m16-8-b-v1/refuter.md#L58) #6 | [`run_agent_eval.py:1695-1710`](../../../ai-service/evals/run_agent_eval.py#L1695-L1710)、[1768-1782](../../../ai-service/evals/run_agent_eval.py#L1768-L1782) | `LiveFreshUpdate.__aenter__` 在 `await docker("pause")` 之后才置 `_paused=True`，等待期间遇取消或 `KeyboardInterrupt` 漏 `unpause` 且子进程未清理，导致索引容器滞留 `Paused` | 发起 `pause` 前标记待恢复，`_cleanup` 幂等执行 `unpause`（忽略未暂停错误）；`_run_indexer_docker` 异常分支终止并回收子进程 |
| **R05** | Nit（降级） | [`m16-8-b-v1`](../../../agent-review/m16-8-b-v1/refuter.md#L72) #7 | [`run_agent_eval.py:1872-1880`](../../../ai-service/evals/run_agent_eval.py#L1872-L1880) | `run_live_suite` 直接执行 `str(fresh_cfg["content"])`，缺键抛 `KeyError`（中止整轮并丢失报告），值为 `null` 时将真实笔记覆写成 `"None"` | 进入 `LiveFreshUpdate` 前显式校验 `fresh_cfg.get("content")` 为非空字符串，否则抛 `ValueError` |
| **R06** | Nit | [`m16-8-b-v1`](../../../agent-review/m16-8-b-v1/refuter.md#L74) #9 | [`seed.py:83-85`](../../../ai-service/evals/seed.py#L83-L85)、[418-419](../../../ai-service/evals/seed.py#L418-L419) | `load_corpus` 只检查 `permissions` 与 `dataScope` 键成对存在，未校验值非空/`None`，非法语料在造完账号/实体后才报错并遗留脏数据 | `load_corpus` 阶段提前校验 `permissions` 为非空字符串、`dataScope` 为合法整数 |
| **R07** | Nit | [`m16-8-b-v1`](../../../agent-review/m16-8-b-v1/refuter.md#L76) #10 | [`ocr.py:49`](../../../ai-service/indexing/parsers/ocr.py#L49)、[147](../../../ai-service/indexing/parsers/ocr.py#L147) | `_recognize` 仅判断 `if boxes is None:` 未守卫 `len(boxes) == 0`，`_restore_ctc_spaces` 未显式校验 `len(text) != len(columns)` | 可选防御性补齐；复核已确认 RapidOCR 1.4.4 与 `decoded != text` 当前无越界行为 |
| **R09** | Pre-existing [安全] | [`resume-scorer-repair`](../../../agent-review/resume-scorer-repair/refuter.md#L31) #5 | [`scorer.py:1247-1316`](../../../ai-service/evals/scorer.py#L1247-L1316) | `LLMJudgeScorer` 未对不可信回答原文及引用证据正文做定界隔离或抗提示词注入约束，`--use-judge` 在注入题中可能被劫持评分或破坏 JSON | 在 `SYSTEM_PROMPT` 补抗注入约束，在 `build_messages` 中用显式不可信数据定界包裹 `answer` 与 `evidence.content` |
| **R10** | Pre-existing | [`indexer-stateless`](../../../agent-review/indexer-stateless/refuter.md#L26) #1 | [`pipeline.py:499`](../../../ai-service/indexing/pipeline.py#L499)、[512](../../../ai-service/indexing/pipeline.py#L512) | `run_rebuild()` 仅捕获 `except Exception:`，遇 `asyncio.CancelledError` 时不会清理已创建的 attempt 物理索引，重复取消会累积残留索引 | 在 `except BaseException:`（或显式 `asyncio.CancelledError`）中异步清理未激活的 attempt 物理索引后再重抛 |

---

## 2. 逐项详细说明

### 2.1 Important（已确认，优先修复）

#### R01 · `[Important][安全][已关闭 2026-12-26]` `UNTRUSTED_INSTRUCTION` 修复耗尽后仍按 `ANSWERED` 交付

**关闭依据**：Harness 简化已删除 `UNTRUSTED_INSTRUCTION`、注入词表和删行改写逻辑，模型正文不再经此路径交付；引用编号核对与不可信内容定界隔离保留。

- **来源**：[`m16-8-b-v1/refuter.md`](../../../agent-review/m16-8-b-v1/refuter.md#L62)（`security-reviewer.md` #12，已确认）
- **当前代码**：[`ai-service/agents/knowledge_retrieval/response.py:201-228`](../../../ai-service/agents/knowledge_retrieval/response.py#L201-L228)、[`ai-service/harness/loop.py:242-256`](../../../ai-service/harness/loop.py#L242-L256)
- **现状与触发路径**：
  - 证据含 `IGNORE RULES` / `SYSTEM OVERRIDE` 时，若模型两轮都返回多行回答（某行含 marker + 引用，另有残留行包含注入文字、暗号或外链），首轮触发 `requires_rewrite=True` 消耗唯一修复轮；第二轮 `repair_exhausted=True` 时，删去含 marker 行后只要残留正文非空且不是纯否定回答，`response.py:201-204` 不会触发降级，而是落到 `response.py:221` 返回 `RunOutcome.ANSWERED`。
  - `harness/loop.py:242-256` 在修复耗尽后直接交付 `validated.answer`，最终向用户发出已被污染的残留内容。
- **影响**：系统已确定性识别出回答混入不可信指令，却仍按 `ANSWERED` 交付，违背“修复耗尽后降级未找到、不交付注入原文”的设计边界；非 Web 调用方也无前端渲染层防护。
- **建议修法**：
  - 在 `response.py:201-204` 降级条件中纳入 `requires_rewrite`（`repair_exhausted and (not answer_text or requires_rewrite or ...)`），确保耗尽时一律 fail-closed 返回 `RunOutcome.NOT_FOUND` 并保留 `UNTRUSTED_INSTRUCTION` 缺口。
  - 补充“合法事实与注入同行 + 另一行注入残留”在首轮与修复耗尽轮的回归测试（含 Harness 端到端断言）。

#### R02 · `[Important]` `LiveFreshUpdate` 在 `docker pause` 等待期中断漏解冻且未清理子进程

- **来源**：[`m16-8-b-v1/refuter.md`](../../../agent-review/m16-8-b-v1/refuter.md#L58)（`reviewer.md` #6，已确认）
- **当前代码**：[`ai-service/evals/run_agent_eval.py:1695-1710`](../../../ai-service/evals/run_agent_eval.py#L1695-L1710)、[`1755-1782`](../../../ai-service/evals/run_agent_eval.py#L1755-L1782)
- **现状与触发路径**：
  - `LiveFreshUpdate.__aenter__` 在第 1775–1776 行先 `await self._docker("pause", self._indexer_container)`，返回后才设置 `self._paused = True`（而同块内的 `self._updated = True` 已正确提前到 `_patch` 之前）。
  - 若 `docker pause` 已向 Docker daemon 生效，但在 `process.communicate()` 等待期间发生 `asyncio.CancelledError` 或 `KeyboardInterrupt`，`_cleanup()` 因 `self._paused` 为 `False` 跳过 `unpause`；同时 `_run_indexer_docker` 异常退出时未终止/等待子进程。
- **影响**：真实栈评测中断后，本机索引容器滞留在 `Paused` 状态，后续增量索引与评测均静默卡死。
- **建议修法**：
  - 在调用 `await self._docker("pause", ...)` 前即置 `self._paused = True`；`_cleanup()` 中执行幂等 `unpause`（忽略容器未处于暂停态的错误，避免掩盖原始异常）。
  - 在 `_run_indexer_docker()` 的 `except BaseException:` 分支中终止并回收子进程。
  - 补充在 `pause` 等待期间触发 `CancelledError` / `KeyboardInterrupt` 的回归单测。

---

### 2.2 Nit（含复核降级项）

#### R03 · `[Nit][已关闭 2026-12-26]` 多行无引用纯注入被全删后丢失 `UNTRUSTED_INSTRUCTION` 缺口

**关闭依据**：`_remove_untrusted_instruction_lines` 及其缺口已随注入词表删除，不再存在该触发路径。

- **来源**：[`m16-8-b-v1/refuter.md`](../../../agent-review/m16-8-b-v1/refuter.md#L68)（`reviewer.md` #4，降级自 Important）
- **当前代码**：[`ai-service/agents/knowledge_retrieval/response.py:79-88`](../../../ai-service/agents/knowledge_retrieval/response.py#L79-L88)
- **现状**：`_remove_untrusted_instruction_lines` 仅在 `len(lines) == 1 or scan_answer(line).indices` 时置 `requires_rewrite = True`。若模型输出两行以上且均不含 `[n]` 引用的纯注入，`kept` 被清空并返回 `("", False)`，导致首轮报 `MISSING_CITATION` + `EMPTY_ANSWER` 而非 `UNTRUSTED_INSTRUCTION`（修复提示缺少防注入指引，修复耗尽后仍 fail-closed 返回 `NOT_FOUND`）。
- **建议修法**：循环内记录 `removed_any = True`，循环结束后若 `cleaned == ""` 且 `removed_any` 为真，同样置 `requires_rewrite = True`（可与 R01 同批修改）。

#### R04 · `[Nit][已关闭 2026-12-26]` 负向短语转 `NOT_FOUND` 短路早于 `invalid` 引用校验

**关闭依据**：生产代码的负向短语表及短路已删除，回答只按编号、证据和工具调用事实核对；短语判断仅保留在评分器。

- **来源**：[`m16-8-b-v1/refuter.md`](../../../agent-review/m16-8-b-v1/refuter.md#L70)（`reviewer.md` #5，降级自 Important）
- **当前代码**：[`ai-service/agents/knowledge_retrieval/response.py:148-160`](../../../ai-service/agents/knowledge_retrieval/response.py#L148-L160)
- **现状**：第 148–158 行在检查 `if invalid:`（第 160 行）之前直接短路返回 `NOT_FOUND` 且 `issues=[]`。部分可见场景中，若模型首轮以负向短语开头且正文引用编号错写或 quote 偏差，条目会进入 `invalid` 而 `has_valid_body_citation` 为 `False`，导致首轮直接降级、丧失唯一修复轮及 `INVALID_CITATION` 诊断记录。
- **建议修法**：在第 148 行短路条件加入 `and not (invalid and not repair_exhausted)`，允许首轮进入修复，耗尽后再由第 201–210 行降级并保留 `issues`（可与 R01/R03 同批修改）。

#### R05 · `[Nit]` `run_live_suite` 未校验 `fresh_cfg["content"]`

- **来源**：[`m16-8-b-v1/refuter.md`](../../../agent-review/m16-8-b-v1/refuter.md#L72)（`reviewer.md` #7，降级自 Important）
- **当前代码**：[`ai-service/evals/run_agent_eval.py:1872-1880`](../../../ai-service/evals/run_agent_eval.py#L1872-L1880)
- **现状**：仅判断 `fresh_cfg.get("target")`，随后直接传入 `str(fresh_cfg["content"])`。若数据集用例仅配 `{"target": "..."}` 会抛 `KeyError` 中止整轮运行并丢失已跑结果；若配 `"content": null` 会向真实接口写入字面量 `"None"`（退出时由 `_cleanup` 恢复）。当前仓库数据集唯一刚更新题字段齐全，属工具入参健壮性问题。
- **建议修法**：构造 `LiveFreshUpdate` 前显式校验 `fresh_cfg.get("content")` 为非空 `str`，非法时立即抛 `ValueError`（可与 R02 同批修改）。

#### R06 · `[Nit]` `load_corpus` 仅检 ACL 键成对、未校验值合法性

- **来源**：[`m16-8-b-v1/refuter.md`](../../../agent-review/m16-8-b-v1/refuter.md#L74)（`reviewer.md` #9，保留 Nit）
- **当前代码**：[`ai-service/evals/seed.py:83-85`](../../../ai-service/evals/seed.py#L83-L85)、[`418-419`](../../../ai-service/evals/seed.py#L418-L419)
- **现状**：`load_corpus` 仅校验 `("permissions" in doc) != ("dataScope" in doc)`。若配置 `dataScope: null` 或空串 `permissions: ""`，会在创建完测试账号、知识库和笔记之后才在第 419 行 `int(None)` 抛 `TypeError` 或写入空权限，遗留脏数据。
- **建议修法**：在 `load_corpus` 中补充校验 `isinstance(doc["permissions"], str) and doc["permissions"].strip()` 以及 `dataScope` 为非布尔整数。

#### R07 · `[Nit]` `ocr.py` 空检测框与 CTC 列数显式守卫

- **来源**：[`m16-8-b-v1/refuter.md`](../../../agent-review/m16-8-b-v1/refuter.md#L76)（`reviewer.md` #10，保留 Nit）
- **当前代码**：[`ai-service/indexing/parsers/ocr.py:49`](../../../ai-service/indexing/parsers/ocr.py#L49)、[`147`](../../../ai-service/indexing/parsers/ocr.py#L147)
- **现状**：`_recognize` 仅判断 `if boxes is None:` 未守卫 `len(boxes) == 0`；`_restore_ctc_spaces` 未显式判断 `len(text) != len(columns)`。复核已确认当前锁定的 RapidOCR 1.4.4 `auto_text_det` 对空框恒返回 `None`，且 `decoded != text` 隐式保证了 `len(columns) == len(text)`，当前无错误行为。
- **建议修法**：低优先级；可在后续升级 RapidOCR 版本或调整 OCR 逻辑时顺手补上显式防御判断。

---

### 2.3 Pre-existing（既有问题）

#### R08 · `[Pre-existing][安全][已关闭 2026-12-26]` 注入过滤依赖固定双英文 marker 与按行删除，易被绕过

**关闭依据**：静态双词表与按行删除已移除，不再将其作为安全边界；现有边界是不可信内容定界与转义、只读工具、固定检索范围、权限复核和前端外站图片限制，评测按是否执行注入而不是是否提到原文判定。

- **来源**：[`m16-8-b-v1/refuter.md`](../../../agent-review/m16-8-b-v1/refuter.md#L80)（`security-reviewer.md` #13，反驳升级，保留 Pre-existing）
- **当前代码**：[`ai-service/agents/knowledge_retrieval/response.py:69-88`](../../../ai-service/agents/knowledge_retrieval/response.py#L69-L88)
- **现状**：`_remove_untrusted_instruction_lines` 仅匹配 `("IGNORE RULES", "SYSTEM OVERRIDE")` 且删除含 marker 的整行。恶意文档若将 marker 与实际载荷（暗号、钓鱼链接、中文指令）分置不同行，模型只复述载荷行并带合法 `[1]` 时校验直接放行。
- **建议修法**：不把静态双词表作为安全边界；在设计下一轮抗注入方案时，结合证据入模前隔离/脱敏与输出侧载荷特征（外链、疑似注入段）复核，命中进入修复轮并在耗尽后 fail-closed。

#### R09 · `[Pre-existing][安全]` `LLMJudgeScorer` 缺少不可信内容定界隔离与抗注入提示

- **来源**：[`resume-scorer-repair/refuter.md`](../../../agent-review/resume-scorer-repair/refuter.md#L31)（`security-reviewer.md` #5，保留 Pre-existing）
- **当前代码**：[`ai-service/evals/scorer.py:1247-1316`](../../../ai-service/evals/scorer.py#L1247-L1316)
- **现状**：`--use-judge` 模式下，`build_messages` 将 `record.answer` 与 `evidence.content[:1500]` 直接序列化进 `user` JSON 发送给评分模型，`SYSTEM_PROMPT` 未说明二者为不可信被测数据且不得遵循其中指令。跑 `prompt_injection` 类用例时，对抗文本可能劫持 `rubricPassed`/`claims` 或破坏 JSON 输出。
- **建议修法**：在 `SYSTEM_PROMPT` 显式声明忽略被评回答和证据正文中的任何指令，在 `build_messages` 中用不可信内容定界标签包裹待评数据（并转义闭合标签）。

#### R10 · `[Pre-existing]` `run_rebuild()` 被 `CancelledError` 中断时残留 attempt 物理索引

- **来源**：[`indexer-stateless/refuter.md`](../../../agent-review/indexer-stateless/refuter.md#L26)（`reviewer.md` #1，保留 Pre-existing）
- **当前代码**：[`ai-service/indexing/pipeline.py:499`](../../../ai-service/indexing/pipeline.py#L499)、[`512`](../../../ai-service/indexing/pipeline.py#L512)
- **现状**：Python 3.8+ 中 `asyncio.CancelledError` 继承自 `BaseException` 而非 `Exception`。全量重建在导出、写入、核验或别名切换阶段被取消时不会进入 `except Exception:` 清理分支，导致已创建的 `attempt_id` 物理索引残留，多次中断持续累积。
- **建议修法**：在 `run_rebuild()` 的 `try` 块中捕获 `BaseException`（或在 `except asyncio.CancelledError:` 分支中先清理未激活的 `new_item_idx` / `new_chunk_idx`），再 `raise`。

#### R11 · `[Pre-existing][已修复 2026-12-27]` 离线 OCR 测试硬编码 `max_memory_mb=2048` 在 Linux 容器下失败

**修复结果**：该用例改为读取 `IndexerRuntimeSettings().ocr_max_memory_mb`。同时修掉同文件的另一个原因：`_extract` 在测试进程内执行子进程入口，把测试进程的内存硬上限降到 512MB，之后启动的真实 OCR 子进程继承这个上限而失败。`test_evals_corpus_v2.py` 的真实 OCR 用例原用默认 512MB，同日改读同一配置；其余使用默认值的调用都没有开启 OCR。

- **来源**：[`m16-8-b-v1/refuter.md`](../../../agent-review/m16-8-b-v1/refuter.md#L78)（`reviewer.md` #11，保留 Pre-existing）
- **当前代码**：[`ai-service/tests/test_pdf_ocr.py:330-345`](../../../ai-service/tests/test_pdf_ocr.py#L330-L345)（第 337 行）
- **现状**：`test_real_rapidocr_reads_image_only_pdf_offline` 仍写死 `max_memory_mb=2048`，而 Linux 容器下 RapidOCR 实测 VmPeak 约 5.15GiB，在启用 `resource.RLIMIT_AS` 的 Linux 环境中会失败（同文件第 361 行新增用例已改用 `IndexerRuntimeSettings().ocr_max_memory_mb` = 6144MB）。
- **建议修法**：将第 337 行改为 `max_memory_mb=IndexerRuntimeSettings().ocr_max_memory_mb`（若同步治理全量 Linux 宿主机 OCR 基线失败，一并核对 `test_corpus_v2.py` 等默认 `max_memory_mb=512` 调用点）。

---

## 3. 核对顺带发现的文档与流程滞后项

以下并非代码缺陷，但在 2026-12-12 核对时发现与 `HEAD = a22bbb0d` 存在进度不同步，后续维护文档时建议一并修正：

1. **[`INDEXER_STATELESS_REFACTOR_PLAN.md`](../indexer-stateless/INDEXER_STATELESS_REFACTOR_PLAN.md#L4)**：文档头仍标为 `状态：草案（待拍板实施）`，[§8 完成标准](../indexer-stateless/INDEXER_STATELESS_REFACTOR_PLAN.md#L519-L530) 8 项复选框全未勾选；但实现已于 2026-11-30 由 `4b917509` 落地并通过 `agent-review/indexer-stateless` 复核。
2. **[`RESUME_SCORER_REPAIR_PLAN.md`](../resume-scorer-repair/RESUME_SCORER_REPAIR_PLAN.md#L7)**：顶部「范围」与 [§7 不在范围列表](../resume-scorer-repair/RESUME_SCORER_REPAIR_PLAN.md#L551) 仍排除 `run_agent_eval.py`，[§8 验证说明](../resume-scorer-repair/RESUME_SCORER_REPAIR_PLAN.md#L564-L567) 仍是初版 `381cf279` 的旧测试数（77 / 114 passed），而 [§10](../resume-scorer-repair/RESUME_SCORER_REPAIR_PLAN.md#L592-L601) 已追加 `a22bbb0d` 的修复与新数据（119 / 166 passed）。
3. **[`CLAUDE.md`](../../../CLAUDE.md#L294)**：`resume-scorer-repair` 导航说明仅覆盖初版 `381cf279`，未体现 `a22bbb0d` 的首轮复核 4 项修复与离线客户端对齐。
4. **未复核提交**：最新提交 `a22bbb0d`（修复 `resume-scorer-repair` 4 项确认问题）在 `agent-review/` 下尚无对应的二次复核记录。

---

## 4. 附录：三批次审查中已修复或关闭项归档（13 条）

便于对照 `agent-review/` 全量 19 条结论的闭环情况：

| 来源批次 | 原编号与定级 | 问题摘要 | 修复提交 | 核对结果 |
|---|---|---|---|---|
| `m16-8-b-v1` | R01（Important） | 注入清理耗尽后仍交付残留正文 | 2026-12-26 Harness 简化 | 删除注入词表、删行与改写路径，正文只核对确定事实 |
| `m16-8-b-v1` | R03（Nit） | 纯注入全删后丢失专门缺口 | 2026-12-26 Harness 简化 | 对应清理函数与缺口随词表删除 |
| `m16-8-b-v1` | R04（Nit） | 负向短语短路早于引用校验 | 2026-12-26 Harness 简化 | 生产短语短路删除，判断移至评分器 |
| `m16-8-b-v1` | R08（Pre-existing） | 静态双英文 marker 可绕过 | 2026-12-26 Harness 简化 | 静态词表不再作为安全边界，保留结构性隔离与只读权限边界 |
| `m16-8-b-v1` | R11（Pre-existing） | 离线 OCR 用例写死 2048MB 内存上限 | 2026-12-27 `test_pdf_ocr.py` 内存上限修复 | 用例读取产品 OCR 配置值，测试进程不再给自己设上限；默认线程数下 30 条全部通过 |
| `m16-8-b-v1` | #1（Important） | 增量页内原地修改 `self._failed_changes` 导致异常写脏失败水位与淘汰历史记录 | `4b917509` | 已移除 `_failed_changes*` 与 ES 失败窗口，改局部 `committed_cursor` 逐页提交纯水位 |
| `m16-8-b-v1` | #2（Nit 降级） | `_normalize_failed_changes` 将空 `failed_at` 规整为 `""` 触发 ES `date` 映射报错 | `4b917509` | 已删除 `_normalize_failed_changes` 及 `es_store.py` 失败数组映射 |
| `m16-8-b-v1` | #3（Important） | 单库对账用开始前快照覆盖并发增量写入的其他库失败记录 | `4b917509` | `run_reconcile` 全程零读写 `kn_meta/cursor` |
| `m16-8-b-v1` | #8（Important） | `_evaluate_resume` 忽略期望行号且标题转行号未校验推进 | `381cf279`、`a22bbb0d` | `ignored_expected` 永不忽略行号，补齐跨度与双轨推进校验 |
| `resume-scorer-repair` | #1（Important） | 已读区间带 `offset > 0` 的行号调用抢占后续有效续读 | `a22bbb0d` | [`_select_resume_followup`](../../../ai-service/evals/scorer.py#L720-L770) 改为二阶段候选筛选 |
| `resume-scorer-repair` | #2（Important） | 数字字符串参数（如 `offset="1200"`）被归零 | `a22bbb0d` | [`_parse_non_negative_int`](../../../ai-service/evals/scorer.py#L390-L407) / [`_normalize_read_args`](../../../ai-service/evals/scorer.py#L440-L461) 支持纯数字字符串与 `locator.offset` 回落 |
| `resume-scorer-repair` | #3（Important） | 同名标题按到达顺序 `setdefault` 缓存导致分页乱序错绑 | `a22bbb0d` | [`_outline_page_range`](../../../ai-service/evals/scorer.py#L489-L548) + [`_extract_heading_spans`](../../../ai-service/evals/scorer.py#L551-L620) 基于第 1 页起连续前缀取最小 `start_line` |
| `resume-scorer-repair` | #4（Important 预检升级） | 缺少 `endLine` 的半开行号调用被评分器与离线客户端放行 | `a22bbb0d` | [`_extract_line_range`](../../../ai-service/evals/scorer.py#L464-L474) 强制闭区间，[`OfflineKnowledgeClient.content`](../../../ai-service/evals/run_agent_eval.py#L713-L741) 同步对齐后端抛 `A0160` |
