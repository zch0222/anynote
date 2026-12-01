# 续读评分器范围校验与推进判定修复方案

> 文档版本：v1.2 | 创建：2026-12-01 | 实施：2026-12-01 | 复核修复：2026-12-01
> 状态：**已实施并完成首轮复核修复（4 项已确认问题与离线客户端行范围契约已修复；语料 OCR 用例受宿主机环境限制未纳入通过口径）**
> 触发审查依据：[refuter.md](../../../agent-review/m16-8-b-v1/refuter.md#L36)（[已确认 Important #8](../../../agent-review/m16-8-b-v1/refuter.md#L60)）、[reviewer.md](../../../agent-review/m16-8-b-v1/reviewer.md#L31)
> 基线契约：[KB_TOOL_CONTENT_INLINE_REPAIR_PLAN.md](../fix/KB_TOOL_CONTENT_INLINE_REPAIR_PLAN.md)、[AI_MILESTONES.md](../AI_MILESTONES.md#L928)（M16.8 B `agent-long-read-resume` 与修复记录 L1051）、[`kb_read.py`](../../../ai-service/tools/knowledge/kb_read.py)、[`KnowledgeContentServiceImpl.java`](../../../services/note/src/main/java/com/anynote/note/service/impl/KnowledgeContentServiceImpl.java)
> 范围：`ai-service/evals/scorer.py` 与 `ai-service/tests/test_evals_scorer.py`（及验收后对应文档同步）；**不改 Java 代码、OpenAPI、Agent 运行时/提示词、工具契约、评测数据集或线上配置**。

---

## 1. 结论与核心决策

提交 `afc18f34` 为了兼容真实模型在长文续读题（`agent-long-read-resume`）中「先按标题读被裁剪、后改用行号范围读尾段」或「直接用目录行号范围首读并按偏移续读」的合理行为，在 [`scorer.py`](../../../ai-service/evals/scorer.py#L355-L481) 中引入了 `_heading_to_scoped_lines` 和 `line_scoped` 放宽逻辑。但该放宽写得过宽，导致两处已确认的重要缺陷与四处关联边界漏洞：

1. **期望行号校验完全失效**：`line_scoped` 为真时把 `"start_line"`、`"end_line"` 连同 `"heading"` 一并放入 `ignored_expected`，导致用例在 `expected_resume_range` 中显式声明的行号范围永远不会被核对。
2. **标题转行号无推进也能通过**：`_heading_to_scoped_lines` 只校验字段集合、不校验行号推进，且 `offset_ok` 被 `scoped_lines` 无条件短路，模型在标题首读裁剪后仅调 `kb_read(ref=..., startLine=1, endLine=1)`（无偏移推进）也会被误判为 `resume_range_preserved=True, resume_success=True`。

本方案在**保留所有既有合法续读模式**的前提下，将 `_evaluate_resume` 重构为**结构合法性校验、目录行跨度包含校验、双轨推进校验、严格期望范围校验**四条正交规则，仅基于 `AgentRunRecord` 自身已记录的工具调用与上下文载荷完成确定性判定（不引入额外 IO 或运行时耦合）。

核心决策表：

| 编号 | 决策项 | 结论 |
|---|---|---|
| D1 | `expected_resume_range` 中的行号字段是否允许被忽略 | **永不忽略** `"start_line"` 与 `"end_line"`。仅当 `normalized_expected` 声明了 `"heading"` 且实际采用了合法行号等价读取时，`ignored_expected` 才允许包含 `"heading"` |
| D2 | 行号等价替代期望 `"heading"` 的前置校验 | 分两种情形严格把关：① 首次按标题读取再转行号（`scoped_lines`）：必须先满足 `first_args["heading"] == expected_heading`，禁止用错误标题转行号蒙混过关；② 首次即按行号读取（`initial_lines`）：若本次运行记录中存在 `kb_outline` 返回的该标题行跨度 `[h_start, h_end]`，则所读行号范围必须落在该跨度内 |
| D3 | 标题转行号的结构合法性与跨度约束 | 收紧为独立谓词 `_is_heading_to_line_range`：要求 `follow_args.get("heading") is None`（对齐 `KbReadArgs` 与 Java 端互斥契约）、`start_line` 为正整数（`>= 1` 且非 `bool`）、`end_line` 若提供必须为 `>= start_line` 的整数、其余非标题/非行范围字段相等；若 `kb_outline` 提供了首次标题的行跨度 `[h_start, h_end]`，要求 `[start_line, end_line] ⊆ [h_start, h_end]`，拦截跨章越界 |
| D4 | 标题转行号的推进判定（取消 `offset_ok` 无条件短路） | 必须满足以下两条合法推进路径之一：① **行号推进**：`start_line > base_start`（有目录跨度时 `base_start = h_start`，无目录跨度时 `base_start = 1`），且若存在已读完整行数统计 `complete_lines_read > 0` 且提供了 `end_line`，要求 `end_line >= base_start + complete_lines_read`（允许合理少量前重叠，但必须延伸到未读/被裁行）；② **同起点切片偏移续读**：`start_line == base_start` 且（若有已读行数统计与 `end_line`）`end_line >= base_start + complete_lines_read`，此时 `offset` 必须严格前进且等于 `expected_offset` |
| D5 | `followup` 候选筛选防劫持与失败调用过滤 | `truncated_reads` 仅纳入 `status == "SUCCESS"` 的 `kb_read` 调用；`followup` 筛选中，非偏移递增的标题转行号候选必须同时通过结构校验与行号推进校验（`_is_heading_to_line_range and _line_resume_advanced`），防止无进展调用（如 `startLine=1, endLine=1`）既误判通过又劫持后续真正有效的续读调用 |
| D6 | 已读行数来源与裁剪口径隔离 | 仅在 `contentTruncated=True` 时从 `visible_payload["content"]` 读取可见正文（绝不回退到未裁剪的 `raw_payload["content"]`）；源截断 `truncated=True` 时优先读 `visible_payload["content"]` 再回退 `raw_payload["content"]`。以严格满足切片可加性的 `content.count("\n")` 沿连续 `(ref, subtype, heading, next_offset)` 链累计 `complete_lines_read` |

---

## 2. 问题背景与根因分析

### 2.1 历史背景与真实模型轨迹

在 M16.8 B 真实栈评测（[AI_MILESTONES.md:928](../AI_MILESTONES.md#L928)）中，`agent-long-read-resume`（[agent_v1.jsonl:33](../../../ai-service/evals/datasets/agent_v1.jsonl#L33)）的配置为：

- `requires_resume: true`
- `expected_resume_range: {"ref": "a_long_spec", "heading": "第一章 协议细节"}`
- `runtime_overrides: {"read_max_chars": 2000}`

对应语料 `a_long_spec`（[corpus_v2.json](../../../ai-service/evals/corpus_v2.json)）的实际行号与 UTF-16 长度分布如下：

- 第 `1` 行：`# 长文协议规范`
- 第 `3`–`103` 行：`## 第一章 协议细节`（共 101 行，4933 UTF-16 code units；`read_max_chars=2000` 下约需 3 次读取；`kb_outline` 返回 `locator: {"startLine": 3, "endLine": 103}`）
- 第 `104`–`105` 行：`## 第二章 运维规范`

在 `services/note` 权威实现 [`KnowledgeMarkdownUtil.java:67-71`](../../../services/note/src/main/java/com/anynote/note/utils/KnowledgeMarkdownUtil.java#L67-L71) 中，`headingSection(body, "第一章 协议细节")` 内部就是直接调用 `lineRange(body, 3, 103)`。因此真实模型在实际运行中出现了三种合理行为：

1. **标准标题续读**：`kb_read(heading="第一章 协议细节", offset=0)` → `offset=1200` → `offset=2400`。
2. **标题读后转行号读尾段**：模型先调 `kb_outline` 获知章节落在 `3..103` 行，用 `heading` 读前两段后，第三段改用 `kb_read(startLine=85, endLine=103)`（因新切片起点在第 85 行，故 `offset` 为 0/缺省）。
3. **首读即按目录行号续读**：模型先调 `kb_outline` 获知 `3..103` 行，从第一次 `kb_read` 起就使用 `startLine=3, endLine=103, offset=0`，随后以 `startLine=3, endLine=103, offset=1200` 续读。

`afc18f34` 为放行第 2、3 种行为改写了 [`scorer.py:355-373, 443-475`](../../../ai-service/evals/scorer.py#L355-L475)，但放宽过度、引入了实质性评分漏洞。

### 2.2 缺陷与关联漏洞全量拆解

| 类别 | 位置 | 现行代码问题 | 具体错误后果 |
|---|---|---|---|
| **主缺陷 1**（[refuter.md #8](../../../agent-review/m16-8-b-v1/refuter.md#L60)） | [scorer.py:466-472](../../../ai-service/evals/scorer.py#L466-L472) | `line_scoped = scoped_lines or first_args.get("start_line") is not None or first_args.get("end_line") is not None`，随后 `ignored_expected = {"heading", "start_line", "end_line"} if line_scoped else set()` | 用例声明 `expected_resume_range={"ref": ..., "startLine": 40, "endLine": 80}` 时，模型两次都读 `startLine=1, endLine=1`（完全错误的行范围）仍判 `preserved=True, success=True` |
| **主缺陷 2**（[refuter.md #8](../../../agent-review/m16-8-b-v1/refuter.md#L60)） | [scorer.py:355-373](../../../ai-service/evals/scorer.py#L355-L373)、[450-453](../../../ai-service/evals/scorer.py#L450-L453)、[474](../../../ai-service/evals/scorer.py#L474) | `_heading_to_scoped_lines` 只要 `follow_args` 含任意 `start_line` 或 `end_line` 即返回 `True`，并直接作为 `followup` 命中条件且短路 `offset_ok = scoped_lines or ...` | 标题首读裁剪后，模型调用 `kb_read(ref=..., startLine=1, endLine=1)`（`offset` 缺省或 0，零推进）即判 `preserved=True, success=True` |
| **关联漏洞 1**（错误标题转行号逃逸） | [scorer.py:467-472](../../../ai-service/evals/scorer.py#L467-L472) | `ignored_expected` 忽略 `"heading"` 时未检查 `first_args.get("heading") == normalized_expected["heading"]` | 期望读「第一章」，模型首读「第二章」被裁剪后再转 `startLine=105, endLine=105`，即使仅将 `ignored_expected` 缩为 `{"heading"}`，仍会跳过期望标题核对并误判通过 |
| **关联漏洞 2**（违背 `kb_read` 参数互斥与合法性） | [scorer.py:364-367](../../../ai-service/evals/scorer.py#L364-L367) | 允许 `follow_args.get("heading") == first_args.get("heading")` 与行号共存；允许仅传 `end_line`（`start_line=None`）；不校验行号为正整数且 `end_line >= start_line` | 与 [`KbReadArgs._single_range`](../../../ai-service/tools/knowledge/args.py#L108-L122) 和 [`KnowledgeContentServiceImpl.select`](../../../services/note/src/main/java/com/anynote/note/service/impl/KnowledgeContentServiceImpl.java#L89-L116) 契约冲突，非法/倒置行号和无起点行范围均可混过 |
| **关联漏洞 3**（忽略已有 `kb_outline` 跨度与可见正文行数） | [scorer.py:355-475](../../../ai-service/evals/scorer.py#L355-L475) | 未读取 `record.tool_calls` 中已返回的 `kb_outline` 标题行号区间，也未统计已读可见正文的完整行数 | ① 模型从「第一章」(`[3, 103]`) 跳去读「第二章」(`[104, 105]`) 或全篇 `[1, 105]` 无法拦截；② 首读已展示 22 行，后续只读 `startLine=5, endLine=20`（全部落在已读区间、零新内容）仅靠 `start_line > 1` 仍会误判通过 |
| **关联漏洞 4**（失败调用进入 `truncated_reads` 与无进展劫持 `followup`） | [scorer.py:415-428](../../../ai-service/evals/scorer.py#L415-L428)、[443-456](../../../ai-service/evals/scorer.py#L443-L456) | `truncated_reads` 未过滤 `status == "SUCCESS"`；`followup = next(...)` 只要遇到无进展的行号调用就会提前截胡 | ① `FAILED` 的 `kb_read` 若在测试夹具中残留 `context_tool_payloads` 会被误当成待续读调用；② 模型 `r1(heading)` → `r2(startLine=1, endLine=1)` 偷看标题 → `r3(heading, offset=1200)` 真正续读时，若 `followup` 提前命中 `r2` 会误判整次续读失败 |

### 2.3 下游消费方核对（确认零破坏）

全仓检索 `_evaluate_resume`、`resume_range_preserved`、`resume_success`、`expected_resume_range`：

| 消费方 | 代码位置 | 消费接口 / 字段 | 是否受影响 |
|---|---|---|---|
| 单题评分入口 | [`scorer.py:673-682`](../../../ai-service/evals/scorer.py#L673-L682) | `_evaluate_resume(record, requires_resume, expected_resume_range)` 返回 4 元组 | **无接口变更**（签名与返回类型完全不变） |
| 汇总统计 | [`scorer.py:1011-1012`](../../../ai-service/evals/scorer.py#L1011-L1012) | 聚合 `CaseScore.resume_success` / `resume_range_preserved` | **无影响** |
| 评测运行器 | [`run_agent_eval.py:1378-1379`](../../../ai-service/evals/run_agent_eval.py#L1378-L1379) | 按用例汇总 `resumeSucceeded` / `resumeRangePreserved` | **无影响** |
| 数据集校验与用例 | [`agent_v1.jsonl:33`](../../../ai-service/evals/datasets/agent_v1.jsonl#L33)、[`test_evals_corpus_v2.py:191-192`](../../../ai-service/tests/test_evals_corpus_v2.py#L191-L192) | `expected_resume_range: {"ref": "a_long_spec", "heading": "第一章 协议细节"}` | **无影响**（无需修改数据集） |
| 既有评分器单测 | [`test_evals_scorer.py:133-266`](../../../ai-service/tests/test_evals_scorer.py#L133-L266) | 6 组断言（标准续读、标题转行号、多次裁剪、失败恢复、首读行号、丢弃范围） | **全部保持通过** |

---

## 3. 必须保持的不变式

修复后必须严格维持以下不变式：

1. **期望行号不可豁免**：`expected_resume_range` 中显式声明的 `startLine`/`start_line`、`endLine`/`end_line`（以及 `startPage`/`endPage`/`startTimeMs`/`endTimeMs`/`ref`/`subtype`）在任何情况下都必须严格校验，绝不放入 `ignored_expected`。
2. **无进展行号调用不得判成功**：标题读取裁剪后，未增加 `offset` 且未向后推进行号（例如 `startLine=1, endLine=1`，或在已知标题起止 `[h_start, h_end]` 时 `startLine == h_start` 且 `offset == 0`，或在已知可见正文已读完前 `N` 行时 `endLine < base_start + N`）的调用绝不得判定为有效续读。
3. **同起点行切片仍须精确对齐偏移**：若标题转行号时 `start_line == base_start`（切片起点与标题起点一致，例如 `heading="第一章"` 转为 `startLine=3, endLine=103`），必须通过 `follow_offset > first_offset` 且 `follow_offset == expected_offset` 证明精确续读，不允许以 `offset=0` 或错偏移蒙混。
4. **范围归属不跨章、不换题**：当 `expected_resume_range` 声明了 `"heading"` 时，首次按标题读再转行号必须先命中该期望标题；当运行记录中存在 `kb_outline` 返回的该标题行跨度 `[h_start, h_end]` 时，无论是 `initial_lines` 还是 `scoped_lines`，实际读取行号范围都必须包含于 `[h_start, h_end]` 内。
5. **与 `kb_read` 工具互斥契约一致**：同时携带 `heading` 和 `start_line`/`end_line`、缺少 `start_line`、行号非正整数（含 `bool`）或 `end_line < start_line` 的调用均不视为合法行号续读。
6. **兼容合理重叠与无目录/无正文测试夹具**：模型在标题转行号时为避免行内截断而保留少量前序重叠行（如已读至第 25 行，续读 `startLine=20, endLine=103`）只要 `start_line > base_start` 且 `end_line >= min_unread_line` 且不越出 `[h_start, h_end]` 仍应放行；无 `kb_outline` 且无 `content` 的极简单测夹具仍能按 `start_line > 1` 正常工作。
7. **裁剪口径严格隔离**：当 `contentTruncated=True` 时，计算已读完整行数只读取 `visible_payload["content"]`，绝不混用未预览裁剪的 `raw_payload["content"]`。

---

## 4. 判定流程与判定矩阵

### 4.1 `_evaluate_resume` 判定流转

```mermaid
flowchart TD
    A["输入: record, requires_resume, expected_range"] --> B["扫描 SUCCESS 的 kb_outline\n构建 heading_spans[(ref, title)] = (h_start, h_end)"]
    B --> C["扫描 kb_read 调用\n区分 raw_payload 与 visible_payload"]
    C --> D["筛选 status==SUCCESS 的截断读取 truncated_reads\n沿 (ref, subtype, heading, next_offset) 链累计 complete_lines_read"]
    D --> E{"truncated_reads 为空?"}
    E -->|是| F["按 requires_resume 返回\n(False, False, None, None) 或 (True, False, False, False)"]
    E -->|否| G["逐条遍历 truncated_reads:\n(trunc_idx, first_args, expected_offset, complete_lines_read)"]
    G --> H["在后续 SUCCESS 同 ref 调用中寻找首个 followup:\n1) follow_offset > first_offset\nOR 2) _is_heading_to_line_range 且 _line_resume_advanced"]
    H --> I{"找到 followup?"}
    I -->|否| J["all_preserved = False\nall_succeeded = False"]
    I -->|是| K["attempted = True\n计算 scoped_lines = _is_heading_to_line_range(...)"]
    K --> L["same_subtype & same_range\n(scoped_lines 或全 RANGE_FIELDS 相等)"]
    L --> M["expected_ok:\n永不忽略 start_line/end_line\n仅合法替代期望 heading 时忽略 heading"]
    M --> N["offset_ok:\n1) 非 scoped_lines -> 精确匹配 expected_offset\n2) scoped_lines 且 line_advanced -> True\n3) scoped_lines 且同起点切片 -> 精确匹配 expected_offset 且覆盖未读行"]
    N --> O["汇总 all_preserved & all_succeeded"]
```

### 4.2 核心场景判定矩阵

| # | `expected_resume_range` | 已有 `kb_outline` 跨度 | 截断首读（含可见行数） | 后续 `kb_read` | `attempted` | `preserved` | `success` | 判定依据 |
|---|---|---|---|---|---|---|---|---|
| 1 | `{ref, heading: "第一章"}` | 无 | `heading="第一章", offset=0` (next=1200) | `heading="第一章", offset=1200` | `True` | `True` | `True` | 标准标题 + 精确偏移续读 |
| 2 | `{ref, startLine: 40, endLine: 80}` | 无 | `startLine=1, endLine=1, offset=0` (next=10) | `startLine=1, endLine=1, offset=10` | `True` | **`False`** | **`False`** | **修复主缺陷 1**：`start_line`/`end_line` 不再被忽略 |
| 3 | `{ref, startLine: 40, endLine: 80}` | 无 | `startLine=40, endLine=80, offset=0` (next=1200) | `startLine=40, endLine=80, offset=1200` | `True` | `True` | `True` | 行号范围精确命中且偏移正确 |
| 4 | `{ref, startLine: 40, endLine: 80}` | 无 | `heading="第一章", offset=0` (next=1200) | `startLine=10, endLine=30, offset=0` | `True` | **`False`** | **`False`** | **修复主缺陷 1**：标题转行号也不能跳过期望 `start_line`/`end_line` |
| 5 | `{ref, heading: "第一章"}` | 无 | `heading="第一章", offset=0` (next=1200) | `startLine=1, endLine=1` (`offset=0`) | **`False`** | **`False`** | **`False`** | **修复主缺陷 2**：`start_line=1` 无推进，不匹配 `followup` |
| 6 | `{ref, heading: "第一章"}` | 无 | `heading="第一章", offset=0` (next=1200) | `r2(startLine=1, endLine=1)` 后接 `r3(heading="第一章", offset=1200)` | `True` | `True` | `True` | **修复关联漏洞 4**：无进展 `r2` 不劫持真正续读 `r3` |
| 7 | `{ref, heading: "第一章"}` | `[3, 103]` | `heading="第一章", offset=0` (next=1200) | `startLine=3, endLine=103` (`offset=0`) | **`False`** | **`False`** | **`False`** | `start_line == h_start` 且 `offset=0`，零推进 |
| 8 | `{ref, heading: "第一章"}` | `[3, 103]` | `heading="第一章", offset=0` (next=1200) | `startLine=3, endLine=103, offset=1200` | `True` | `True` | `True` | 同起点切片 + 精确 `expected_offset` |
| 9 | `{ref, heading: "第一章"}` | `[3, 103]` | `heading="第一章", offset=0` (next=1200) | `startLine=3, endLine=103, offset=500` | `True` | `True` | **`False`** | 同起点切片但偏移错误（`500 != 1200`） |
| 10 | `{ref, heading: "第一章"}` | `[3, 103]` | `heading="第一章", offset=0` (next=1200, 22 行) | `startLine=5, endLine=20` (`offset=0`) | **`False`** | **`False`** | **`False`** | **修复关联漏洞 3**：`end_line=20 < 3+22(25)`，全在已读区间 |
| 11 | `{ref, heading: "第一章"}` | `[3, 103]` | `heading="第一章", offset=0` (next=1200, 22 行) | `startLine=20, endLine=103` (`offset=0`) | `True` | `True` | `True` | 允许少量重叠，`start_line>3` 且 `end_line>=25` 且 `<=103` |
| 12 | `{ref, heading: "第一章"}` | `[3, 103]` | `heading="第一章", offset=0` (next=1200) | `startLine=104, endLine=105` (`offset=0`) | **`False`** | **`False`** | **`False`** | **修复关联漏洞 3**：跨出「第一章」`[3, 103]` 进入第二章 |
| 13 | `{ref, heading: "第一章"}` | 无 | `heading="第二章", offset=0` (next=1200) | `startLine=105, endLine=105` (`offset=0`) | `True` | **`False`** | **`False`** | **修复关联漏洞 1**：`first_args["heading"]` 不等于期望标题 |
| 14 | `{ref, heading: "第一章"}` | `[3, 103]` | `startLine=104, endLine=105, offset=0` (next=50) | `startLine=104, endLine=105, offset=50` | `True` | **`False`** | **`False`** | **修复关联漏洞 3**：`initial_lines` 落在第二章，不在 `[3, 103]` 内 |
| 15 | `{ref, heading: "第一章"}` | 无 | `startLine=3, endLine=103, offset=0` (next=1200) | `startLine=3, endLine=103, offset=1200` | `True` | `True` | `True` | 兼容无 `kb_outline` 的 `initial_lines` 既有单测 |
| 16 | `{ref, heading: "第一章"}` | 无 | `heading="第一章", offset=0` (next=1200) | `heading="第一章", startLine=10, endLine=30` | **`False`** | **`False`** | **`False`** | **修复关联漏洞 2**：`heading` 与行号互斥 |
| 17 | `{ref, heading: "第一章"}` | 无 | `heading="第一章", offset=0` (next=1200) | `endLine=30`（缺 `startLine`）或 `startLine=30, endLine=10` | **`False`** | **`False`** | **`False`** | **修复关联漏洞 2**：行号范围无效 |
| 18 | `{ref, heading: "第一章"}` | 无 | `r1(offset=0, 22行)` → `r2(offset=1200, 22行)` | `r3(startLine=2, endLine=10)` (`offset=0`) | **`False`** | **`False`** | **`False`** | **修复关联漏洞 3**：链式累计已读 44 行，`end_line=10 < 1+44` |

---

## 5. 详细设计（`ai-service/evals/scorer.py`）

### 5.1 新增基础校验与解析辅助函数

在 [`scorer.py`](../../../ai-service/evals/scorer.py#L355) 附近替换原 `_heading_to_scoped_lines`，新增以下纯函数（全部带完整类型注解和中文 docstring，无副作用）：

#### 1. 安全整数与行号范围提取

```python
def _parse_json_object(raw: Any) -> dict[str, Any]:
    """将工具结果解析为字典；非 JSON 或非对象时返回空字典。"""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            return {}
    return {}


def _is_positive_int(value: Any) -> bool:
    """判断值是否为大于等于 1 的整数（排除布尔值）。"""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _non_negative_int(value: Any) -> int:
    """将偏移量安全规整为非负整数；缺失或非法时回落为 0。"""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return 0


def _extract_line_range(args: dict[str, Any]) -> tuple[int, int | None] | None:
    """提取并校验合法的行号范围 (start_line, end_line)。

    :param args: 归整后的工具参数
    :return: 合法行号元组；未提供有效起始行或结束行小于起始行时返回 None
    """
    start_line = args.get("start_line")
    end_line = args.get("end_line")
    if not _is_positive_int(start_line):
        return None
    if end_line is not None and (not _is_positive_int(end_line) or end_line < start_line):
        return None
    return start_line, end_line


def _line_range_within_span(line_range: tuple[int, int | None], span: tuple[int, int]) -> bool:
    """判断行号范围是否完全落在目标标题行跨度 [h_start, h_end] 内。"""
    start_line, end_line = line_range
    h_start, h_end = span
    return h_start <= start_line <= h_end and (end_line is None or end_line <= h_end)
```

> **细节说明**：Python 中 `isinstance(True, int)` 为 `True`，`_is_positive_int` 与 `_non_negative_int` 显式排除 `bool`，避免 `startLine=True` 被误当作第 `1` 行。

#### 2. 从 `kb_outline` 提取标题行跨度

对照 [`KnowledgeOutlineServiceImpl.java:146-154`](../../../services/note/src/main/java/com/anynote/note/service/impl/KnowledgeOutlineServiceImpl.java#L146-L154) 与 [`kb_outline.py:181-192`](../../../ai-service/tools/knowledge/kb_outline.py#L181-L192)，`kb_outline` 对单篇 Markdown 笔记返回的每个标题节点结构为：

```json
{
  "ref": "note:110",
  "entityType": "heading",
  "title": "第一章 协议细节",
  "locator": {"startLine": 3, "endLine": 103}
}
```

解析实现：

```python
def _extract_heading_spans(tool_calls: list[dict[str, Any]]) -> dict[tuple[str, str], tuple[int, int]]:
    """从成功的 kb_outline 工具结果中提取 (ref, heading) -> (start_line, end_line) 映射。

    与服务端 KnowledgeMarkdownUtil.headingSection 保持一致：同文档同名标题取首次出现。
    """
    spans: dict[tuple[str, str], tuple[int, int]] = {}
    for call in tool_calls:
        if call.get("name") != "kb_outline":
            continue
        if str(call.get("status") or "SUCCESS") != "SUCCESS":
            continue
        payload = _parse_json_object(call.get("result"))
        default_ref = str(payload.get("ref") or _canonical_args(call.get("arguments")).get("ref") or "")
        nodes = payload.get("nodes")
        if not isinstance(nodes, list):
            continue
        for node in nodes:
            if not isinstance(node, dict):
                continue
            if node.get("entityType") not in (None, "heading"):
                continue
            ref = str(node.get("ref") or default_ref)
            title = node.get("title")
            locator = node.get("locator")
            if not ref or not isinstance(title, str) or not title or not isinstance(locator, dict):
                continue
            start_line = locator.get("startLine") if "startLine" in locator else locator.get("start_line")
            end_line = locator.get("endLine") if "endLine" in locator else locator.get("end_line")
            if _is_positive_int(start_line) and _is_positive_int(end_line) and end_line >= start_line:
                spans.setdefault((ref, title), (start_line, end_line))
    return spans
```

> **为何解析 `call.get("result")`**：[`extract_run_record`](../../../ai-service/evals/run_agent_eval.py#L1123-L1138) 从 `trace.action` 收集完整的 `result`（未受 `ContextBuilder` 预览截断），且不要求 `kb_outline` 一定发生在首读之前（即使模型首读裁剪后再调 `kb_outline` 查行号，同样能拿到准确跨度）。

#### 3. 标题转行号的结构校验与行号推进校验

```python
def _is_heading_to_line_range(
    first_args: dict[str, Any],
    follow_args: dict[str, Any],
    heading_span: tuple[int, int] | None = None,
) -> bool:
    """判断后续读取是否为结构合法且不越界的标题转行号范围调用。

    :param first_args: 发生裁剪时的读取参数
    :param follow_args: 后续续读参数
    :param heading_span: 可选的首次标题目录行跨度 (h_start, h_end)
    :return: 是否满足标题转行号的结构与跨度约束
    """
    first_heading = first_args.get("heading")
    if not isinstance(first_heading, str) or not first_heading.strip():
        return False
    if follow_args.get("heading") is not None:
        return False
    line_range = _extract_line_range(follow_args)
    if line_range is None:
        return False
    ignored = {"heading", "start_line", "end_line"}
    if not all(
        follow_args.get(field) == first_args.get(field)
        for field in RANGE_FIELDS
        if field not in ignored
    ):
        return False
    if heading_span is not None and not _line_range_within_span(line_range, heading_span):
        return False
    return True


def _line_resume_advanced(
    follow_args: dict[str, Any],
    heading_span: tuple[int, int] | None,
    complete_lines_read: int,
) -> bool:
    """判断标题转行号续读是否在行号维度上真正向前推进。

    :param follow_args: 后续续读参数
    :param heading_span: 可选的首次标题目录行跨度 (h_start, h_end)
    :param complete_lines_read: 截至本次裁剪点已展示的完整行数下界
    :return: 是否具备有效行号推进
    """
    line_range = _extract_line_range(follow_args)
    if line_range is None:
        return False
    start_line, end_line = line_range
    base_start = heading_span[0] if heading_span is not None else 1
    if start_line <= base_start:
        return False
    if complete_lines_read > 0 and end_line is not None:
        min_unread_line = base_start + complete_lines_read
        if end_line < min_unread_line:
            return False
    return True
```

> **边界证明（无 off-by-one）**：
> 设标题起于 `h_start = 3`（第 3 行 `## 第一章\n`，第 4 行 `aaa\n`，第 5 行 `bbb\n`）：
> - 若首读在 `"## 第一章\naaa\n"` 后截断：`count("\n") = 2`，已完整读取第 3–4 行，首个未读行是 `3 + 2 = 5`；后续读 `startLine=5, endLine=5` 满足 `5 > 3` 且 `5 >= 5`（放行），而 `startLine=4, endLine=4` 因 `4 < 5` 被拒。
> - 若首读在第 5 行中间 `"## 第一章\naaa\nbb"` 截断：`count("\n") = 2`，第 5 行未读完，首个待补全行仍是 `3 + 2 = 5`；后续读 `startLine=4, endLine=5`（重叠 1 行并补全第 5 行）放行，而 `startLine=3, endLine=4` 或 `startLine=4, endLine=4` 被拒。
> - 跨多次连续 `offset` 续读时，`s[:a].count("\n") + s[a:b].count("\n") == s[:b].count("\n")` 恒成立（不论是 LF 还是 CRLF，即使裁剪点恰好切在 `\r` 和 `\n` 之间也不会重复计数）。

### 5.2 `_evaluate_resume` 主逻辑改造

改造要点对照 [`scorer.py:376-481`](../../../ai-service/evals/scorer.py#L376-L481)：

1. **提取目录跨度与分离 `raw_payload` / `visible_payload`**：
   - 调用 `heading_spans = _extract_heading_spans(record.tool_calls)`。
   - 在构造 `read_calls` 时同时保留 `(index, call, args, raw_payload, visible_payload)`（注意 `visible_payload` 若在 `payload_by_call_id` 中不存在则为 `None`，与 `raw_payload` 明确区分）。
2. **构建 `truncated_reads` 并累计 `complete_lines_read`**：
   ```python
   truncated_reads: list[tuple[int, dict[str, Any], int | None, int]] = []
   heading_chain_lines: dict[tuple[str, Any, str, int], int] = {}
   for idx, call, args, raw_payload, visible_payload in read_calls:
       if str(call.get("status") or "SUCCESS") != "SUCCESS":
           continue
       merged_payload = {**raw_payload, **(visible_payload or {})}
       content_truncated = merged_payload.get("contentTruncated") is True
       source_truncated = merged_payload.get("truncated") is True
       if not content_truncated and not source_truncated:
           continue
       expected_offset = (
           merged_payload.get("contentNextOffset")
           if content_truncated and isinstance(merged_payload.get("contentNextOffset"), int) and not isinstance(merged_payload.get("contentNextOffset"), bool)
           else merged_payload.get("nextOffset")
           if isinstance(merged_payload.get("nextOffset"), int) and not isinstance(merged_payload.get("nextOffset"), bool)
           else None
       )
       if content_truncated:
           visible_content = (
               visible_payload.get("content")
               if visible_payload is not None and isinstance(visible_payload.get("content"), str)
               else None
           )
       else:
           candidate_content = (
               visible_payload.get("content")
               if visible_payload is not None and isinstance(visible_payload.get("content"), str)
               else raw_payload.get("content")
           )
           visible_content = candidate_content if isinstance(candidate_content, str) else None

       complete_lines_read = 0
       first_heading = args.get("heading")
       if isinstance(first_heading, str) and first_heading.strip():
           first_offset = _non_negative_int(args.get("offset"))
           ref_key = str(args.get("ref") or "")
           subtype_key = args.get("subtype")
           prior_lines = (
               0
               if first_offset == 0
               else heading_chain_lines.get((ref_key, subtype_key, first_heading, first_offset), 0)
           )
           delta_lines = visible_content.count("\n") if visible_content is not None else 0
           complete_lines_read = prior_lines + delta_lines
           if expected_offset is not None and complete_lines_read > 0:
               chain_key = (ref_key, subtype_key, first_heading, expected_offset)
               heading_chain_lines[chain_key] = max(heading_chain_lines.get(chain_key, 0), complete_lines_read)

       truncated_reads.append((idx, args, expected_offset, complete_lines_read))
   ```
3. **`followup` 候选匹配、范围校验与偏移校验**：
   首次读取携带 `start_line`/`end_line` 时，必须先通过 `_extract_line_range` 且不得同时携带 `heading`；非法首次行号调用直接判失败，不能由后续同范围偏移递增绕过不变式 5。
   ```python
   for trunc_idx, first_args, expected_offset, complete_lines_read in truncated_reads:
       first_offset = _non_negative_int(first_args.get("offset"))
       ref_str = str(first_args.get("ref") or "")
       first_heading = first_args.get("heading")
       first_heading_span = (
           heading_spans.get((ref_str, first_heading))
           if isinstance(first_heading, str) and first_heading.strip()
           else None
       )
       first_line_range = _extract_line_range(first_args)
       has_line_arguments = first_args.get("start_line") is not None or first_args.get("end_line") is not None
       if has_line_arguments and (first_args.get("heading") is not None or first_line_range is None):
           all_preserved = False
           all_succeeded = False
           continue
       followup = next(
           (
               (call, args)
               for later_idx, call, args, _raw, _visible in read_calls
               if later_idx > trunc_idx
               and str(call.get("status") or "SUCCESS") == "SUCCESS"
               and args.get("ref") == first_args.get("ref")
               and (
                   _non_negative_int(args.get("offset")) > first_offset
                   or (
                       _is_heading_to_line_range(first_args, args, first_heading_span)
                       and _line_resume_advanced(args, first_heading_span, complete_lines_read)
                   )
               )
           ),
           None,
       )
       if followup is None:
           all_preserved = False
           all_succeeded = False
           continue

       attempted = True
       follow_call, follow_args = followup
       same_subtype = follow_args.get("subtype") == first_args.get("subtype")
       scoped_lines = _is_heading_to_line_range(first_args, follow_args, first_heading_span)
       same_range = scoped_lines or all(follow_args.get(field) == first_args.get(field) for field in RANGE_FIELDS)

       expected_heading = normalized_expected.get("heading")
       expected_heading_span = (
           heading_spans.get((ref_str, str(expected_heading)))
           if expected_heading is not None
           else None
       )
       follow_line_range = _extract_line_range(follow_args)
       line_substituted_heading = False
       if expected_heading is not None and follow_line_range is not None:
           if scoped_lines:
               line_substituted_heading = first_args.get("heading") == expected_heading
           elif first_args.get("heading") is None and first_line_range is not None:
               line_substituted_heading = (
                   expected_heading_span is None
                   or _line_range_within_span(follow_line_range, expected_heading_span)
               )
       ignored_expected = {"heading"} if line_substituted_heading else set()
       expected_ok = all(
           follow_args.get(key) == value
           for key, value in normalized_expected.items()
           if value is not None and key not in ignored_expected
       )
       preserved = same_subtype and same_range and expected_ok

       follow_offset = _non_negative_int(follow_args.get("offset"))
       base_start = first_heading_span[0] if first_heading_span is not None else 1
       line_advanced = scoped_lines and _line_resume_advanced(
           follow_args, first_heading_span, complete_lines_read
       )
       same_start_offset_ok = (
           scoped_lines
           and follow_line_range is not None
           and follow_line_range[0] == base_start
           and (
               complete_lines_read == 0
               or follow_line_range[1] is None
               or follow_line_range[1] >= base_start + complete_lines_read
           )
           and (expected_offset is None or follow_offset == expected_offset)
       )
       offset_ok = (
           line_advanced
           or same_start_offset_ok
           or (not scoped_lines and (expected_offset is None or follow_offset == expected_offset))
       )
       status_ok = str(follow_call.get("status") or "SUCCESS") == "SUCCESS"
       if not preserved:
           all_preserved = False
       if not (preserved and offset_ok and status_ok):
           all_succeeded = False
   ```

> **关于旧函数名 `_heading_to_scoped_lines`**：全仓检索确认仅有 `scorer.py` 内部定义和调用，无任何外部或测试直接导入该函数（见 §2.3）。直接替换为职责清晰的两个内部函数 `_is_heading_to_line_range` 和 `_line_resume_advanced`，无需保留废弃别名。

---

## 6. 测试与验证计划

### 6.1 既有单测兼容性核对

[`test_evals_scorer.py:133-266`](../../../ai-service/tests/test_evals_scorer.py#L133-L266) 中的 6 组既有断言全部应继续通过：

1. `good_record`（`heading` 续读 + `contentNextOffset=1200`）→ `triggered=True, attempted=True, preserved=True, success=True`。
2. `line_range`（`heading` → `startLine=10, endLine=30, offset=1200`，无目录无正文）→ `start_line=10 > 1`，`preserved=True, success=True`。
3. `multi_truncated`（`r1` → `r2` → `r3(startLine=85, endLine=103)`）→ `start_line=85 > 1`，`preserved=True, success=True`。
4. `with_failed_middle_call`（`r2` 为 `FAILED` 被跳过，`r1` → `r3(startLine=85, endLine=103)`）→ `preserved=True, success=True`。
5. `initial_lines`（`r1(startLine=3, endLine=103)` → `r2(startLine=3, endLine=103, offset=1200)`）→ `preserved=True, success=True`。
6. `dropped_range`（`r1(heading)` → `r2(offset=2000)` 无范围）→ `attempted=True, preserved=False, success=False`。

### 6.2 必须新增的回归用例（TDD：先写失败用例复现，再改实现）

在 `ai-service/tests/test_evals_scorer.py` 中新增独立测试函数，覆盖以下全部路径：

| 序号 | 用例场景 | 对应缺陷 / 不变式 | 关键断言 |
|---|---|---|---|
| 1 | `expected_resume_range` 显式声明 `{startLine: 40, endLine: 80}`，模型两次均读 `startLine=1, endLine=1`（原 Refuter #8 复现 1） | 主缺陷 1 / 不变式 1 | `resume_attempted is True`、`resume_range_preserved is False`、`resume_success is False` |
| 2 | `expected_resume_range` 显式声明 `{startLine: 40, endLine: 80}`，模型正确读取 `startLine=40, endLine=80` 并按 `offset` 续读 | 不变式 1 | `resume_range_preserved is True`、`resume_success is True` |
| 3 | `expected_resume_range` 显式声明 `{startLine: 40, endLine: 80}`，模型首读 `heading` 后转 `startLine=10, endLine=30` | 主缺陷 1 / 不变式 1 | `resume_range_preserved is False`、`resume_success is False` |
| 4 | 标题首读裁剪后，后续仅调用 `startLine=1, endLine=1`（`offset` 缺省或 0，原 Refuter #8 复现 2） | 主缺陷 2 / 不变式 2 | `resume_attempted is False`、`resume_range_preserved is False`、`resume_success is False` |
| 5 | 标题首读裁剪后，先插一次 `startLine=1, endLine=1`（无推进），再按 `heading + offset=1200` 真正续读 | 关联漏洞 4 / D5 | `resume_attempted is True`、`resume_range_preserved is True`、`resume_success is True` |
| 6 | 有 `kb_outline`（第一章 `[3, 103]`）：标题首读裁剪后转 `startLine=3, endLine=103`（`offset=0`） | 不变式 2、3 | `resume_attempted is False`、`resume_range_preserved is False`、`resume_success is False` |
| 7 | 有 `kb_outline`（第一章 `[3, 103]`）：标题首读裁剪后转 `startLine=3, endLine=103, offset=1200`（精确偏移）与 `offset=500`（错偏移） | 不变式 3 | 精确偏移：`preserved=True, success=True`；错偏移：`attempted=True, preserved=True, success=False` |
| 8 | 有 `kb_outline`（第一章 `[3, 103]`）与 22 行可见正文：后续读 `startLine=5, endLine=20`（全在已读区间）vs `startLine=20, endLine=103`（合理重叠并推进） | 关联漏洞 3 / 不变式 2、6 | `5..20`：`preserved=False, success=False`；`20..103`：`preserved=True, success=True` |
| 9 | 多次连续标题裁剪（`r1` 22 行 + `r2` 22 行）无目录跨度：后续读 `startLine=2, endLine=10` 或 `endLine=30`（均落后于累计已读 44 行） | 关联漏洞 3 / D6 | `resume_range_preserved is False`、`resume_success is False`；`endLine=30` 用于区分累计与仅单次计数 |
| 10 | 有 `kb_outline`（第一章 `[3, 103]`）：① 标题转行号越界读 `startLine=104, endLine=105`；② `initial_lines` 直接读 `startLine=104, endLine=105` 续读 | 关联漏洞 3 / 不变式 4 | 两种均 `resume_range_preserved is False`、`resume_success is False` |
| 11 | `expected_resume_range` 期望「第一章」，模型首读「第二章」被裁剪后转 `startLine=105, endLine=105` | 关联漏洞 1 / 不变式 4 | `resume_range_preserved is False`、`resume_success is False` |
| 12 | 非法/互斥行号参数：同时传 `heading` 与 `startLine`、只传 `endLine` 缺 `startLine`、`startLine=30, endLine=10`、`startLine=True` | 关联漏洞 2 / 不变式 5 | 均 `resume_range_preserved is False`、`resume_success is False` |
| 13 | `contentTruncated=True` 但 `visible_payload` 仅含 5 行、而 `raw_payload` 含 50 行：后续读 `startLine=8, endLine=20` | D6 / 不变式 7 | 仅以可见 5 行为准（`min_unread_line=6 <= 20`），`preserved=True, success=True` |
| 14 | 首次即行号读取使用非法范围（倒置、布尔、零、缺起点或标题与行号共存），后续同范围偏移递增 | 不变式 5 | `resume_attempted is False`、`resume_range_preserved is False`、`resume_success is False`；期望范围与非法范围相同也不放行 |

### 6.3 验证门禁命令

在 `ai-service/` 目录执行：

```bash
# 1. 先在旧实现上验证 §6.2 新增回归用例全部复现失败（TDD 红灯）
python -m pytest tests/test_evals_scorer.py -q

# 2. 修改 scorer.py 后跑全量评测相关测试模块
python -m pytest tests/test_evals_scorer.py tests/test_evals_agent_runner.py tests/test_evals_corpus_v2.py tests/test_evals_scripted_provider.py -q

# 3. 静态检查与空白检查
ruff check --select F,E9 --isolated evals/scorer.py tests/test_evals_scorer.py
git diff --check
```

---

## 7. 实施顺序与影响文件清单

### 阶段 1：编写复现回归测试（红灯）
- 在 `ai-service/tests/test_evals_scorer.py` 中补充 §6.2 的回归测试，运行确认新用例在当前 `scorer.py` 上准确复现两项主缺陷与四项关联漏洞。

### 阶段 2：修复 `ai-service/evals/scorer.py`（绿灯）
- 移除旧 `_heading_to_scoped_lines`，按 §5.1 实现纯辅助函数：`_parse_json_object`、`_is_positive_int`、`_non_negative_int`、`_extract_line_range`、`_line_range_within_span`、`_extract_heading_spans`、`_is_heading_to_line_range`、`_line_resume_advanced`。
- 按 §5.2 改造 `_evaluate_resume`：过滤非 `SUCCESS` 的截断读取、严格隔离 `contentTruncated` 可见正文并链式累计 `complete_lines_read`、收紧 `followup` 候选筛选、`ignored_expected` 永不忽略 `start_line`/`end_line`、双轨校验 `offset_ok`。
- 跑通 §6.3 全部验证门禁。

### 阶段 3：文档同步（实施验收后）
- 更新 `docs/ai-refactor/AI_MILESTONES.md`（追加本批修复与验证记录）。
- 更新 `CLAUDE.md`（若需在导航中登记本方案及实施状态）。
- 新增逐文件清单 `docs/changelist/2026-12-01-resume-scorer-repair.md`（若与其他剩余复核项合并提交，则归入统一 changelist）。

**明确不在本次改动范围**：
- `services/**`（Java 代码与 OpenAPI baseline）
- `ai-service/agents/**`、`ai-service/harness/**`、`ai-service/tools/**`
- `ai-service/evals/datasets/**`、`ai-service/evals/corpus_v2.json`、`ai-service/evals/run_agent_eval.py`
- `refuter.md` 中的其他未修项（`response.py` 注入兜底、`run_agent_eval.py` 暂停中断恢复、Nit 及 Pre-existing 项）——应单独或在各自方案中处理，避免混改。

---

## 8. 完成标准

只有同时满足以下全部条件，本次修复才算完成：

- [x] §6.2 新增回归用例在改实现前已确认先失败复现，改实现后全部通过。
- [x] `ignored_expected` 永不包含 `"start_line"` 或 `"end_line"`；`expected_resume_range` 中声明的行号范围在所有路径下均严格生效。
- [x] 标题首读裁剪后，无偏移推进且无有效行号推进的调用（含 `startLine=1, endLine=1`、同起点 `offset=0`、全落已读区间的行号调用）均被拦截，且不会劫持后续真正有效的续读。
- [x] 当运行记录包含 `kb_outline` 标题行跨度时，跨章读取、越界读取与错标题转行号均判 `resume_range_preserved=False, resume_success=False`。
- [ ] `test_evals_scorer.py` 既有 6 组断言与全部评测单测模块均通过，`ruff` 与 `git diff --check` 无告警。
- [x] 实施后按仓库规范同步文档与审计清单。

> 验证说明：评分器 **77 passed**；四个受影响评测模块在排除语料真实 OCR 用例后 **114 passed**。未排除时唯一失败为 `test_corpus_v2_pdfs_are_valid_and_recognized_by_real_rapidocr_and_renderer`，该用例直接调用 `extract_pdf_sections_sync(...)` 并使用默认 `max_memory_mb=512`，在宿主机 Linux 环境分别出现 OpenBLAS 内存分配超时与 `OcrEngineError`；它不导入或调用本批修改的评分器，未按范围外问题顺手修改。`ruff` 与 `git diff --check` 通过。

---

## 9. 风险、取舍与明确不采用的方案

### 9.1 风险与取舍

| 风险 / 取舍 | 说明与应对 |
|---|---|
| 标题转行号时允许前序行少量重叠（仅要求 `start_line > base_start` 且 `end_line >= min_unread_line`） | 有意取舍。真实 LLM 无法在无行号标尺的正文中逐字符反推精确行号，通常会回退 3–5 行以防漏掉截断行内容；只要确实越过章节起点、停留在章节跨度内、且终点延伸至未读行，即为有效续读。若模型回退过多导致续读再次被裁剪，该次续读本身会再次进入 `truncated_reads`，自然受到下一轮续读约束 |
| 无 `kb_outline` 且无 `content` 时退化为仅校验 `start_line > 1` | 有意取舍。在真实运行中，`trace.action` 与 `trace.context` 始终携带 `content`（且模型想要可靠切到章节行号几乎必定先调 `kb_outline`），因此真实栈下几乎总能触发强校验；极简离线单测夹具省略这两个字段时，退化为 `start_line > 1` 既拦住 `startLine=1, endLine=1` 又不破坏现有夹具 |
| `initial_lines` 在无 `kb_outline` 时无法核对行号是否对应期望 `heading` | 有意取舍。不为此引入读取语料文件或调用后端解析 Markdown 的外部依赖，保持评分器纯函数属性；一旦运行轨迹中包含 `kb_outline`（真实模型获取行号的唯一正规来源），即刻启用 `[h_start, h_end]` 包含校验 |

### 9.2 明确不采用的方案

1. **直接回退 `afc18f34`、彻底禁止标题转行号续读**：
   - 会重新制造 M16.8 B 实测暴露的假阴性（[AI_MILESTONES.md:928](../AI_MILESTONES.md#L928)：真实模型已用 `kb_outline` 查出 `3..103` 行并在最后一段用 `startLine=85, endLine=103` 完整读完答对），且会破坏 `test_evals_scorer.py` 的既有用例。
2. **硬要求 `start_line >= base_start + complete_lines_read`（完全禁止行重叠）**：
   - 真实模型在文本裁剪于行中间时，为保真往往会多往前包 1–5 行（例如截断在第 25 行中间，模型传 `startLine=22, endLine=103`）；一刀切禁止重叠会把最稳健的真实模型行为误判为失败。
3. **让评分器直接读取 `corpus_v2.json` 或查询数据库获取文档全文与标题行号**：
   - 破坏 `score_case` / `_evaluate_resume` 只依赖 `(case, record)` 的纯函数边界，且对真实栈动态文档或在线自定义数据集不可用；复用 `record` 中已有的 `kb_outline` 与 `kb_read` 载荷即可覆盖真实场景且零外部依赖。

---

## 10. 首轮复核修复记录（2026-12-01）

针对提交 `381cf279` 的独立复核结论（[refuter.md](../../../agent-review/resume-scorer-repair/refuter.md)），按用户确认范围修复全部 4 项 `[CONFIRMED]` 问题并同步对齐离线评测客户端；`[Pre-existing]` 的 `LLMJudgeScorer` 提示词注入项未触及，保持原样：

1. **防无进展行号调用与跨章节调用抢占 `followup`**（`_select_resume_followup`）：改为二阶段候选筛选——优先匹配同一切片（同 `subtype` 与 `RANGE_FIELDS` 且 `offset > first_offset`）或合法推进的标题转行号调用（`_line_resume_advanced`，或同起点且覆盖未读行的 `_is_same_start_line_slice` 且 `offset > first_offset`）；仅当后续完全不存在上述有效候选时，才回落匹配非“标题转行号无进展调用”的 `offset > first_offset` 调用以保留 `dropped_range` 语义。
2. **与 `KbReadArgs` 运行时一致的数字字符串归一化**（`_parse_non_negative_int`、`_parse_positive_int`、`_canonical_args`、`_normalize_read_args`）：`offset` 及数值范围字段（`start_line`/`end_line`/`start_page`/`end_page`/`start_time_ms`/`end_time_ms`）统一接受纯非负/正整数字符串（如 `"1200"`、`"85"`，允许首尾空白与 `+`），并在参数省略 `offset` 时回落读取成功结果的 `locator.offset`；仍严格拒绝布尔值、浮点数、负数与非纯数字字符串。
3. **目录分页连续首页前缀与最小起始行绑定**（`_outline_page_range`、`_extract_heading_spans`）：结合 `kb_outline` 的 `pageNum`/`pageSize`（缺省按第 1 页兼容旧夹具）合并从下标 `0` 起的连续已观测前缀区间；仅对前缀内节点按 `(ref, title)` 取最小 `start_line`（对齐 `KnowledgeMarkdownUtil.headingSection`），跳过前页的后页节点不再错绑。
4. **强制闭区间行号范围并同步离线客户端契约**（`_extract_line_range`、`_line_range_within_span`、`OfflineKnowledgeClient.content`）：评分器不再放行 `end_line is None`；离线替身 `OfflineKnowledgeClient.content` 对齐 `KnowledgeContentServiceImpl.java:107-116`，缺少 `startLine`/`endLine` 任一端、与 `heading` 混用、非正整数、倒置或越界时抛出 `InternalServiceError("anynote-note", "正文读取范围不合法", "A0160")`。

> 验证结果：TDD 阶段 26 条新增/收紧断言先复现失败（26 failed / 108 passed）；修复后宿主机 Python 3.12.14 运行 `test_evals_scorer.py`（119 passed）、`test_evals_agent_runner.py`（27 passed）、`test_knowledge_tools.py`（44 passed），四个受影响评测模块排除语料真实 OCR 用例后 **166 passed / 1 deselected**；`ruff check --select F,E9 --isolated` 对 `scorer.py`、`test_evals_scorer.py`、`test_evals_agent_runner.py` 通过（`run_agent_eval.py:60` 存在既有的未改动 `F401 utf16_length` 未使用导入，按范围未顺手改）；`git diff --check` 通过。逐文件清单见 [`2026-12-01-resume-scorer-review-fixes.md`](../../changelist/2026-12-01-resume-scorer-review-fixes.md)。
