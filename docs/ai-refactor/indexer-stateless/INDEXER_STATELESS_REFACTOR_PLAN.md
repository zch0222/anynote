# 知识索引器内存无状态重构方案

> 文档版本：v1.0 | 创建：2026-11-30
> 状态：**草案（待拍板实施）**
> 触发审查依据：[refuter.md](../../../agent-review/m16-8-b-v1/refuter.md)（索引器相关已确认 2 条 + Nit 1 条）、[reviewer.md](../../../agent-review/m16-8-b-v1/reviewer.md)（人工复核要点 2）
> 基线契约：[KNOWLEDGE_RETRIEVAL_PLAN.md](../KNOWLEDGE_RETRIEVAL_PLAN.md)（§5.5–§5.7）、[2026-11-15-indexing-integrity-repair.md](../../../.claude/openspec/changes/2026-11-15-indexing-integrity-repair.md)
> 范围：`ai-service` 索引管线（`indexing/pipeline.py`、`indexing/es_store.py`、`worker.py`）与对应测试/文档；**不改 Java 代码、OpenAPI、MySQL 表结构、Nacos 配置或前端业务代码**。

---

## 1. 结论与核心决策

停止在当前的“进程内存 `self._failed_changes` + 全局单文档 `kn_meta/cursor.failed_changes` 200 条有界数组”之上继续打补丁（页内拷贝、提交前重读合并、ES 乐观锁重试等）。这类补丁治标不治本，根因是把**文档级失败状态**错误地塞进了**全局游标单文档**和**进程内存镜像**里。

本次重构按**“职责归位 + 内存零跨轮状态”**彻底简化索引器：

- **ES `kn_meta/cursor`**：唯一真相源，**只存全局游标进度和 Worker 运行/错误水位**，不再存任何文档级失败列表。
- **MySQL `n_doc.index_status`**：唯一真相源，**只管具体哪份资料（PDF）处于已索引 / 失败 / 无法提取状态**。
- **Python 进程内存（`IndexingPipeline`）**：**零跨轮可变状态**，游标仅在单轮调用的局部变量中流转，随时重启或跨进程执行都不产生脏状态。

核心决策表：

| 编号 | 决策项 | 结论 |
|---|---|---|
| D1 | 失败文档列表是否保留在 ES `kn_meta/cursor` | **彻底移除** `failed_changes`、`failed_changes_count`、`failed_changes_truncated` 字段与 200 条有界窗口；PDF 解析失败统一落 MySQL `n_doc.index_status = 2 (FAILED)` + 结构化 ERROR 日志 |
| D2 | `IndexingPipeline` 实例状态 | **彻底无状态**：删除 `self._failed_changes`、`self._failed_changes_truncated`、`self._latest_cursor` 及全部失败列表辅助方法；游标与水位仅在函数局部变量中流转 |
| D3 | `kn_meta/cursor` 写入入口 | **收口为唯一方法 `save_watermark()`**，删除 `save_cursor()`；消除局部 `update` 与全量 `index` 混写同一文档的分裂。保留只读便利方法 `get_cursor()`（内部委托 `get_watermark()`）以兼容现有评测脚本 |
| D4 | `run_reconcile` 与游标水位的边界 | **全库与单库对账均不读、不写 `kn_meta/cursor`**；只对比权威源与 `kn_item`/`kn_chunk` 做补漏与孤儿清理，与守护进程 `run_incremental` 在水位上零竞争 |
| D5 | 单文档 `PdfParseError` 隔离与脏数据清理 | 在 `_index_document()` 内统一捕获 `PdfParseError` 并返回 `"failed"`：增量与对账场景**先删除该文档在 ES 中可能残留的旧条目与分块，再回写 `n_doc.index_status = 2`**；全量重建延后至别名切换与水位提交后回写状态。ES 写入、删除、状态回写等基础设施异常继续上抛 |
| D6 | `last_error_type` 语义 | **严格收敛为 Worker 管线/基础设施级错误**：增量基础设施异常时写入 `type(error).__name__` 并保留旧 `last_success_at`；增量轮次正常完成（即使页内隔离了损坏 PDF）时清空为 `None`，回归 `2026-11-15` 原始契约 |
| D7 | `/healthz` 探针白名单 | 回归原有的 **8 个核心水位字段**（`processed_cursor`、`latest_cursor`、`lag_records`、`last_processed_at`、`last_success_at`、`last_error_type`、`chunker_version`、`embedding_profile_version`），与 Java `AgentIndexWatermarkVO.Fields` 严格 1:1 对齐 |

---

## 2. 问题背景与根因分析

### 2.1 补丁循环的根因

提交 `afc18f34` 为了解决“单份坏 PDF 阻塞游标（毒丸）”和“在 `/healthz` 查看失败 PDF 清单”，在 `kn_meta/cursor` 中新增了 `failed_changes` 数组及 `failed_changes_count` / `failed_changes_truncated`，并在 `IndexingPipeline` 实例上镜像了 `self._failed_changes` 字典（带来 `pipeline.py` `+278/-39`、`es_store.py` `+64/-9`、`worker.py` `+32/-7` 以及单测 `+663/-5`）。

该设计将**多文档、多知识库、独立生命周期的状态**耦合进**全局单文档数组 + 内存副本**，先后衍生出多轮缺陷（重启丢失、内存无界、跨进程覆写、超限计数漂移、删库残留），并在 `m16-8-b-v1` 复核中再次暴露 3 个同类问题：

| 复核条目 | 现象 | 根因 | 本方案如何根治 |
|---|---|---|---|
| [refuter.md #1](../../../agent-review/m16-8-b-v1/refuter.md#L54)（已确认） | 增量同页前序 PDF 失败原地改 `self._failed_changes`（满 200 条还会淘汰旧记录），同页后续基础设施异常时将未提交脏集合与旧游标一起写回 ES，永久丢失历史告警 | 进程内存镜像 + 200 条数组淘汰 + 异常分支覆写整份数组 | 删除 `self._failed_changes` 与 `failed_changes` 数组，异常路径只用已提交的局部 `committed_cursor` 写纯水位 |
| [refuter.md #2](../../../agent-review/m16-8-b-v1/refuter.md#L56)（已确认） | 单库对账 `reconcile --kb-id A` 开头拍下其他库失败快照，结束时用最新游标贴旧快照覆写 `kn_meta/cursor`，静默抹除守护进程并发产生的库 B 新失败 | 单文档全局数组成为多进程并发写热点，且 `reconcile` 越权写 `kn_meta/cursor` | `reconcile` 完全不碰 `kn_meta/cursor`，与守护进程彻底解耦 |
| [refuter.md #6](../../../agent-review/m16-8-b-v1/refuter.md#L66)（Nit） | `_normalize_failed_changes` 将缺失/`None` 的 `failed_at` 规整为空串 `""`，写回 ES `date` 字段触发 HTTP 400 | 手工维护嵌套数组规整与映射兼容 | 整个 `failed_changes` 数组与 `_normalize_failed_changes` 删除 |

此外，在当前实现中还存在两处附带缺陷/冗余，可一并清理：

1. **增量路径坏 PDF 覆盖旧版本时未清 ES 残留**：当前 `run_reconcile` 在捕获 `PdfParseError` 时会调用 `delete_refs`（[pipeline.py:788](../../../ai-service/indexing/pipeline.py#L788)），但 `_consume_incremental` 捕获 `PdfParseError` 后直接 `continue`（[pipeline.py:588-590](../../../ai-service/indexing/pipeline.py#L588-L590)），若一篇已索引的 PDF 被替换为损坏文件，旧分块会继续留在 ES 中被检索到。
2. **一轮增量存在冗余读取与双轨写入**：`run_incremental` 一轮会多次读取 `kn_meta/cursor`（`get_watermark` + 3 次 `get_cursor`），并先发一次 `changes(limit=1)` 再发一次 `changes(limit=batch_size)`；同时页内调 `save_cursor`（局部 `update`，不刷新 `latest_cursor`/`lag_records`/`last_success_at`）、轮末调 `save_watermark`（全量 `index` 覆盖）。

### 2.2 下游消费方核对（确认零破坏）

全仓检索 `failed_changes`、`failedChanges`、`indexWatermark`、`DOC_STATUS_FAILED` 的结果如下：

| 消费方 | 代码位置 | 实际读取的字段 / 来源 | 是否受移除 `failed_changes` 影响 |
|---|---|---|---|
| Web / 移动端文档状态徽章 | `apps/web/src/features/notes/schemas.ts`、`DocIndexBadge` | MySQL `n_doc.index_status`（`0..4`） | **无影响**（继续由 `update_doc_index_status` 回写） |
| Java AI 运行开始水位快照 | [IndexWatermarkClient.java](../../../services/ai/src/main/java/com/anynote/ai/run/IndexWatermarkClient.java)、[AgentIndexWatermarkVO.java](../../../services/ai/src/main/java/com/anynote/ai/model/vo/AgentIndexWatermarkVO.java) | 仅反序列化 8 个基础水位字段，**从未声明或读取 `failed_changes*`** | **无影响**（反而恢复 1:1 精确对齐） |
| 管理后台 `apps/manage` | `apps/manage/**` | 未消费 `/healthz` 的 `failed_changes` | **无影响** |
| 检索与 Agent | `ai-service/retrieval/**`、`ai-service/agents/**` | 不读 `kn_meta/cursor` | **无影响** |
| 知识查询服务 | `services/note/.../KnowledgeQueryServiceImpl.java` | 已支持按 MySQL `indexStatus = 2` 筛选失败资料 | **无影响**（可直接作为权威查询入口） |
| 评测辅助脚本 | `ai-service/evals/run_indexing.py`、`verify_indexing.py` | 调用 `store.get_cursor()` 与 `store.get_watermark()` | **无影响**（接口签名保持不变） |

同时核对 [adapters.py:137-151](../../../ai-service/indexing/adapters.py#L137-L151)：全仓 9 类实体中**只有 `doc`（PDF）会抛出 `PdfParseError`**，而每一份 `doc` 在 MySQL `n_doc` 中天然拥有 `index_status` 列，且天然随文档删除、知识库删除保持一致，不受 200 条上限限制。

---

## 3. 必须保持的不变式

重构后必须严格维持以下不变式：

1. **毒丸隔离**：单份 PDF 抛出 `PdfParseError`（含 `PdfParseLimitError`）不得阻塞增量游标、对账或全量重建；其余正常文档继续完成索引。
2. **坏文件不留旧脏索引**：已索引文档更新为损坏 PDF 后，增量与对账均必须先清除该文档在 ES 中的旧条目与分块，再将 `n_doc.index_status` 标为 `DOC_STATUS_FAILED (2)`。
3. **基础设施失败绝不推进游标**：ES 写入/删除/刷新、文件下载非 `PdfParseError` 故障、权限/源接口不可用、状态回写失败、模型/向量异常均继续上抛，不提交失败页游标，并保留最近一次成功时间 `last_success_at`。
4. **逐页原子持久化**：增量消费每完成一页，立即以 `refresh="wait_for"` 持久化该页的完整水位（`cursor`、`latest_cursor`、`lag_records`、`last_processed_at`、`last_success_at`、`last_error_type=None`）；后续页若发生异常、协程取消（`CancelledError`）或进程重启，已提交页进度不丢失，未提交页从已提交游标幂等重试。
5. **进程内存零跨轮状态**：`IndexingPipeline` 不持有任何随轮次变化的可变字段（无游标缓存、无失败集合缓存、无截断标记）；任意外部进程执行 `rebuild` 或 `reconcile` 后，长驻守护进程下一轮自动读取最新 ES 状态，无跨进程覆写。
6. **对账与游标彻底解耦**：`run_reconcile(kb_id=...)`（单库或全库）绝不写入 `kn_meta/cursor`。
7. **重建激活后发布**：`run_rebuild` 在新物理索引核验通过、别名原子切换且重建水位提交后，才批量回写 `n_doc.index_status`（含 `INDEXED`、`UNEXTRACTABLE`、`FAILED`）；切前任一阶段基础设施失败保留旧别名、旧索引和原游标，不提前回写任何资料状态。
8. **最小暴露与无敏感信息泄漏**：`/healthz` 只返回 8 个白名单水位字段；失败日志仅记录 `ref`、`kb_id`、`content_version`、`error_type` 等结构化元数据，不记录文档正文、原始异常正文、访问令牌或密钥。
9. **存量平滑兼容**：旧环境 ES 中已存在的 `kn_meta` mapping 与含 `failed_changes*` 的旧 `cursor` 文档无需停机迁移；升级后首轮水位写入即自动覆盖清理旧字段，`/healthz` 升级即刻按白名单过滤不外泄。

---

## 4. 目标架构与数据流

### 4.1 职责边界总览

```mermaid
flowchart LR
    subgraph Authority["权威源 (MySQL / services/note)"]
        Changes["变更日志表\n(递增 cursor)"]
        NDoc["n_doc.index_status\n0=已索引 2=失败 4=无法提取"]
    end

    subgraph Worker["无状态索引器 (ai-service)"]
        Inc["run_incremental()\n局部变量: committed_cursor"]
        Rec["run_reconcile(kb_id?)\n纯对比补漏与删孤儿"]
        Reb["run_rebuild()\n新建 attempt 索引 + 切别名"]
        Probe["/healthz 探针\n直读 kn_meta/cursor"]
    end

    subgraph ES["派生视图 (Elasticsearch)"]
        Meta["kn_meta/cursor\n仅存纯水位(6字段)"]
        Active["kn_meta/active\n版本与别名元数据"]
        Data["kn_item / kn_chunk\n检索条目与分块"]
    end

    Changes -->|"分页拉取"| Inc
    Inc -->|"读/逐页写纯水位"| Meta
    Inc -->|"增删改条目与分块"| Data
    Inc -->|"回写成功/失败/不可提取"| NDoc

    Rec -->|"全量或单库补漏/清孤儿"| Data
    Rec -->|"回写成功/失败/不可提取"| NDoc
    Rec -.->|"绝不写入"| Meta

    Reb -->|"写新索引 + 切别名"| Data
    Reb -->|"更新激活版本"| Active
    Reb -->|"切换后写 start_cursor"| Meta
    Reb -->|"激活后批量回写"| NDoc

    Probe -->|"只读 8 字段白名单"| Meta
```

### 4.2 增量消费状态流转（单轮无状态）

```text
run_incremental() 启动（全局部变量，不写 self.*）
  │
  ├─ 1. previous = get_watermark()
  │     committed_cursor = previous.cursor (默认 0)
  │     latest_cursor    = max(committed_cursor, previous.latest_cursor)
  │     last_success_at  = previous.last_success_at
  │
  ├─ 2. try:
  │     ├─ 拉取首轮变更 page = changes(after_id=committed_cursor, limit=batch_size)
  │     │  latest_cursor = max(committed_cursor, page.latest_cursor)
  │     ├─ snapshot = model_providers.snapshot()
  │     ├─ item_idx, chunk_idx = ensure_active_indices(emb_model, emb_dims)
  │     │
  │     └─ while page.changes:
  │          ├─ 折叠本页变更 -> upsert_refs / delete_refs / delete_kb_ids
  │          ├─ 逐篇调用 _index_document(..., delete_existing_chunks=True, publish_source_status=True)
  │          │    ├─ 正常 / 不可提取 -> 写 ES + 回写 n_doc.index_status (0 或 4)
  │          │    └─ PdfParseError  -> 删 ES 旧残留 + 回写 n_doc.index_status = 2 + 打结构化日志 -> 返回 "failed"
  │          ├─ 处理 delete_refs / delete_kb_ids
  │          ├─ 若本页有 ES 写删 -> refresh_indices(item_idx, chunk_idx)
  │          ├─ committed_cursor = page.next_cursor
  │          ├─ latest_cursor    = max(latest_cursor, committed_cursor)
  │          ├─ last_success_at  = now
  │          ├─ save_watermark(latest_cursor, committed_cursor, now, now, last_error_type=None)
  │          └─ 拉取下一页 page = changes(after_id=committed_cursor, limit=batch_size)
  │             latest_cursor = max(committed_cursor, page.latest_cursor)
  │
  ├─ 3. except Exception as error:
  │     ├─ save_watermark(max(latest_cursor, committed_cursor), committed_cursor,
  │     │                 now, last_success_at, last_error_type=type(error).__name__)
  │     └─ raise（不推进 committed_cursor，保留旧 last_success_at）
  │
  └─ 4. 轮末刷新（空轮或尾页无新变更时）
        save_watermark(max(latest_cursor, committed_cursor), committed_cursor,
                       now, now, last_error_type=None)
        return processed
```

---

## 5. 详细设计

### 5.1 `ai-service/indexing/es_store.py`

#### 5.1.1 精简 `kn_meta` mapping

在 `ensure_meta_index()`（[es_store.py:194-232](../../../ai-service/indexing/es_store.py#L194-L232)）中移除 `failed_changes`、`failed_changes_count`、`failed_changes_truncated` 三个属性定义，仅保留：

```python
"properties": {
    "version": {"type": "integer"},
    "schema_version": {"type": "integer"},
    "item_index": {"type": "keyword"},
    "chunk_index": {"type": "keyword"},
    "embedding_model": {"type": "keyword"},
    "embedding_dims": {"type": "integer"},
    "pdf_extractor_version": {"type": "keyword"},
    "cursor": {"type": "long"},
    "latest_cursor": {"type": "long"},
    "lag_records": {"type": "long"},
    "last_processed_at": {"type": "date"},
    "last_success_at": {"type": "date"},
    "last_error_type": {"type": "keyword"},
    "updated_at": {"type": "date"},
}
```

#### 5.1.2 统一水位读写接口，移除 `save_cursor()`

1. **删除 `save_cursor()`**（[es_store.py:266-301](../../../ai-service/indexing/es_store.py#L266-L301)）。
2. **`get_watermark()`**（[es_store.py:303-322](../../../ai-service/indexing/es_store.py#L303-L322)）404 默认返回值精简为 6 个纯水位字段：
   ```python
   {
       "cursor": 0,
       "latest_cursor": 0,
       "lag_records": 0,
       "last_processed_at": None,
       "last_success_at": None,
       "last_error_type": None,
   }
   ```
3. **`get_cursor()`** 简化为复用 `get_watermark()`：
   ```python
   async def get_cursor(self) -> int:
       """读取持久化的增量变更游标。"""
       state = await self.get_watermark()
       return int(state.get("cursor") or 0)
   ```
4. **`save_watermark()`** 签名精简为 5 个明确参数（删除 `failed_changes`、`failed_changes_count`、`failed_changes_truncated`），继续使用全文档 `index(..., refresh="wait_for")` 保证单次写入原子覆盖整个 `kn_meta/cursor`：
   ```python
   async def save_watermark(
       self,
       latest_cursor: int,
       processed_cursor: int,
       last_processed_at: str,
       last_success_at: str | None,
       last_error_type: str | None,
   ) -> None:
       await self.ensure_meta_index()
       await self._client.index(
           index=META_INDEX,
           id=META_CURSOR_DOC_ID,
           document={
               "cursor": processed_cursor,
               "latest_cursor": latest_cursor,
               "lag_records": max(0, latest_cursor - processed_cursor),
               "last_processed_at": last_processed_at,
               "last_success_at": last_success_at,
               "last_error_type": last_error_type,
               "updated_at": datetime.now(UTC).isoformat(),
           },
           refresh="wait_for",
       )
   ```

> **设计收益**：彻底消除“页内局部 `update` 不更新 `lag_records`/`last_success_at`、轮末整文档 `index` 覆盖”的双轨分裂；旧库升级后首次 `save_watermark` 即可自动覆盖清理旧文档中残留的 `failed_changes*` 字段。

---

### 5.2 `ai-service/indexing/pipeline.py`

#### 5.2.1 彻底删除实例可变状态与失败列表状态机

从 `ai-service/indexing/pipeline.py` 删除以下全部内容（约 170+ 行）：

- 顶层常量 `FAILED_CHANGE_LIMIT = 200`
- `__init__` 中的 `self._failed_changes`、`self._failed_changes_truncated`（以及运行时动态赋值的 `self._latest_cursor`）
- 全部失败列表管理方法：
  - `_normalize_failed_changes`
  - `_put_failed_change`
  - `_restore_failed_changes`
  - `_record_pdf_failure`
  - `_discard_failed_change`
  - `_discard_kb_failed_changes`
  - `_failed_change_list`
  - `_last_failed_change_type`
  - `_save_cursor_with_failures`

重构后 `IndexingPipeline.__init__` 仅保存只读依赖引用（`_settings`、`_runtime_store`、`_model_providers`、`_model_adapter`、`_knowledge`、`_adapter`、`_store`、`_logger`），**不存在任何可变业务状态字段**。

#### 5.2.2 `watermark()` 只读透传纯水位与规则版本

```python
async def watermark(self) -> dict:
    """返回供内部健康探针读取的索引水位和规则版本。"""
    state = await self._store.get_watermark()
    return {
        "processed_cursor": int(state.get("cursor") or 0),
        "latest_cursor": int(state.get("latest_cursor") or 0),
        "lag_records": int(state.get("lag_records") or 0),
        "last_processed_at": state.get("last_processed_at"),
        "last_success_at": state.get("last_success_at"),
        "last_error_type": state.get("last_error_type"),
        "chunker_version": CHUNKER_VERSION,
        "embedding_profile_version": EMBEDDING_PROFILE_VERSION,
        "pdf_extractor_version": PDF_EXTRACTOR_VERSION,
    }
```

#### 5.2.3 `_index_document()` 统一隔离 `PdfParseError` 并返回 `"failed"`

将三处调用方（增量、对账、重建）重复的 `try/except PdfParseError` 收拢到 `_index_document()` 的同一处解析边界（[pipeline.py:279-286](../../../ai-service/indexing/pipeline.py#L279-L286)）：

```python
try:
    parsed = await self._adapter.extract_document(doc, self._runtime)
except PdfParseError as error:
    self._logger.error(
        "解析 PDF 失败 ref=%s kb_id=%s content_version=%s error_type=%s",
        doc.ref,
        doc.kb_id,
        doc.content_version or "",
        type(error).__name__,
    )
    if delete_existing_chunks:
        await self._store.delete_refs(item_idx, chunk_idx, [doc.canonical_key])
    if publish_source_status and doc.entity_type == "doc":
        await self._knowledge.update_doc_index_status(doc.entity_id, DOC_STATUS_FAILED)
    return "failed"
```

关键细节说明：
- **先删 ES 再写 MySQL 状态**：若 `delete_refs` 因 ES 基础设施故障抛错，异常直接上抛、不提前将 MySQL 标成 `FAILED`，也不推进游标；若 `update_doc_index_status` 因 HTTP/网络故障抛错，同样直接上抛，由下一轮重试收敛。
- **增量与对账一致**：`delete_existing_chunks=True` 保证无论是增量更新还是对账，损坏 PDF 都不会残留旧版本的可检索片段（顺手修复原增量路径遗漏 `delete_refs` 的问题）。
- **全量重建安全**：`run_rebuild` 传 `delete_existing_chunks=False, publish_source_status=False`（新物理索引为空无需删除，MySQL 状态统一留到别名切换和水位保存之后通过 `pending_statuses` 批量回写）。
- **日志脱敏**：只记 `ref`、`kb_id`、`content_version`、`error_type`，不打印原始异常文本或潜在凭据。

#### 5.2.4 无状态 `run_incremental()`（合并原 `_consume_incremental()` 或以纯局部值返回）

关键改写要点：
1. 开局**只读一次** `previous = await self._store.get_watermark()`，提取局部变量：
   - `committed_cursor = int(previous.get("cursor") or 0)`
   - `latest_cursor = max(committed_cursor, int(previous.get("latest_cursor") or 0))`
   - `last_success_at = previous.get("last_success_at")`
2. 进入 `try:` 后：
   - 先拉取首页 `page = await self._knowledge.changes(after_id=committed_cursor, limit=self._runtime.batch_size)` 并更新 `latest_cursor = max(committed_cursor, page.latest_cursor)`；**省掉原先多余的 `changes(limit=1)` 预探测和 3 次 `get_cursor()`**。
   - 再获取 `snapshot`、解析 embedding 配置并调用 `ensure_active_indices`（保留空轮也校验版本守卫与激活索引的行为，且即使 `ensure_active_indices` 抛 `IndexVersionConflictError`，`latest_cursor` 也已拿到源端最新值）。
   - 循环处理 `while page.changes:`：
     - 处理 `upsert_refs`（`_index_document` 返回 `"failed"` 时若清理了旧数据或统一置 `page_mutated = True`，继续处理下一篇）；
     - 处理 `delete_refs` 与 `delete_kb_ids`；
     - `if page_mutated: await self._store.refresh_indices(item_idx, chunk_idx)`；
     - 更新局部变量 `committed_cursor = page.next_cursor`、`latest_cursor = max(latest_cursor, committed_cursor)`、`processed += len(page.changes)`、`last_success_at = now`；
     - **逐页立即调用 `await self._store.save_watermark(latest_cursor, committed_cursor, now, last_success_at, None)`**；
     - 拉取下一页 `page = await self._knowledge.changes(after_id=committed_cursor, limit=self._runtime.batch_size)` 并更新 `latest_cursor = max(committed_cursor, page.latest_cursor)`。
3. `except Exception as error:` 分支：
   - 仅使用**已经成功提交的** `committed_cursor` 与 `last_success_at` 调用 `save_watermark(..., last_error_type=type(error).__name__)`，然后 `raise`。
   - **不可能**写入任何未提交页的脏数据，也**不可能**覆盖或淘汰任何历史状态。
4. 正常退出循环后：
   - 若本轮没有提交过任何页（空轮），或尾页返回了比最后提交时更新的 `latest_cursor`，执行一次 `save_watermark(max(latest_cursor, committed_cursor), committed_cursor, now, now, None)` 刷新探针存活时间与滞后条数（如果刚提交完一页且尾页 `latest_cursor` 未变化，可直接按同样逻辑刷新一次或跳过重复写——保留统一的轮末刷新更简单直观，且保证空轮必定刷新 `last_processed_at` / `last_success_at`）。

> 注意：`page_mutated` 应在每页循环内重置为 `False`，避免一页 `mutated=True` 导致后续全 `skipped` 的页也多余执行 `refresh_indices`；同时若 `_index_document` 返回 `"failed"`，因为已执行 `delete_refs`，置 `page_mutated = True`（而 `delete_refs` 内部已有 `refresh=True`，多刷一次成本极低且语义统一）。

#### 5.2.5 精简 `run_rebuild()`

- 删除局部变量 `rebuild_failures`、`rebuild_truncated` 以及切别名后的 `self._failed_changes = ...`。
- 导出循环中检查 `_index_document` 返回值：
  ```python
  if outcome == "failed":
      stats["failed"] += 1
      if doc.entity_type == "doc":
          pending_statuses.append((doc.entity_id, DOC_STATUS_FAILED))
      continue
  ```
- `swap_aliases` 成功后，拉取 `latest = await self._knowledge.changes(after_id=start_cursor, limit=1)`，写纯水位：
  ```python
  await self._store.save_watermark(
      latest_cursor=max(start_cursor, latest.latest_cursor),
      processed_cursor=start_cursor,
      last_processed_at=completed_at,
      last_success_at=completed_at,
      last_error_type=None,
  )
  ```
- 随后按既有顺序回写 `pending_statuses`（含 `INDEXED`、`UNEXTRACTABLE`、`FAILED`）。

#### 5.2.6 彻底解耦 `run_reconcile(kb_id: int | None = None)`

- 删除开头读取 `previous = await self._store.get_watermark()`、构造 `working_failures` / `working_truncated` 的全部代码（原 [pipeline.py:729-743](../../../ai-service/indexing/pipeline.py#L729-L743)）。
- 删除循环内外所有 `working_failures.pop(...)` 与 `working_truncated` 维护。
- 删除末尾写回 `self._failed_changes` 和调用 `_save_cursor_with_failures` 的三行代码（原 [pipeline.py:806-808](../../../ai-service/indexing/pipeline.py#L806-L808)）。
- 对账循环仅处理 `_index_document` 返回值：
  ```python
  if outcome == "failed":
      stats["failed"] += 1
      expected.pop(doc.canonical_key, None)
      continue
  expected[doc.canonical_key] = (doc.content_version or "", doc.meta_version or "")
  stats[outcome] = stats.get(outcome, 0) + 1
  ```
- 核验 `_verify_source_documents(item_idx, chunk_idx, expected, emb_model is not None, kb_id)` 通过后直接 `return stats`。
- **结果**：`run_reconcile` 全程零接触 `kn_meta/cursor`，单库对账与守护进程并发执行彻底无竞态。

---

### 5.3 `ai-service/worker.py`

1. 移除 `from indexing.pipeline import FAILED_CHANGE_LIMIT, IndexingPipeline` 中的 `FAILED_CHANGE_LIMIT`。
2. 精简 `HealthProbeServer._handle_client()`（[worker.py:97-127](../../../ai-service/worker.py#L97-L127)），恢复为极简 8 字段白名单投影，删除全部 200 条切片、`record_fields` 过滤及 `failed_changes_truncated` 兼容推导：
   ```python
   allowed_fields = (
       "processed_cursor",
       "latest_cursor",
       "lag_records",
       "last_processed_at",
       "last_success_at",
       "last_error_type",
       "chunker_version",
       "embedding_profile_version",
   )
   payload["watermark"] = {key: watermark.get(key) for key in allowed_fields}
   ```
3. 保留 `run_daemon` 中的对账失败完整间隔退避（`finally: last_reconcile = loop.time()`，[worker.py:263-266](../../../ai-service/worker.py#L263-L266)），不做回退。

---

### 5.4 存量环境兼容与升级路径

| 环节 | 现状 | 重构后行为 | 是否需要人工迁移 |
|---|---|---|---|
| 旧 ES `kn_meta` mapping | 含有 `failed_changes` / `failed_changes_count` / `failed_changes_truncated` | 不冲突；ES 允许索引中存在不再写入的历史字段 | **不需要** |
| 旧 ES `kn_meta/cursor` 文档 | 含有旧 `failed_changes` 数组 | `save_watermark` 用整文档 `index` 覆盖，首轮增量或重建后旧字段自动消失 | **不需要** |
| 升级瞬间（首轮写入前）访问 `/healthz` | `kn_meta/cursor` 尚含旧字段 | `pipeline.watermark()` 与 `HealthProbeServer` 均只读 8 个白名单字段，旧字段绝不外泄 | **不需要** |
| 运维排查失败 PDF | 原来看 `/healthz` 的 `failed_changes` | 查 MySQL `n_doc WHERE index_status = 2`（或 Web 知识库资料列表徽章）+ 索引器结构化 ERROR 日志（按 `解析 PDF 失败` / `ref=` 检索） | 更新文档说明 |

---

## 6. 测试与验证计划

### 6.1 现有单测的清理与改写

1. **`ai-service/tests/test_indexing_pipeline.py`**：
   - **`InMemoryEsStore` 同步简化**：删除 `save_cursor()` 与 `failed_changes*` 字段；使 `get_cursor()` 从 `watermark_state["cursor"]` 读取（或与 `save_watermark` 保持单一事实源，修正 `store.cursor` 与 `store.watermark_state` 双份存储导致的测试替身分裂）。
   - **删除仅服务于已废弃 200 条失败窗口状态机的用例**：
     - `test_failed_changes_are_bounded_in_memory_and_watermark_with_truncated_flag`
     - `test_over_limit_restart_reconcile_and_kb_delete_do_not_inflate_or_leak_count`
     - `test_es_store_persists_truncated_flag_in_cursor_watermark_and_mapping`
     - `test_rebuild_bounds_failed_changes_and_resets_truncated_when_below_limit`
     - `test_normalize_failed_changes_handles_legacy_overflow_and_empty_reset`
     - `test_watermark_persists_failed_changes_without_error_messages`
   - **改写保留核心语义的用例**：
     - `test_incremental_pdf_failure_is_isolated_and_retried_by_new_change`：断言游标推进、后续文档入库、`n_doc.index_status = DOC_STATUS_FAILED`、`last_error_type is None`、恢复变更后重新入库并回写 `DOC_STATUS_INDEXED`。
     - `test_incremental_commits_failure_state_with_each_page_cursor` → 改名为 `test_incremental_commits_cursor_per_page_and_resumes_after_cancel`：断言第 1 页提交游标与水位、第 2 页 `CancelledError` 不回退第 1 页进度、新无状态实例重启后从第 1 页游标无缝续跑。
     - `test_delete_kb_removes_only_that_kbs_pdf_failures` → 聚焦验证删库清理目标库 ES 数据与推进游标，不影响其他库文档。
     - `test_reconcile_isolates_pdf_failure_and_clears_it_after_recovery`：断言对账隔离坏 PDF、删除其 ES 残留、回写 `DOC_STATUS_FAILED`、**且不修改 `kn_meta/cursor`**；恢复后二次对账正常入库并回写 `DOC_STATUS_INDEXED`。
     - `test_rebuild_isolates_pdf_failure_and_commits_failed_status_after_activation`：断言隔离坏 PDF、激活与提交 `start_cursor` 后才回写 `DOC_STATUS_FAILED` 和 `DOC_STATUS_INDEXED`，且 `watermark` 不含 `failed_changes`。
     - `test_daemon_reloads_failed_changes_after_external_rebuild_and_reconcile` → 改写为验证长驻守护进程在外部 `rebuild` 更新游标后，下一轮自动按 ES 最新游标消费、不以内存旧值覆盖。

2. **`ai-service/tests/test_indexing_worker.py`**：
   - 更新 `test_health_probe_reports_only_approved_watermark_fields`：断言返回且仅返回 8 个白名单字段，即使底层 `pipeline.watermark()` 或旧 ES 文档中存在 `failed_changes` / `last_error` 等多余字段也会被过滤。
   - 删除 `test_health_probe_bounds_legacy_failures_and_filters_internal_fields`（已无 `failed_changes` 输出）。
   - 保留 `test_reconcile_failure_waits_full_interval_before_retry`、`test_health_probe_watermark_failure_returns_error_type` 等既有回归。

3. **`ai-service/tests/test_indexing_es_integration.py`**：
   - 将第 394 行 `await store.save_cursor(7)` 改为 `await store.save_watermark(7, 7, ..., ..., None)`。

### 6.2 必须新增的回归用例（先写复现/断言再验收）

| 用例 | 对应缺陷 / 不变式 | 核心断言 |
|---|---|---|
| 增量同页前序 PDF 失败 + 后序存储异常（原 Refuter #1） | D2 / 不变式 3、4 | `run_incremental` 抛 `RuntimeError` 后：`cursor` 停留在上一页、`last_error_type == "RuntimeError"`、`last_success_at` 保持旧值、`kn_meta/cursor` 无脏状态；重试修复存储故障后同页幂等完成 |
| 增量损坏 PDF 覆盖已索引旧版本 | D5 / 不变式 2 | 原已索引的 `doc:7` 更新为损坏 PDF 后，ES 中 `doc:7` 的条目和分块均被清除（不再可检索），MySQL 回写 `DOC_STATUS_FAILED (2)`，游标正常推进 |
| 守护进程增量与外部单库对账并发（原 Refuter #2） | D4 / 不变式 6 | 外部 `run_reconcile(kb_id=42)` 执行期间守护进程推进库 43 的游标（例如 8 → 9）；对账结束后 `kn_meta/cursor` 仍为 9、无任何写回调用，库 43 数据与游标均不受干扰 |
| `IndexingPipeline` 无跨轮实例状态校验 | D2 / 不变式 5 | 执行增量、对账、重建后，检查实例不含 `_failed_changes` / `_failed_changes_truncated` / `_latest_cursor` 等业务状态属性 |
| 旧 ES `kn_meta/cursor` 残留 `failed_changes`（含 `failed_at: null/""`）升级兼容（原 Refuter #6） | 不变式 9 | 预置含旧 `failed_changes`（及异常 `failed_at`）的 `watermark_state`，执行 `watermark()` 不报错且只输出 8 字段；执行一轮 `run_incremental()` 后 `kn_meta/cursor` 旧字段被覆盖清除 |
| 坏 PDF 清理 ES 或回写 MySQL 失败视为基础设施异常 | D5 / 不变式 3 | `PdfParseError` 分支内 `delete_refs` 或 `update_doc_index_status` 抛 `RuntimeError` 时，异常上抛且游标不前进 |

### 6.3 验证门禁命令

在 `ai-service/` 目录执行：

```bash
# 1. 定向索引与 Worker 单测
python -m pytest tests/test_indexing_pipeline.py tests/test_indexing_worker.py tests/test_indexing_outline_pdf.py -q

# 2. 全量 Python 单测
python -m pytest --disable-warnings -q

# 3. 静态检查与格式检查
ruff check --select F,E9 --isolated indexing/pipeline.py indexing/es_store.py worker.py tests/test_indexing_pipeline.py tests/test_indexing_worker.py tests/test_indexing_es_integration.py
git diff --check
```

若本机 Docker ES 可用，补跑真实 ES 集成测试验证 `kn_meta` 写入与重建失败回滚：

```bash
python -m pytest tests/test_indexing_es_integration.py -q
```

（若未连接真实 ES，交付记录需如实注明集成测试未跑，不以内存替身代替声明。）

---

## 7. 实施顺序与影响文件清单

### 阶段 1：存储层精简（`es_store.py`）
- 精简 `ensure_meta_index()` mapping、`get_watermark()` 默认值与 `save_watermark()` 签名。
- 删除 `save_cursor()`，将 `get_cursor()` 改为委托 `get_watermark()`。

### 阶段 2：无状态管线重构（`pipeline.py`）
- 删除 `FAILED_CHANGE_LIMIT`、`self._failed_changes*` 及全部失败集合辅助方法。
- 在 `_index_document()` 收拢 `PdfParseError` 隔离（日志脱敏 + 删 ES 残留 + 按开关回写 MySQL `DOC_STATUS_FAILED` + 返回 `"failed"`）。
- 重写无状态 `run_incremental()`（合并冗余游标读取与 `changes(limit=1)`，逐页调 `save_watermark`，异常保留已提交 `committed_cursor` 与 `last_success_at`）。
- 精简 `run_rebuild()` 与 `run_reconcile()`（后者完全移除对 `kn_meta/cursor` 的读写）。
- 简化 `watermark()`。

### 阶段 3：健康探针精简（`worker.py`）
- 移除 `FAILED_CHANGE_LIMIT` 引用与 200 条切片逻辑，恢复 8 字段白名单投影。

### 阶段 4：测试更新与新增回归
- 更新 `test_indexing_pipeline.py`、`test_indexing_worker.py`、`test_indexing_es_integration.py`，按 §6.2 补全 6 组新回归并跑通全量门禁。

### 阶段 5：文档与契约同步

| 文件 | 更新内容 |
|---|---|
| `docs/ai-refactor/KNOWLEDGE_RETRIEVAL_PLAN.md` | 更新 §5.5（L279–L280）：移除 `kn_meta/cursor` 的 `failed_changes*` 200 条窗口描述，明确 ES 纯水位 + MySQL `n_doc.index_status` 双真相源、无状态 Worker 及对账不写水位 |
| `docs/ai-refactor/AI_MILESTONES.md` | 记录本次无状态索引器重构的拍板结论、净删代码量与验证结果 |
| `CLAUDE.md` | 在「上下文文档导航 → `docs/ai-refactor/`」中补充指向本方案的路径与状态 |
| `docs/changelist/2026-11-30-indexer-stateless-refactor.md` | 按仓库清单规范记录实际改动文件、测试与审计要点 |

**明确不在本次改动范围**：
- `services/**`（Java 代码与 OpenAPI baseline）
- `apps/web/**`、`apps/manage/**`
- `infra/sql/**`、`infra/docker/nacos/**`
- `refuter.md` 中非索引器的其他条目（`response.py` 注入兜底、`run_agent_eval.py` 中断解冻、`scorer.py` 续读评分）——可另行同批或分批修复，不在本方案架构重构范围内混写。

---

## 8. 完成标准

只有同时满足以下全部条件，本次重构才算完成：

- [ ] `IndexingPipeline` 实例不再持有任何跨轮可变业务状态（无 `_failed_changes`、`_failed_changes_truncated`、`_latest_cursor`）。
- [ ] `kn_meta/cursor` 仅由 `save_watermark()` 写入纯水位 6 字段；`es_store.py` 不再存在 `save_cursor()` 与 `failed_changes*` 映射。
- [ ] `run_reconcile`（全库与单库）全程零读、零写 `kn_meta/cursor`，单测验证与守护进程并发执行不干扰游标。
- [ ] 单份 PDF 解析失败在增量、对账、重建中均保持隔离，损坏 PDF 覆盖已索引文档时旧 ES 条目与分块被清除，MySQL `n_doc.index_status` 准确回写 `2 (FAILED)`（重建在激活与水位提交后回写）。
- [ ] 同页前序坏 PDF + 后序基础设施异常时，游标停留在上一页、`last_success_at` 保持旧值、`last_error_type` 为基础设施异常类型，重试后幂等收敛。
- [ ] `/healthz` 严格只返回 8 个白名单水位字段，与 Java `AgentIndexWatermarkVO.Fields` 完全一致，兼容旧 ES 文档中的历史冗余字段。
- [ ] `ai-service` 全量 pytest、`ruff`、`git diff --check` 全部通过；真实 ES 集成测试执行情况如实记录。
- [ ] §7 阶段 5 所列文档与 `CLAUDE.md` 导航同步完成。

---

## 9. 风险、取舍与明确不采用的方案

### 9.1 风险与取舍

| 风险 / 取舍 | 说明与应对 |
|---|---|
| `/healthz` 不再内嵌失败 PDF 明细列表 | 有意取舍。全仓无自动化消费者读取该列表；运维排障直接查 MySQL `n_doc WHERE index_status = 2`（完整且无 200 条上限）并结合索引器结构化 ERROR 日志定位 `error_type` |
| 外部 `worker.py rebuild` 与守护进程 `worker.py run` 并发执行 | 两者均为运维级与常驻级进程：若并发执行，重建切换别名并把 `cursor` 置回 `start_cursor` 后，无状态守护进程下一轮会按最新 `start_cursor` 追平；极端情况下若守护进程正在提交重建前拉取的旧页，可能把游标写为旧页游标导致重建期间变更少追一次，需要靠定时对账兜底——**标准运维约定仍为执行 `rebuild` 时先停或避免并发增量**，本方案不为此引入额外分布式锁 |
| 未来管理后台 `apps/manage` 若想在 ES 侧直接展示失败原因 `error_type` | 届时可平滑演进为**文档级状态归位**：在 `kn_item` 中按 `_id = item_key` 写 `index_status = 2, readable = False, error_type, failed_at`（借助现有 `readable=True` 检索过滤自动隔离），仍绝不回到 `kn_meta/cursor` 单文档数组 |

### 9.2 明确不采用的其他方案

1. **在原 `failed_changes` 状态机上打补丁（页内拷贝 + 提交前重读合并 + ES `if_seq_no` CAS 重试）**：
   - 把简单的索引管线继续推向复杂的分布式 JSON 数组同步协议，维护成本高、边界极多（例如单库对账如何与已被 200 条截断的窗口合并本身就存在语义悖论），得不偿失。
2. **在 `last_error_type` 中短暂回显当轮被隔离的 `PdfParseError`**：
   - 守护进程默认每 3 秒轮询一次，下一轮空轮就会将其清空，造成探针字段 3 秒闪断、既不可靠又混淆“Worker 基础设施健康”与“单份文档内容损坏”两类完全不同的故障边界。
3. **为解决跨进程竞态在 Redis/ES 上加分布式全局锁**：
   - 只要 `run_reconcile` 不写 `kn_meta/cursor`、不维护共享全局数组，单库/全库对账与增量消费之间本来就不存在共享水位写冲突，加锁属于不必要的复杂度。
