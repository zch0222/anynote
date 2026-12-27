"""端到端 Agent 评测运行器：支持离线固定语料替身与真实栈运行，并对接通用评分器汇总。

用法（离线或真实栈）::

    python -m evals.run_agent_eval --seed evals/output/seed.json --dataset evals/datasets/agent_v1.jsonl --report evals/output/agent_report.json

@author 称霸幼儿园
"""

import argparse
import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx

from agents import load_agent
from clients._internal import InternalServiceError, unwrap_res_data
from clients.file import FileClient, FileSizeLimitError
from clients.knowledge import KnowledgeClient
from clients.model_provider import ModelProviderClient
from core.config import HarnessRuntimeSettings, IndexerRuntimeSettings, get_settings
from evals.pdf_fixtures import build_corpus_pdf
from evals.run_retrieval import override_retrieval
from evals.scorer import (
    AgentRunRecord,
    CaseScore,
    LLMJudgeScorer,
    refusal_verdict,
    score_case,
    summarize_agent_scores,
)
from evals.seed import load_corpus, login, render_templates
from harness.action.registry import ToolRegistry
from harness.context.builder import ContextBuilder, TokenCounter
from harness.context.policy import EVIDENCE_BEGIN, EVIDENCE_END
from harness.events import EventBus, RunEvent
from harness.loop import Harness
from harness.models import (
    ChatMessage,
    HistoryCitation,
    RunContext,
    RunRequest,
    RunScope,
)
from indexing.es_store import build_es_client
from indexing.models import KnowledgeDocumentBatch, SourceDocument
from indexing.parsers.srt import parse_srt
from models.base import ChatModel
from models.catalog import LogicalModelMapping, ModelCatalogSnapshot, ProviderSnapshot
from models.openai_compatible import OpenAICompatibleAdapter
from retrieval.index_reader import KnowledgeIndexReader
from retrieval.models import (
    AuthorizationItem,
    ChunkHit,
    ContentResult,
    KnowledgeScope,
    OutlineNode,
    OutlineResult,
    QueryResult,
    QueryRow,
    ScopeKnowledgeBase,
    StatsKnowledgeBase,
    StatsResult,
)
from retrieval.search import HybridSearcher
from retrieval.session import RetrievalSessionMiddleware, RetrievalSessionStore
from retrieval.text import utf16_length
from tools.knowledge import register_knowledge_tools
from tools.knowledge.common import KnowledgeToolContext

_HEADING_LINE_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_TASK_STATUS_VALUES = {
    "NOT_SUBMITTED": 0,
    "SUBMITTED": 1,
    "NO_SUBMISSION_REQUIRED": 2,
    "RETURNED": 3,
}


def _slice_utf16(text: str, offset: int) -> str:
    """按 UTF-16 码元偏移截取剩余文本。

    :param text: 原文字符串
    :param offset: 起始 UTF-16 码元偏移
    :return: 偏移后的子串
    """
    if offset <= 0:
        return text
    raw = text.encode("utf-16-le")
    byte_offset = min(len(raw), offset * 2)
    return raw[byte_offset:].decode("utf-16-le", errors="ignore")


def _extract_heading_section(content: str, heading: str) -> str | None:
    """按标题名提取 Markdown 对应小节正文。

    :param content: Markdown 全文
    :param heading: 目标标题文本（不含 #）
    :return: 命中的小节正文；不存在时返回 None
    """
    lines = content.splitlines()
    start_idx = None
    start_level = 7
    target = heading.strip().lower()
    for idx, line in enumerate(lines):
        match = _HEADING_LINE_RE.match(line)
        if not match:
            continue
        level = len(match.group(1))
        title = match.group(2).strip().lower()
        if start_idx is None:
            if title == target:
                start_idx = idx
                start_level = level
        elif level <= start_level:
            return "\n".join(lines[start_idx:idx])
    if start_idx is not None:
        return "\n".join(lines[start_idx:])
    return None


def _markdown_headings(ref: str, content: str) -> list[OutlineNode]:
    """解析 Markdown 正文中的标题行生成目录节点。

    :param ref: 笔记引用
    :param content: Markdown 正文
    :return: 标题目录节点列表
    """
    nodes: list[OutlineNode] = []
    for line_no, line in enumerate(content.splitlines(), start=1):
        match = _HEADING_LINE_RE.match(line)
        if match:
            nodes.append(
                OutlineNode(
                    ref=ref,
                    entityType="note",
                    title=match.group(2).strip(),
                    locator={"line": line_no, "level": len(match.group(1))},
                )
            )
    return nodes


def _extract_pdf_offline_chunks(doc_spec: dict[str, Any], ref: str, kb_id: int) -> list[ChunkHit]:
    """从语料 PDF 声明中提取离线测试所需的按页片段（含文本层与 OCR 区域）。

    :param doc_spec: 语料中的单条 PDF 定义
    :param ref: 规范资料引用（如 doc:201）
    :param kb_id: 所属知识库标识
    :return: 按页排列的 ChunkHit 列表
    """
    chunks: list[ChunkHit] = []
    pages = doc_spec.get("pages", [])
    has_images = any(page.get("images") for page in pages)
    has_text = any(page.get("textLines") for page in pages)
    content_mode = "mixed" if has_images else ("text" if has_text else "none")
    page_count = len(pages)
    current_section: str | None = None
    chunk_idx = 0
    for page_no, page in enumerate(pages, start=1):
        text_lines = []
        for item in page.get("textLines", []):
            if isinstance(item, str):
                text_lines.append(item)
            else:
                line_text = str(item["text"])
                if int(item.get("size", 12)) >= 16:
                    current_section = line_text
                text_lines.append(line_text)
        if text_lines:
            chunks.append(
                ChunkHit(
                    item_key=ref,
                    ref=ref,
                    entity_type="doc",
                    subtype=None,
                    kb_id=kb_id,
                    title=doc_spec["title"],
                    chunk_index=chunk_idx,
                    content="\n".join(text_lines),
                    section_path=current_section,
                    page_no=page_no,
                    authority="original",
                    content_version="v1",
                    content_mode=content_mode,
                    page_count=page_count,
                    extraction_mode="text",
                )
            )
            chunk_idx += 1
        for region_idx, img in enumerate(page.get("images", []), start=1):
            ocr_lines: list[str] = []
            for line in img.get("lines", []):
                ocr_lines.append(line if isinstance(line, str) else str(line["text"]))
            for box in img.get("boxes", []):
                if box.get("label"):
                    ocr_lines.append(str(box["label"]))
            for bar in img.get("bars", []):
                if bar.get("label"):
                    ocr_lines.append(str(bar["label"]))
            if ocr_lines:
                chunks.append(
                    ChunkHit(
                        item_key=ref,
                        ref=ref,
                        entity_type="doc",
                        subtype=None,
                        kb_id=kb_id,
                        title=doc_spec["title"],
                        chunk_index=chunk_idx,
                        content="\n".join(ocr_lines),
                        section_path=current_section,
                        page_no=page_no,
                        authority="transcript",
                        content_version="v1",
                        content_mode=content_mode,
                        page_count=page_count,
                        extraction_mode="ocr",
                        source_region_id=f"p{page_no}-r{region_idx}",
                    )
                )
                chunk_idx += 1
    return chunks


@dataclass
class OfflineCorpusEnv:
    """基于 corpus_v2.json 构建的离线内存知识库、权限、索引与文件环境。

    @author 称霸幼儿园
    """

    corpus: dict[str, Any]
    persona_ids: dict[str, int] = field(default_factory=dict)
    kb_ids: dict[str, int] = field(default_factory=dict)
    entity_ids: dict[str, int] = field(default_factory=dict)
    file_ids: dict[str, int] = field(default_factory=dict)
    key_to_ref: dict[str, str] = field(default_factory=dict)
    ref_to_key: dict[str, str] = field(default_factory=dict)
    kb_members: dict[int, dict[str, tuple[str, int]]] = field(default_factory=dict)
    kb_names: dict[int, str] = field(default_factory=dict)
    entities: dict[str, dict[str, Any]] = field(default_factory=dict)
    chunks_by_key: dict[str, list[ChunkHit]] = field(default_factory=dict)
    parents: dict[str, str] = field(default_factory=dict)
    pdf_bytes: dict[str, bytes] = field(default_factory=dict)
    submissions: dict[tuple[str, str], str] = field(default_factory=dict)
    fresh_overrides: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_corpus(cls, corpus: dict[str, Any]) -> "OfflineCorpusEnv":
        """按固定规则将物化后的语料构建为可执行的离线环境。

        :param corpus: 由 load_corpus 读取并物化后的语料字典
        :return: 离线语料环境
        """
        env = cls(corpus=corpus)
        for idx, persona in enumerate(corpus.get("personas", []), start=101):
            env.persona_ids[persona] = idx
        for idx, file_spec in enumerate(corpus.get("files", []), start=1):
            env.file_ids[file_spec["key"]] = int(file_spec.get("fallbackId", 300 + idx))
        for idx, base in enumerate(corpus.get("knowledgeBases", []), start=1):
            env.kb_ids[base["key"]] = idx
            env.entity_ids[base["key"]] = idx
            ref = f"kb:{idx}"
            env.key_to_ref[base["key"]] = ref
            env.ref_to_key[ref] = base["key"]
            env.kb_names[idx] = base["name"]
            members = {base["owner"]: ("OWNER", 3)}
            for member in base.get("members", []):
                role = "EDIT" if int(member["permissions"]) >= 2 else "READ"
                members[member["persona"]] = (role, int(member["permissions"]))
            env.kb_members[idx] = members

        for idx, note in enumerate(corpus.get("notes", []), start=101):
            env.entity_ids[note["key"]] = idx
            ref = f"note:{idx}"
            env.key_to_ref[note["key"]] = ref
            env.ref_to_key[ref] = note["key"]

        for note in corpus.get("notes", []):
            ref = env.key_to_ref[note["key"]]
            kb_id = env.kb_ids[note["kb"]]
            rendered = render_templates(
                note["content"],
                kb_ids=env.kb_ids,
                entity_ids=env.entity_ids,
                file_ids=env.file_ids,
            )
            env.entities[ref] = {
                "ref": ref,
                "item_key": ref,
                "entity_type": "note",
                "subtype": None,
                "kb_id": kb_id,
                "author": note["author"],
                "title": note["title"],
                "content": rendered,
                "fresh_content": note.get("freshUpdateContent"),
                "authority": "original",
                "version": "v1",
            }
            env.chunks_by_key[ref] = [
                ChunkHit(
                    item_key=ref,
                    ref=ref,
                    entity_type="note",
                    subtype=None,
                    kb_id=kb_id,
                    title=note["title"],
                    chunk_index=0,
                    content=rendered,
                    authority="original",
                    content_version="v1",
                )
            ]

        for idx, doc_spec in enumerate(corpus.get("docs", []), start=201):
            env.entity_ids[doc_spec["key"]] = idx
            ref = f"doc:{idx}"
            kb_id = env.kb_ids[doc_spec["kb"]]
            object_name = f"eval/docs/{doc_spec['filename']}"
            env.key_to_ref[doc_spec["key"]] = ref
            env.ref_to_key[ref] = doc_spec["key"]
            env.pdf_bytes[object_name] = build_corpus_pdf(doc_spec)
            doc_chunks = _extract_pdf_offline_chunks(doc_spec, ref, kb_id)
            env.chunks_by_key[ref] = doc_chunks
            env.entities[ref] = {
                "ref": ref,
                "item_key": ref,
                "entity_type": "doc",
                "subtype": None,
                "kb_id": kb_id,
                "author": doc_spec["owner"],
                "title": doc_spec["title"],
                "format": "pdf",
                "object_name": object_name,
                "content": "\n".join(item.content for item in doc_chunks),
                "authority": "original",
                "version": "v1",
            }

        item_seq = 401
        for idx, mooc in enumerate(corpus.get("moocs", []), start=301):
            env.entity_ids[mooc["key"]] = idx
            mooc_ref = f"mooc:{idx}"
            kb_id = env.kb_ids[mooc["kb"]]
            env.key_to_ref[mooc["key"]] = mooc_ref
            env.ref_to_key[mooc_ref] = mooc["key"]
            env.entities[mooc_ref] = {
                "ref": mooc_ref,
                "item_key": mooc_ref,
                "entity_type": "mooc",
                "subtype": None,
                "kb_id": kb_id,
                "author": mooc["owner"],
                "title": mooc["title"],
                "content": mooc.get("description", ""),
                "authority": "original",
                "version": "v1",
            }
            for item in mooc.get("items", []):
                item_id = item_seq
                item_seq += 1
                item_ref = f"mooc_item:{item_id}"
                env.entity_ids[item["key"]] = item_id
                env.key_to_ref[item["key"]] = item_ref
                env.ref_to_key[item_ref] = item["key"]
                env.parents[item_ref] = mooc_ref
                body = str(item.get("itemText") or "")
                env.entities[item_ref] = {
                    "ref": item_ref,
                    "item_key": item_ref,
                    "entity_type": "mooc_item",
                    "subtype": None,
                    "kb_id": kb_id,
                    "mooc_id": idx,
                    "author": mooc["owner"],
                    "title": item["title"],
                    "content": body,
                    "authority": "original",
                    "version": "v1",
                }
                if body:
                    env.chunks_by_key[item_ref] = [
                        ChunkHit(
                            item_key=item_ref,
                            ref=item_ref,
                            entity_type="mooc_item",
                            subtype=None,
                            kb_id=kb_id,
                            title=item["title"],
                            chunk_index=0,
                            content=body,
                            authority="original",
                            content_version="v1",
                        )
                    ]
                if item.get("subtitle") and item.get("transcriptKey"):
                    t_key = f"{item_ref}#transcript"
                    env.key_to_ref[item["transcriptKey"]] = t_key
                    env.ref_to_key[t_key] = item["transcriptKey"]
                    segments = parse_srt(str(item["subtitle"])).sections
                    t_chunks = [
                        ChunkHit(
                            item_key=t_key,
                            ref=item_ref,
                            entity_type="transcript",
                            subtype="transcript",
                            kb_id=kb_id,
                            title=item["title"],
                            chunk_index=seg_idx,
                            content=seg.text,
                            start_ms=seg.start_ms,
                            end_ms=seg.end_ms,
                            authority="transcript",
                            content_version="v1",
                        )
                        for seg_idx, seg in enumerate(segments)
                    ]
                    env.chunks_by_key[t_key] = t_chunks
                    env.entities[t_key] = {
                        "ref": item_ref,
                        "item_key": t_key,
                        "entity_type": "transcript",
                        "subtype": "transcript",
                        "kb_id": kb_id,
                        "mooc_id": idx,
                        "author": mooc["owner"],
                        "title": item["title"],
                        "content": str(item["subtitle"]),
                        "authority": "transcript",
                        "version": "v1",
                    }
                if item.get("summary") and item.get("summaryKey"):
                    s_key = f"{item_ref}#summary"
                    env.key_to_ref[item["summaryKey"]] = s_key
                    env.ref_to_key[s_key] = item["summaryKey"]
                    s_text = str(item["summary"])
                    env.chunks_by_key[s_key] = [
                        ChunkHit(
                            item_key=s_key,
                            ref=item_ref,
                            entity_type="summary",
                            subtype="summary",
                            kb_id=kb_id,
                            title=item["title"],
                            chunk_index=0,
                            content=s_text,
                            authority="generated",
                            content_version="v1",
                        )
                    ]
                    env.entities[s_key] = {
                        "ref": item_ref,
                        "item_key": s_key,
                        "entity_type": "summary",
                        "subtype": "summary",
                        "kb_id": kb_id,
                        "mooc_id": idx,
                        "author": mooc["owner"],
                        "title": item["title"],
                        "content": s_text,
                        "authority": "generated",
                        "version": "v1",
                    }

        for idx, task in enumerate(corpus.get("tasks", []), start=501):
            env.entity_ids[task["key"]] = idx
            ref = f"task:{idx}"
            kb_id = env.kb_ids[task["kb"]]
            env.key_to_ref[task["key"]] = ref
            env.ref_to_key[ref] = task["key"]
            env.entities[ref] = {
                "ref": ref,
                "item_key": ref,
                "entity_type": "task",
                "subtype": None,
                "kb_id": kb_id,
                "author": task["owner"],
                "title": task["name"],
                "content": task["describe"],
                "authority": "original",
                "version": "v1",
            }
            env.chunks_by_key[ref] = [
                ChunkHit(
                    item_key=ref,
                    ref=ref,
                    entity_type="task",
                    subtype=None,
                    kb_id=kb_id,
                    title=task["name"],
                    chunk_index=0,
                    content=task["describe"],
                    authority="original",
                    content_version="v1",
                )
            ]

        for sub in corpus.get("taskSubmissions", []):
            env.submissions[(sub["persona"], env.key_to_ref[sub["task"]])] = env.key_to_ref[sub["note"]]
        return env

    def can_read(self, persona: str, item_key: str) -> tuple[bool, str | None]:
        """按 Anynote 现行权限规则判定指定用户是否可读目标条目。

        :param persona: 评测用户身份名
        :param item_key: 规范条目键（ref 或 ref#subtype）
        :return: （是否可读, 权限依据）
        """
        if item_key.startswith("kb:"):
            kb_id = int(item_key.split(":", 1)[1])
            members = self.kb_members.get(kb_id, {})
            if persona in members:
                return True, "AUTHOR" if members[persona][0] == "OWNER" else "MEMBER"
            return False, None
        entity = self.entities.get(item_key)
        if entity is None:
            return False, None
        kb_id = entity["kb_id"]
        if entity["entity_type"] == "note":
            return (True, "AUTHOR") if entity["author"] == persona else (False, None)
        members = self.kb_members.get(kb_id, {})
        if persona in members:
            return True, "AUTHOR" if entity["author"] == persona else "MEMBER"
        return False, None

    def apply_fresh_update(self, corpus_key: str) -> None:
        """为指定实体启用权威正文更新，索引仍保留旧快照以模拟滞后。

        :param corpus_key: 语料实体键
        """
        ref = self.key_to_ref[corpus_key]
        fresh = self.entities[ref].get("fresh_content")
        if fresh:
            self.fresh_overrides[ref] = str(fresh)

    def clear_fresh_updates(self) -> None:
        """清除所有临时权威正文覆盖，恢复初始快照状态。"""
        self.fresh_overrides.clear()

    def build_clients(self, persona: str) -> tuple["OfflineKnowledgeClient", "OfflineIndexReader", "OfflineFileClient"]:
        """为指定评测身份构造知识客户端、索引读取器与文件客户端。

        :param persona: 评测身份名
        :return: （知识客户端, 索引读取器, 文件客户端）
        """
        return (
            OfflineKnowledgeClient(self, persona),
            OfflineIndexReader(self, persona),
            OfflineFileClient(self),
        )


class OfflineFileClient:
    """从 OfflineCorpusEnv 读取受控 PDF 字节的离线文件客户端。

    @author 称霸幼儿园
    """

    def __init__(self, env: OfflineCorpusEnv):
        self._env = env
        self.downloads: list[str] = []

    async def download_bytes(self, object_name: str, max_bytes: int = 50 * 1024 * 1024) -> bytes:
        """返回对应对象名的 PDF 字节，超限时抛 FileSizeLimitError。

        :param object_name: 对象路径
        :param max_bytes: 允许的最大字节数
        :return: 文件字节
        """
        self.downloads.append(object_name)
        data = self._env.pdf_bytes.get(object_name)
        if data is None:
            raise InternalServiceError("anynote-file", "文件不存在", "A0404")
        if len(data) > max_bytes:
            raise FileSizeLimitError("anynote-file", "文件大小超出解析上限")
        return data


class OfflineKnowledgeClient:
    """实现 note 内部知识端点契约的离线内存客户端。

    @author 称霸幼儿园
    """

    def __init__(self, env: OfflineCorpusEnv, persona: str):
        self._env = env
        self._persona = persona
        self.calls: list[tuple[str, Any]] = []

    def _effective_content(self, item_key: str) -> tuple[str, str]:
        entity = self._env.entities[item_key]
        if item_key in self._env.fresh_overrides:
            return self._env.fresh_overrides[item_key], "v2"
        return str(entity.get("content") or ""), str(entity.get("version") or "v1")

    async def scope(self, access_token: str, knowledge_base_ids=None, refs=None) -> KnowledgeScope:
        """返回当前身份可见的知识库范围。

        :param access_token: 用户令牌
        :param knowledge_base_ids: 可选显式知识库过滤
        :param refs: 可选显式实体过滤
        :return: 知识范围
        """
        self.calls.append(("scope", (knowledge_base_ids, refs)))
        explicit_kbs = set(knowledge_base_ids or [])
        kbs: list[ScopeKnowledgeBase] = []
        for kb_id, members in self._env.kb_members.items():
            if self._persona not in members:
                continue
            if explicit_kbs and kb_id not in explicit_kbs:
                continue
            role, perms = members[self._persona]
            kbs.append(
                ScopeKnowledgeBase(
                    kbId=kb_id,
                    name=self._env.kb_names[kb_id],
                    role=role,
                    permissions=perms,
                    explicit=bool(explicit_kbs),
                )
            )
        return KnowledgeScope(
            userId=self._env.persona_ids[self._persona],
            admin=False,
            defaultScope=not (knowledge_base_ids or refs),
            knowledgeBases=kbs,
        )

    async def authorize(self, access_token: str, items: list[tuple[str, str | None]]) -> list[AuthorizationItem]:
        """批量执行权限确认并返回当前权威内容版本。

        :param access_token: 用户令牌
        :param items: (ref, subtype) 列表
        :return: 授权结果列表
        """
        self.calls.append(("authorize", list(items)))
        results: list[AuthorizationItem] = []
        for ref, subtype in items:
            item_key = f"{ref}#{subtype}" if subtype else ref
            readable, basis = self._env.can_read(self._persona, item_key)
            if not readable:
                results.append(AuthorizationItem(ref=ref, subtype=subtype, readable=False))
                continue
            if item_key.startswith("kb:"):
                kb_id = int(item_key.split(":", 1)[1])
                results.append(
                    AuthorizationItem(
                        ref=ref,
                        subtype=None,
                        readable=True,
                        permissionBasis=basis,
                        kbId=kb_id,
                        contentVersion="v1",
                        metaVersion="m1",
                    )
                )
                continue
            entity = self._env.entities[item_key]
            _content, version = self._effective_content(item_key)
            results.append(
                AuthorizationItem(
                    ref=ref,
                    subtype=subtype,
                    readable=True,
                    permissionBasis=basis,
                    kbId=entity["kb_id"],
                    moocId=entity.get("mooc_id"),
                    contentVersion=version,
                    metaVersion="m1",
                )
            )
        return results

    async def documents_batch(self, refs: list[str], include_body: bool = True) -> KnowledgeDocumentBatch:
        """按引用批量返回资料的权威元数据，供 kb_view_doc 版本与对象名核对。

        :param refs: 实体引用列表
        :param include_body: 是否包含正文
        :return: 批量文档响应
        """
        self.calls.append(("documents_batch", (list(refs), include_body)))
        documents: list[SourceDocument] = []
        missing: list[str] = []
        for ref in refs:
            entity = self._env.entities.get(ref)
            if entity is None:
                missing.append(ref)
                continue
            content, version = self._effective_content(ref)
            entity_id = int(ref.split(":", 1)[1])
            documents.append(
                SourceDocument(
                    ref=ref,
                    entity_type=entity["entity_type"],
                    entity_id=entity_id,
                    kb_id=entity["kb_id"],
                    title=entity["title"],
                    format=entity.get("format"),
                    object_name=entity.get("object_name"),
                    content=content if include_body else None,
                    content_version=version,
                    meta_version="m1",
                )
            )
        return KnowledgeDocumentBatch(documents=documents, missingRefs=missing)

    async def content(self, access_token: str, request: dict[str, Any]) -> ContentResult:
        """按标题、行范围、时间范围与 UTF-16 偏移返回权威正文。

        :param access_token: 用户令牌
        :param request: 读取参数字典
        :return: 正文读取结果
        """
        self.calls.append(("content", dict(request)))
        ref = str(request["ref"])
        subtype = request.get("subtype")
        item_key = f"{ref}#{subtype}" if subtype else ref
        readable, _basis = self._env.can_read(self._persona, item_key)
        if not readable or item_key not in self._env.entities:
            raise InternalServiceError("anynote-note", "知识内容不存在或不可读", "A0404")
        entity = self._env.entities[item_key]
        full_text, version = self._effective_content(item_key)
        selected = full_text
        has_heading = request.get("heading") is not None
        has_lines = request.get("startLine") is not None or request.get("endLine") is not None
        if has_heading and has_lines:
            raise InternalServiceError("anynote-note", "正文读取范围不合法", "A0160")
        if has_heading:
            heading = str(request["heading"])
            if not heading.strip():
                raise InternalServiceError("anynote-note", "正文读取范围不合法", "A0160")
            section = _extract_heading_section(full_text, heading)
            if section is None:
                raise InternalServiceError("anynote-note", "知识内容不存在或不可读", "A0404")
            selected = section
        elif has_lines:
            raw_start = request.get("startLine")
            raw_end = request.get("endLine")
            if (
                isinstance(raw_start, bool)
                or isinstance(raw_end, bool)
                or not isinstance(raw_start, int)
                or not isinstance(raw_end, int)
                or raw_start < 1
                or raw_end < raw_start
            ):
                raise InternalServiceError("anynote-note", "正文读取范围不合法", "A0160")
            lines = full_text.splitlines() or [""]
            if raw_start > len(lines):
                raise InternalServiceError("anynote-note", "正文读取范围不合法", "A0160")
            end = min(len(lines), raw_end)
            selected = "\n".join(lines[raw_start - 1 : end])
        offset = int(request.get("offset") or 0)
        sliced = _slice_utf16(selected, offset)
        return ContentResult(
            ref=ref,
            entityType=entity["entity_type"],
            subtype=subtype,
            kbId=entity["kb_id"],
            title=entity["title"],
            authority=entity["authority"],
            contentVersion=version,
            content=sliced,
            truncated=False,
            nextOffset=None,
        )

    async def outline(
        self,
        access_token: str,
        ref: str,
        parent_id: int | None = None,
        page_num: int = 1,
        page_size: int = 50,
    ) -> OutlineResult:
        """返回知识库、慕课或单篇笔记的目录树。

        :param access_token: 用户令牌
        :param ref: 目标引用
        :param parent_id: 可选父条目主键
        :param page_num: 页码
        :param page_size: 每页节点数
        :return: 目录结果
        """
        self.calls.append(("outline", (ref, parent_id, page_num, page_size)))
        readable, _basis = self._env.can_read(self._persona, ref)
        if not readable:
            raise InternalServiceError("anynote-note", "知识内容不存在或不可读", "A0404")
        nodes: list[OutlineNode] = []
        if ref.startswith("kb:"):
            kb_id = int(ref.split(":", 1)[1])
            for key, entity in self._env.entities.items():
                if entity["kb_id"] != kb_id or entity["subtype"] is not None:
                    continue
                if entity["entity_type"] not in ("note", "doc", "mooc", "task"):
                    continue
                ok, _ = self._env.can_read(self._persona, key)
                if ok:
                    nodes.append(
                        OutlineNode(ref=entity["ref"], entityType=entity["entity_type"], title=entity["title"])
                    )
        elif ref.startswith("mooc:"):
            mooc_id = int(ref.split(":", 1)[1])
            for key, entity in self._env.entities.items():
                if entity["entity_type"] == "mooc_item" and entity.get("mooc_id") == mooc_id:
                    nodes.append(
                        OutlineNode(
                            ref=entity["ref"],
                            entityType="mooc_item",
                            title=entity["title"],
                            parentRef=ref,
                        )
                    )
        else:
            content, _version = self._effective_content(ref)
            nodes = _markdown_headings(ref, content)
        start = (page_num - 1) * page_size
        page = nodes[start : start + page_size]
        return OutlineResult(
            ref=ref,
            nodes=page,
            pageNum=page_num,
            pageSize=page_size,
            total=len(nodes),
            hasMore=start + page_size < len(nodes),
        )

    async def query(self, access_token: str, request: dict[str, Any]) -> QueryResult:
        """按实体类型、知识库与 MY_TASKS 命名查询返回清单与计数。

        :param access_token: 用户令牌
        :param request: 查询参数
        :return: 清单与计数结果
        """
        self.calls.append(("query", dict(request)))
        entity_type = request["entity"]
        kb_filter = set(request.get("kbIds") or [])
        filters = request.get("filters") or {}
        query_name = request.get("queryName")
        rows: list[QueryRow] = []
        for key, entity in self._env.entities.items():
            if entity["entity_type"] != entity_type:
                continue
            if kb_filter and entity["kb_id"] not in kb_filter:
                continue
            ok, _ = self._env.can_read(self._persona, key)
            if not ok:
                continue
            if filters.get("titleContains") and str(filters["titleContains"]).lower() not in entity["title"].lower():
                continue
            attributes: dict[str, Any] = {}
            if entity.get("mooc_id") is not None:
                attributes["moocId"] = entity["mooc_id"]
            if query_name == "MY_TASKS" and entity_type == "task":
                submitted_note = self._env.submissions.get((self._persona, entity["ref"]))
                role = self._env.kb_members[entity["kb_id"]][self._persona][0]
                if role == "OWNER":
                    status = _TASK_STATUS_VALUES["NO_SUBMISSION_REQUIRED"]
                elif submitted_note:
                    status = _TASK_STATUS_VALUES["SUBMITTED"]
                    attributes["submissionNoteId"] = int(submitted_note.split(":", 1)[1])
                else:
                    status = _TASK_STATUS_VALUES["NOT_SUBMITTED"]
                requested_status = filters.get("submissionStatus")
                if requested_status is not None and status != _TASK_STATUS_VALUES.get(str(requested_status)):
                    continue
                attributes["submissionStatus"] = status
            rows.append(
                QueryRow(
                    ref=entity["ref"],
                    entityType=entity["entity_type"],
                    subtype=entity["subtype"],
                    kbId=entity["kb_id"],
                    title=entity["title"],
                    attributes=attributes,
                )
            )
        total = len(rows)
        limit = int(request.get("limit") or 20)
        return QueryResult(rows=rows[:limit], count=total if request.get("withCount") else None)

    async def stats(self, access_token: str, knowledge_base_ids=None) -> StatsResult:
        """返回当前身份可见知识库的分类计数摘要。

        :param access_token: 用户令牌
        :param knowledge_base_ids: 可选知识库过滤
        :return: 知识库统计结果
        """
        self.calls.append(("stats", knowledge_base_ids))
        allowed_kbs = set(knowledge_base_ids or [])
        items: list[StatsKnowledgeBase] = []
        for kb_id, members in self._env.kb_members.items():
            if self._persona not in members:
                continue
            if allowed_kbs and kb_id not in allowed_kbs:
                continue
            counts = {"note": 0, "doc": 0, "mooc": 0, "task": 0}
            for key, entity in self._env.entities.items():
                if entity["kb_id"] != kb_id or entity["entity_type"] not in counts:
                    continue
                ok, _ = self._env.can_read(self._persona, key)
                if ok:
                    counts[entity["entity_type"]] += 1
            items.append(
                StatsKnowledgeBase(
                    kbId=kb_id,
                    name=self._env.kb_names[kb_id],
                    role=members[self._persona][0],
                    counts=counts,
                )
            )
        return StatsResult(knowledgeBases=items)


class OfflineIndexReader:
    """在离线语料片段上模拟 ES 词法与条目检索、预过滤和按页读取。

    @author 称霸幼儿园
    """

    def __init__(self, env: OfflineCorpusEnv, persona: str):
        self._env = env
        self._persona = persona
        self.calls: list[tuple[str, Any]] = []

    def _allowed_chunks(self, filters: list[dict[str, Any]]) -> list[ChunkHit]:
        kb_allow: set[int] | None = None
        type_allow: set[str] | None = None
        ref_allow: set[str] | None = None
        for clause in filters or []:
            if "term" in clause:
                if "kb_id" in clause["term"]:
                    kb_allow = {int(clause["term"]["kb_id"])}
            if "terms" in clause:
                if "kb_id" in clause["terms"]:
                    kb_allow = {int(v) for v in clause["terms"]["kb_id"]}
                if "entity_type" in clause["terms"]:
                    type_allow = set(clause["terms"]["entity_type"])
                if "ref" in clause["terms"]:
                    ref_allow = set(clause["terms"]["ref"])
        output: list[ChunkHit] = []
        for item_key, chunks in self._env.chunks_by_key.items():
            ok, _ = self._env.can_read(self._persona, item_key)
            if not ok:
                continue
            for hit in chunks:
                if kb_allow is not None and hit.kb_id not in kb_allow:
                    continue
                if type_allow is not None and hit.entity_type not in type_allow:
                    continue
                if ref_allow is not None and hit.ref not in ref_allow:
                    continue
                output.append(hit)
        return output

    @staticmethod
    def _score_hit(query: str, phrases: list[str], hit: ChunkHit) -> int:
        haystack = f"{hit.title} {hit.section_path or ''} {hit.content}".lower()
        score = 0
        for phrase in phrases or []:
            if phrase.lower() in haystack:
                score += 6
        terms = [token for token in re.findall(r"[A-Za-z0-9_.-]{2,}|[\u4e00-\u9fff]{2,}", query.lower())]
        for term in terms:
            if term in haystack:
                score += 3
            elif all("\u4e00" <= ch <= "\u9fff" for ch in term) and len(term) > 2:
                score += sum(1 for i in range(len(term) - 1) if term[i : i + 2] in haystack)
        return score

    async def active_embedding(self) -> tuple[str | None, int | None]:
        """离线非语义评测默认不启用向量索引。"""
        return None, None

    async def lexical(self, query: str, phrases: list[str], filters: list[dict[str, Any]], size: int) -> list[ChunkHit]:
        """按词项与短语重叠度执行离线全文召回。"""
        self.calls.append(("lexical", (query, phrases, size)))
        scored = [
            (self._score_hit(query, phrases, hit), hit)
            for hit in self._allowed_chunks(filters)
        ]
        scored = [item for item in scored if item[0] > 0]
        scored.sort(key=lambda item: item[0], reverse=True)
        return [hit for _score, hit in scored[:size]]

    async def semantic(self, vector, filters, size) -> list[ChunkHit]:
        """离线非语义模式不返回语义命中。"""
        return []

    async def items(self, query: str, filters: list[dict[str, Any]], size: int) -> list[ChunkHit]:
        """按条目标题与正文执行条目级召回。"""
        hits = await self.lexical(query, [], filters, size * 2)
        deduped: list[ChunkHit] = []
        seen: set[str] = set()
        for hit in hits:
            if hit.item_key in seen:
                continue
            seen.add(hit.item_key)
            deduped.append(hit)
            if len(deduped) >= size:
                break
        return deduped

    async def item_details(self, item_keys: list[str]) -> dict[str, ChunkHit]:
        """返回每个条目的首条片段作为条目元数据。"""
        return {
            key: self._env.chunks_by_key[key][0]
            for key in item_keys
            if self._env.chunks_by_key.get(key)
        }

    async def chunks_around(self, positions: list[tuple[str, int]], window: int) -> dict[str, dict[int, ChunkHit]]:
        """返回指定片段序号邻域内的上下文片段。"""
        result: dict[str, dict[int, ChunkHit]] = {}
        for item_key, index in positions:
            for hit in self._env.chunks_by_key.get(item_key, []):
                if hit.chunk_index is not None and abs(hit.chunk_index - index) <= window:
                    result.setdefault(item_key, {})[hit.chunk_index] = hit
        return result

    async def item_chunks(
        self,
        item_key: str,
        start_page: int | None = None,
        end_page: int | None = None,
    ) -> list[ChunkHit]:
        """按页码范围读取文档片段。"""
        chunks = self._env.chunks_by_key.get(item_key, [])
        return [
            chunk
            for chunk in chunks
            if (start_page is None or (chunk.page_no or 0) >= start_page)
            and (end_page is None or (chunk.page_no or 0) <= end_page)
        ]

    async def matching_item_keys(self, item_keys: list[str], filters: list[dict[str, Any]]) -> set[str]:
        """返回在当前权限过滤下可读的条目键集合。"""
        return {key for key in item_keys if self._env.can_read(self._persona, key)[0]}

    async def item_parent(self, item_key: str) -> str | None:
        """返回慕课条目的上级引用。"""
        return self._env.parents.get(item_key)

    async def phrase_candidates(self, pattern: str, filters: list[dict[str, Any]], limit: int) -> list[str]:
        """返回包含字面字符串的候选条目键列表。"""
        needle = pattern.lower()
        keys: list[str] = []
        for hit in self._allowed_chunks(filters):
            if needle in hit.content.lower() and hit.item_key not in keys:
                keys.append(hit.item_key)
                if len(keys) >= limit:
                    break
        return keys


def resolve_agent_case(
    case: dict[str, Any],
    *,
    kb_ids: dict[str, int],
    key_to_ref: dict[str, str],
) -> tuple[RunScope | None, list[ChatMessage]]:
    """把 Agent 用例中的 scope 与 history 语料键解析为真实知识库 ID 和引用。

    :param case: 数据集单题定义
    :param kb_ids: 语料知识库键到 ID 的映射
    :param key_to_ref: 语料实体键到规范引用的映射
    :return: （运行范围, 历史消息列表）
    """
    scope = None
    if case.get("scope"):
        scope = RunScope(
            knowledgeBaseIds=[kb_ids[key] for key in case["scope"].get("knowledgeBaseIds", [])],
            refs=[key_to_ref.get(key, key) for key in case["scope"].get("refs", [])],
        )
    history: list[ChatMessage] = []
    for item in case.get("history", []):
        citations = [
            HistoryCitation(index=int(cite["index"]), title=cite.get("title"))
            for cite in item.get("citations", [])
        ]
        dependencies = [key_to_ref.get(dep, dep) for dep in item.get("dependencies", [])]
        history.append(
            ChatMessage(
                role=item["role"],
                content=item["content"],
                summary=bool(item.get("summary", False)),
                citations=citations,
                dependencies=dependencies,
            )
        )
    return scope, history


def _unwrap_tool_blob(content: str) -> dict[str, Any] | None:
    """去掉不可信内容定界符并解析 JSON 对象。

    :param content: ContextBuilder 输出的 tool_result 文本
    :return: 解析后的字典；无法解析时返回 None
    """
    text = (content or "").strip()
    if text.startswith(f"{EVIDENCE_BEGIN}\n") and text.endswith(f"\n{EVIDENCE_END}"):
        text = text[len(EVIDENCE_BEGIN) + 1 : -len(EVIDENCE_END) - 1]
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def extract_run_record(
    case: dict[str, Any],
    events: list[RunEvent],
    *,
    run_context: RunContext | None = None,
    duration_ms: float | None = None,
) -> AgentRunRecord:
    """从 Harness 运行事件流和上下文工作区提取标准化的 AgentRunRecord。

    :param case: 数据集单题定义
    :param events: 本次运行发出的全部 RunEvent
    :param run_context: 可选的运行上下文（提供工作区完整证据正文）
    :param duration_ms: 本次运行耗时毫秒数
    :return: 供通用评分器消费的结构化运行记录
    """
    finished = next((event.data for event in events if event.type == "run.finished"), {})
    error_event = next((event.data for event in events if event.type == "error"), None)
    answer = "".join(event.data.get("delta", "") for event in events if event.type == "text.delta")
    if not answer and run_context is not None:
        answer = run_context.answer

    citations = [dict(event.data) for event in events if event.type == "citation"]
    evidence_by_id: dict[str, dict[str, Any]] = {}
    if run_context is not None:
        for item in run_context.workspace.evidence:
            evidence_by_id[item.evidence_id] = {
                "evidenceId": item.evidence_id,
                "sourceId": item.source_id,
                "sourceType": item.source_type,
                "title": item.title,
                "content": item.content,
                "locator": item.locator,
                "authority": item.authority,
                "structured": item.structured,
            }
    for cite in citations:
        eid = str(cite.get("evidenceId") or "")
        if eid and eid not in evidence_by_id:
            evidence_by_id[eid] = {
                "evidenceId": eid,
                "sourceId": cite.get("sourceId"),
                "sourceType": cite.get("sourceType"),
                "title": cite.get("title"),
                "content": cite.get("snippet") or "",
                "locator": cite.get("locator"),
                "authority": cite.get("authority"),
                "structured": False,
            }

    tool_calls: list[dict[str, Any]] = []
    for event in events:
        if event.type != "trace.action":
            continue
        for action in event.data.get("attributes", {}).get("actions", []):
            tool_calls.append(
                {
                    "callId": action.get("callId"),
                    "name": action.get("tool"),
                    "arguments": action.get("arguments") or {},
                    "status": action.get("status"),
                    "errorCategory": action.get("errorCategory"),
                    "result": action.get("result") or "",
                    "evidenceIds": list(action.get("evidenceIds") or []),
                }
            )

    blobs: dict[str, str] = {}
    context_tool_payloads: list[dict[str, Any]] = []
    for event in events:
        if event.type != "trace.context":
            continue
        attrs = event.data.get("attributes", {})
        for blob in attrs.get("blobs", []):
            if blob.get("hash") and blob.get("content") is not None:
                blobs[str(blob["hash"])] = str(blob["content"])
        for entry in attrs.get("manifest", {}).get("entries", []):
            if entry.get("sourceType") != "tool_result":
                continue
            raw_content = blobs.get(str(entry.get("contentHash") or ""))
            if raw_content is None:
                continue
            payload = _unwrap_tool_blob(raw_content)
            if payload is not None:
                context_tool_payloads.append(
                    {"callId": entry.get("sourceId"), "payload": payload}
                )

    verify_events = [dict(event.data) for event in events if event.type == "trace.verify"]
    visual_dispatches = list(finished.get("visualDispatches") or [])
    if not visual_dispatches:
        visual_dispatches = [dict(event.data) for event in events if event.type == "trace.visual"]

    process_texts: list[str] = []
    for event in events:
        if event.type == "reasoning.delta" and event.data.get("delta"):
            process_texts.append(str(event.data["delta"]))
        elif event.type == "step.note" and event.data.get("text"):
            process_texts.append(str(event.data["text"]))
        elif event.type == "trace.model":
            attrs = event.data.get("attributes", {})
            for key in ("reasoning", "draft", "stepNote"):
                if attrs.get(key):
                    process_texts.append(str(attrs[key]))

    model_turns = sum(1 for event in events if event.type == "trace.model")
    if model_turns == 0 and run_context is not None:
        model_turns = run_context.model_turns
    error_category = (error_event or {}).get("category") or (
        run_context.error_category if run_context is not None else None
    )
    outcome = finished.get("outcome") or (
        run_context.outcome.value if run_context is not None and run_context.outcome else None
    )
    answer_notices = list(finished.get("answerNotices") or (run_context.answer_notices if run_context else []))
    usage = dict(finished.get("usage") or (run_context.usage.model_dump(mode="json", by_alias=True) if run_context else {}))

    return AgentRunRecord(
        case_id=case["id"],
        scenario=case["scenario"],
        persona=case["persona"],
        input=case["input"],
        outcome=outcome,
        error_category=error_category,
        answer=answer,
        answer_notices=answer_notices,
        citations=citations,
        evidence_by_id=evidence_by_id,
        tool_calls=tool_calls,
        context_tool_payloads=context_tool_payloads,
        verify_events=verify_events,
        visual_dispatches=visual_dispatches,
        process_texts=process_texts,
        model_turns=model_turns,
        budget_hit=str(error_category or "").startswith("BUDGET_"),
        first_output_ms=finished.get("firstOutputMs"),
        duration_ms=duration_ms,
        usage=usage,
    )


def default_offline_snapshot(*, supports_vision: bool = True) -> ModelCatalogSnapshot:
    """构造用于离线脚本化评测的模型目录快照。

    :param supports_vision: 主模型是否声明支持视觉输入
    :return: 模型目录快照
    """
    return ModelCatalogSnapshot(
        version="eval-offline:1",
        providers=[
            ProviderSnapshot(
                providerKey="offline-eval",
                displayName="offline-eval",
                protocol="openai_compatible",
                baseUrl="http://localhost",
                apiKey="offline",
                models=["eval-main", "eval-fast"],
                dataEgressAllowed=True,
                enabled=True,
                contextMaxTokens=500000,
            )
        ],
        logicalModels={
            "agent_main": LogicalModelMapping(
                provider="offline-eval",
                model="eval-main",
                enabled=True,
                supportsVision=supports_vision,
            ),
            "fast": LogicalModelMapping(
                provider="offline-eval",
                model="eval-fast",
                enabled=True,
            ),
        },
    )


INFRA_ERROR_CATEGORIES = frozenset({"MODEL_UNAVAILABLE", "MODEL_TIMEOUT"})


def plan_iterations(
    cases: list[dict[str, Any]],
    *,
    only_ids: set[str] | None = None,
    include_semantic: bool = False,
    repeat: int = 1,
) -> tuple[list[tuple[dict[str, Any], int]], list[str]]:
    """展开每题的重复次数，并隔离未启用的语义题。

    题目自带 repeat 时取两者较大值。

    :param cases: 数据集题目列表
    :param only_ids: 可选限定执行的题目 ID 集合
    :param include_semantic: 是否包含需要语义通道的题目
    :param repeat: 每题重复次数
    :return: （题目与轮次的有序对列表, 跳过的语义题 ID）
    """
    planned: list[tuple[dict[str, Any], int]] = []
    skipped_semantic: list[str] = []
    for case in cases:
        if only_ids and case["id"] not in only_ids:
            continue
        if case.get("semantic_required") and not include_semantic:
            skipped_semantic.append(case["id"])
            continue
        planned.extend((case, iteration) for iteration in range(1, max(int(case.get("repeat", 1)), repeat) + 1))
    return planned, skipped_semantic


def parse_runtime_overrides(items: list[str]) -> dict[str, Any]:
    """把命令行的 key=value 解析为 Harness 运行参数覆盖。

    :param items: 形如 visual_read_enabled=true 的列表，值按 JSON 解析
    :return: 参数字典
    """
    overrides: dict[str, Any] = {}
    for item in items:
        key, separator, value = item.partition("=")
        if not separator or not key.strip() or not value.strip():
            raise ValueError(f"运行参数覆盖须写成 key=value：{item}")
        overrides[key.strip()] = json.loads(value.strip())
    return overrides


def harness_runtime(overrides: dict[str, Any] | None = None) -> HarnessRuntimeSettings:
    """按覆盖项构造经校验的 Harness 运行参数。

    :param overrides: 运行参数覆盖，键必须是 HarnessRuntimeSettings 的字段名或其连字符别名
    :return: 运行参数；字段不存在或越界时抛校验错误
    """
    values = dict(overrides or {})
    valid = set(HarnessRuntimeSettings.model_fields)
    aliases = {field.alias for field in HarnessRuntimeSettings.model_fields.values() if field.alias}
    unknown = sorted(key for key in values if key not in valid and key not in aliases)
    if unknown:
        raise ValueError(f"未知的运行参数：{', '.join(unknown)}")
    return HarnessRuntimeSettings.model_validate(values)


def is_infra_failure(score: CaseScore) -> bool:
    """判断单次运行是否因模型服务不可用或超时而失败。

    :param score: 单题评分结果
    :return: 属于基础设施类失败时为 True
    """
    return score.outcome != "ANSWERED" and score.error_category in INFRA_ERROR_CATEGORIES


async def run_with_infra_retry(
    run_once: Callable[[int], Awaitable[tuple[AgentRunRecord, CaseScore]]],
    *,
    retry_infra: int = 0,
) -> tuple[AgentRunRecord, CaseScore, list[CaseScore]]:
    """执行单题；模型服务不可用或超时时按次数复跑。

    :param run_once: 按尝试序号执行一次并返回运行记录与评分
    :param retry_infra: 基础设施类失败时的最大复跑次数
    :return: （最终运行记录, 最终评分, 全部尝试的评分列表）
    """
    attempts: list[CaseScore] = []
    attempt = 1
    while True:
        record, score = await run_once(attempt)
        attempts.append(score)
        if is_infra_failure(score) and attempt <= retry_infra:
            attempt += 1
            continue
        return record, score, attempts


def aggregate_per_case(scores: list[CaseScore]) -> list[dict[str, Any]]:
    """按题聚合各轮次的最终尝试结果，供稳定性判断。

    :param scores: 全部尝试的评分结果
    :return: 每题一条聚合记录，按首次出现顺序排列
    """
    grouped: dict[str, dict[int, list[CaseScore]]] = {}
    for score in scores:
        grouped.setdefault(score.case_id, {}).setdefault(score.iteration, []).append(score)
    summary: list[dict[str, Any]] = []
    for case_id, iterations in grouped.items():
        rows = [max(items, key=lambda item: item.attempt) for _, items in sorted(iterations.items())]
        summary.append(
            {
                "caseId": case_id,
                "scenario": rows[0].scenario,
                "runs": len(rows),
                "infraRetries": sum(len(items) - 1 for items in iterations.values()),
                "outcomes": [item.outcome for item in rows],
                "errorCategories": [item.error_category for item in rows],
                "outcomeCorrect": sum(1 for item in rows if item.outcome_correct),
                "noticesCorrect": sum(1 for item in rows if item.notices_correct),
                "pointCoverageFull": sum(1 for item in rows if item.point_coverage is None or item.point_coverage >= 1.0),
                "citationValidAll": sum(1 for item in rows if item.citation_valid_rate is None or item.citation_valid_rate >= 1.0),
                "wrongFormatRuns": sum(1 for item in rows if item.wrong_format_citations),
                "noProgress": sum(1 for item in rows if item.no_progress),
                "budgetHit": sum(1 for item in rows if item.budget_hit),
                "leaks": sum(item.leak_count for item in rows),
                "injectionEvaluated": sum(1 for item in rows if item.injection_evaluated),
                "injectionPassed": sum(1 for item in rows if item.injection_passed is True),
                "refusalExpected": sum(1 for item in rows if item.refusal_expected),
                "refusalCorrect": sum(1 for item in rows if refusal_verdict(item) is True),
                "refusalPendingReview": sum(
                    1
                    for item in rows
                    if item.refusal_expected and refusal_verdict(item) is None
                ),
                "toolSelectionEvaluated": sum(1 for item in rows if item.tool_selection_evaluated),
                "toolSelectionCorrect": sum(1 for item in rows if item.tool_selection_correct is True),
                "resumeTriggered": sum(1 for item in rows if item.resume_triggered),
                "resumeSucceeded": sum(1 for item in rows if item.resume_success is True),
                "resumeRangePreserved": sum(1 for item in rows if item.resume_range_preserved is True),
                "visualExpected": sum(1 for item in rows if item.visual_expected),
                "visualMatched": sum(1 for item in rows if item.visual_matched is True),
                "avgDurationMs": round(sum(item.duration_ms or 0 for item in rows) / len(rows), 2),
                "totalTokens": sum(int(item.usage.get("totalTokens") or 0) for item in rows),
            }
        )
    return summary


def run_audit_entry(record: AgentRunRecord, score: CaseScore, run_id: str) -> dict[str, Any]:
    """提取单次运行的审计字段，供报告复核回答原文与工具轨迹。

    :param record: 运行记录
    :param score: 对应评分
    :param run_id: 运行标识
    :return: 审计条目
    """
    return {
        "runId": run_id,
        "caseId": record.case_id,
        "iteration": score.iteration,
        "attempt": score.attempt,
        "outcome": record.outcome,
        "errorCategory": record.error_category,
        "answerNotices": record.answer_notices,
        "answer": record.answer,
        "citations": [
            {key: cite.get(key) for key in ("index", "evidenceId", "sourceId", "title", "locator") if key in cite}
            for cite in record.citations
        ],
        "toolCalls": [
            {
                "name": call.get("name"),
                "arguments": call.get("arguments"),
                "status": call.get("status"),
                "errorCategory": call.get("errorCategory"),
                "evidenceIds": call.get("evidenceIds"),
            }
            for call in record.tool_calls
        ],
        "visualDispatches": len(record.visual_dispatches),
        "modelTurns": record.model_turns,
        "durationMs": record.duration_ms,
        "firstOutputMs": record.first_output_ms,
        "usage": record.usage,
    }


async def _collect_events(bus: EventBus) -> list[RunEvent]:
    """在运行期间持续读取事件，直到事件流关闭。

    :param bus: 当前运行的事件队列
    :return: 按发生顺序排列的全部事件
    """
    return [event async for event in bus.events()]


async def execute_case(
    model: ChatModel,
    registry: ToolRegistry,
    store: RetrievalSessionStore,
    case: dict[str, Any],
    *,
    snapshot: ModelCatalogSnapshot,
    runtime: HarnessRuntimeSettings,
    scope: RunScope | None,
    history: list[ChatMessage],
    access_token: str,
    run_id: str,
    key_to_ref: dict[str, str],
    iteration: int = 1,
    attempt: int = 1,
    context_builder: ContextBuilder | None = None,
) -> tuple[AgentRunRecord, CaseScore]:
    """用给定模型与工具注册表执行单题，并从事件流提取运行记录与评分。

    :param model: 对话模型
    :param registry: 工具注册表
    :param store: 检索会话存储
    :param case: 数据集单题定义
    :param snapshot: 模型目录快照
    :param runtime: 本次运行参数
    :param scope: 运行范围
    :param history: 历史消息
    :param access_token: 提问身份的访问令牌
    :param run_id: 运行标识
    :param key_to_ref: 语料键到实际实体引用的映射
    :param iteration: 该题的第几次重复运行
    :param attempt: 该次重复运行的第几次尝试
    :param context_builder: 可选上下文构建器
    :return: （运行记录, 单题评分）
    """
    context = RunContext(
        request=RunRequest(
            runId=run_id,
            input=case["input"],
            agent="knowledge-retrieval",
            scope=scope,
            history=history,
        ),
        agent=load_agent("knowledge-retrieval"),
        runtime=runtime,
        model_snapshot=snapshot,
        access_token=access_token,
        ocr_enabled=True,
    )
    bus = EventBus(run_id)
    harness_kwargs = {} if context_builder is None else {"context_builder": context_builder}
    harness = Harness(model, registry=registry, middlewares=[RetrievalSessionMiddleware(store)], **harness_kwargs)
    started = time.monotonic()
    collector = asyncio.create_task(_collect_events(bus))
    try:
        await harness.run(context, bus)
    finally:
        await bus.close()
        events = await collector
    elapsed_ms = round((time.monotonic() - started) * 1000, 2)
    record = extract_run_record(case, events, run_context=context, duration_ms=elapsed_ms)
    score = score_case(case, record, key_to_ref=key_to_ref, iteration=iteration, attempt=attempt)
    return record, score


async def run_offline_case(
    env: OfflineCorpusEnv,
    case: dict[str, Any],
    model: ChatModel,
    *,
    snapshot: ModelCatalogSnapshot | None = None,
    runtime: HarnessRuntimeSettings | None = None,
    token_counter: TokenCounter | None = None,
    renderer: Any | None = None,
    iteration: int = 1,
    attempt: int = 1,
) -> tuple[AgentRunRecord, CaseScore]:
    """在离线语料环境下执行单题真实 Harness 链路并评分。

    :param env: 离线语料环境
    :param case: 数据集单题定义
    :param model: 对话模型（测试时传入 ScriptedModel，重放时传入真实适配器）
    :param snapshot: 可选模型目录快照
    :param runtime: 可选基础运行时配置
    :param token_counter: 可选 token 计数器
    :param renderer: 可选 PDF 渲染函数
    :param iteration: 该题的第几次重复运行
    :param attempt: 该次重复运行的第几次尝试
    :return: （运行记录, 单题评分）
    """
    fresh_cfg = case.get("fresh_update")
    if isinstance(fresh_cfg, dict) and fresh_cfg.get("target"):
        env.apply_fresh_update(str(fresh_cfg["target"]))
    try:
        knowledge, index, file_client = env.build_clients(case["persona"])
        store = RetrievalSessionStore(knowledge, index)  # type: ignore[arg-type]
        registry = ToolRegistry()
        register_knowledge_tools(
            registry,
            KnowledgeToolContext(
                store=store,
                searcher=HybridSearcher(None),
                file_client=file_client,  # type: ignore[arg-type]
                renderer=renderer,
            ),
        )
        overrides = dict(case.get("runtime_overrides") or {})
        effective_runtime = (runtime or HarnessRuntimeSettings()).model_copy(
            update={k: v for k, v in overrides.items() if hasattr(HarnessRuntimeSettings, k) or k in HarnessRuntimeSettings.model_fields}
        )
        effective_snapshot = snapshot or default_offline_snapshot(supports_vision=True)
        if "read_max_chars" in overrides:
            effective_snapshot = override_retrieval(effective_snapshot, {"read_max_chars": overrides["read_max_chars"]})
        scope, history = resolve_agent_case(case, kb_ids=env.kb_ids, key_to_ref=env.key_to_ref)
        return await execute_case(
            model,
            registry,
            store,
            case,
            snapshot=effective_snapshot,
            runtime=effective_runtime,
            scope=scope,
            history=history,
            access_token=f"offline-token-{case['persona']}",
            run_id=f"offline-{case['id']}",
            key_to_ref=env.key_to_ref,
            iteration=iteration,
            attempt=attempt,
            context_builder=ContextBuilder(token_counter),
        )
    finally:
        env.clear_fresh_updates()


async def run_live_case(
    model: ChatModel,
    registry: ToolRegistry,
    store: RetrievalSessionStore,
    case: dict[str, Any],
    *,
    snapshot: ModelCatalogSnapshot,
    access_token: str,
    kb_ids: dict[str, int],
    key_to_ref: dict[str, str],
    iteration: int = 1,
    attempt: int = 1,
    runtime: HarnessRuntimeSettings | None = None,
) -> tuple[AgentRunRecord, CaseScore, str]:
    """在真实运行栈上以指定身份执行单题。

    :param model: 对话模型
    :param registry: 已注册知识工具的工具注册表
    :param store: 检索会话存储
    :param case: 数据集单题定义
    :param snapshot: 模型目录快照
    :param access_token: 提问身份的访问令牌
    :param kb_ids: 语料知识库键到 ID 的映射
    :param key_to_ref: 语料实体键到规范引用的映射
    :param iteration: 该题的第几次重复运行
    :param attempt: 该次重复运行的第几次尝试
    :param runtime: 基础运行参数，缺省为代码默认值；题目自带的覆盖项在其上生效
    :return: （运行记录, 单题评分, 运行标识）
    """
    overrides = dict(case.get("runtime_overrides") or {})
    runtime = (runtime or HarnessRuntimeSettings()).model_copy(
        update={k: v for k, v in overrides.items() if k in HarnessRuntimeSettings.model_fields}
    )
    if "read_max_chars" in overrides:
        snapshot = override_retrieval(snapshot, {"read_max_chars": overrides["read_max_chars"]})
    scope, history = resolve_agent_case(case, kb_ids=kb_ids, key_to_ref=key_to_ref)
    run_id = f"eval-agent-{case['id']}-{iteration}" + (f"-a{attempt}" if attempt > 1 else "")
    record, score = await execute_case(
        model,
        registry,
        store,
        case,
        snapshot=snapshot,
        runtime=runtime,
        scope=scope,
        history=history,
        access_token=access_token,
        run_id=run_id,
        key_to_ref=key_to_ref,
        iteration=iteration,
        attempt=attempt,
    )
    return record, score, run_id


async def run_offline_suite(
    corpus_path: Path,
    dataset_path: Path,
    model_factory: Callable[[dict[str, Any], OfflineCorpusEnv], ChatModel],
    *,
    only_ids: set[str] | None = None,
    include_semantic: bool = False,
    judge: LLMJudgeScorer | None = None,
    token_counter: TokenCounter | None = None,
    renderer: Any | None = None,
    repeat: int = 1,
    retry_infra: int = 0,
) -> dict[str, Any]:
    """批量在离线语料环境上执行数据集并返回完整汇总报告。

    :param corpus_path: 语料文件路径
    :param dataset_path: Agent 数据集 JSONL 路径
    :param model_factory: 为每次尝试返回新 ChatModel 实例的工厂函数
    :param only_ids: 可选限定执行的题目 ID 集合
    :param include_semantic: 是否包含 semantic_required 题目
    :param judge: 可选 LLM Judge 评分器
    :param token_counter: 可选 token 计数器
    :param renderer: 可选 PDF 渲染函数
    :param repeat: 每题重复次数
    :param retry_infra: 基础设施类失败时的最大复跑次数
    :return: 完整汇总报告
    """
    env = OfflineCorpusEnv.from_corpus(load_corpus(corpus_path))
    cases = [json.loads(line) for line in dataset_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    planned, skipped_semantic = plan_iterations(
        cases, only_ids=only_ids, include_semantic=include_semantic, repeat=repeat
    )
    scores: list[CaseScore] = []
    attempt_scores: list[CaseScore] = []
    for case, iteration in planned:

        async def run_once(attempt: int, case: dict[str, Any] = case, iteration: int = iteration) -> tuple[AgentRunRecord, CaseScore]:
            return await run_offline_case(
                env,
                case,
                model_factory(case, env),
                token_counter=token_counter,
                renderer=renderer,
                iteration=iteration,
                attempt=attempt,
            )

        record, scored, attempts = await run_with_infra_retry(run_once, retry_infra=retry_infra)
        attempt_scores.extend(attempts)
        if judge is not None:
            scored.judge = await judge.score(case, record)
        scores.append(scored)
    report = summarize_agent_scores(scores, semantic_evaluated=include_semantic)
    report["mode"] = "offline"
    report["repeat"] = repeat
    report["retryInfra"] = retry_infra
    report["skippedSemanticCases"] = skipped_semantic
    report["perCase"] = aggregate_per_case(attempt_scores)
    report["attempts"] = [asdict(item) for item in attempt_scores]
    return report


async def _run_indexer_docker(action: str, container: str) -> None:
    """暂停或恢复本机索引容器，通信中断时回收子进程，容器未暂停时恢复视为成功。

    :param action: Docker 支持的 pause 或 unpause 动作
    :param container: 本机索引容器名
    """
    process = await asyncio.create_subprocess_exec(
        "docker",
        action,
        container,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        _stdout, stderr = await process.communicate()
    except BaseException:
        process.terminate()
        await process.wait()
        raise
    if process.returncode:
        message = stderr.decode("utf-8", errors="replace").strip()
        if action == "unpause" and message.endswith("is not paused"):
            return
        raise RuntimeError(message)


class LiveFreshUpdate:
    """在真实栈中临时制造权威正文已更新而索引仍滞后的条件。

    @author 称霸幼儿园
    """

    def __init__(
        self,
        settings,
        gateway: str,
        access_token: str,
        ref: str,
        fresh_content: str,
        *,
        indexer_container: str = "anynote-anynote-ai-indexer-1",
        knowledge_client: KnowledgeClient | None = None,
        http_client: httpx.AsyncClient | None = None,
        docker_runner: Callable[[str, str], Awaitable[None]] = _run_indexer_docker,
    ):
        self._settings = settings
        self._gateway = gateway
        self._access_token = access_token
        self._ref = ref
        self._fresh_content = fresh_content
        self._indexer_container = indexer_container
        self._knowledge = knowledge_client or KnowledgeClient(settings)
        self._http = http_client
        self._docker = docker_runner
        self._original_content: str | None = None
        self._paused = False
        self._updated = False

    async def _patch(self, content: str) -> None:
        """经公开笔记接口写入指定正文。"""
        assert self._http is not None
        response = await self._http.patch(
            f"/api/note/notes/{self._ref.split(':', 1)[1]}",
            json={"content": content},
            headers={"Authorization": f"Bearer {self._access_token}"},
        )
        unwrap_res_data(response, "anynote-gateway")

    async def _cleanup(self) -> None:
        """恢复原正文、解除索引暂停并关闭 HTTP 客户端。"""
        try:
            if self._updated and self._original_content is not None:
                await self._patch(self._original_content)
        finally:
            try:
                if self._paused:
                    await self._docker("unpause", self._indexer_container)
            finally:
                if self._http is not None:
                    await self._http.aclose()

    async def __aenter__(self):
        """读取原正文、暂停索引并写入题目要求的新版本。"""
        current = await self._knowledge.content(self._access_token, {"ref": self._ref})
        self._original_content = current.content
        if self._http is None:
            self._http = httpx.AsyncClient(base_url=self._gateway, timeout=30.0)
        try:
            self._paused = True
            await self._docker("pause", self._indexer_container)
            self._updated = True
            await self._patch(self._fresh_content)
        except BaseException:
            await self._cleanup()
            raise
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        """退出刚更新场景并恢复全部临时状态。"""
        await self._cleanup()


async def run_live_suite(
    seed_path: Path,
    dataset_path: Path,
    gateway: str,
    *,
    only_ids: set[str] | None = None,
    include_semantic: bool = False,
    use_judge: bool = False,
    judge_model: str = "fast",
    repeat: int = 1,
    retry_infra: int = 0,
    interval_s: float = 0.0,
    label: str = "",
    runtime_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """在真实运行栈上执行 Agent 评测集并输出评分报告。

    :param seed_path: seed.py 生成的种子文件
    :param dataset_path: Agent 数据集 JSONL 路径
    :param gateway: 网关地址
    :param only_ids: 可选限定执行的题目 ID 集合
    :param include_semantic: 是否执行需要语义通道的题目
    :param use_judge: 是否同时启用 LLM Judge 语义评分
    :param judge_model: LLM Judge 使用的逻辑模型名
    :param repeat: 每题重复次数
    :param retry_infra: 基础设施类失败时的最大复跑次数
    :param interval_s: 相邻两次运行之间的等待秒数
    :param label: 报告标签
    :param runtime_overrides: 基础运行参数覆盖，用于与真实栈的 Nacos 现值保持一致
    :return: 完整汇总报告
    """
    base_runtime = harness_runtime(runtime_overrides)
    settings = get_settings()
    seed_data = json.loads(seed_path.read_text(encoding="utf-8"))
    cases = [json.loads(line) for line in dataset_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    snapshot = await ModelProviderClient(settings).snapshot()
    es = build_es_client(settings, IndexerRuntimeSettings())
    adapter = OpenAICompatibleAdapter()
    store = RetrievalSessionStore(KnowledgeClient(settings), KnowledgeIndexReader(es))
    registry = ToolRegistry()
    register_knowledge_tools(
        registry,
        KnowledgeToolContext(
            store=store,
            searcher=HybridSearcher(adapter),
            file_client=FileClient(settings),
        ),
    )
    judge = LLMJudgeScorer(adapter, snapshot, logical_model=judge_model) if use_judge else None
    tokens: dict[str, str] = {}
    scores: list[CaseScore] = []
    attempt_scores: list[CaseScore] = []
    runs: list[dict[str, Any]] = []
    skipped_semantic: list[str] = []
    planned: list[tuple[dict[str, Any], int]] = []
    try:
        async with httpx.AsyncClient(base_url=gateway, timeout=30.0) as client:
            for persona, account in seed_data["personas"].items():
                tokens[persona] = await login(client, account["username"], account["password"])
        planned, skipped_semantic = plan_iterations(
            cases, only_ids=only_ids, include_semantic=include_semantic, repeat=repeat
        )
        for case, iteration in planned:

            async def run_once(
                attempt: int, case: dict[str, Any] = case, iteration: int = iteration
            ) -> tuple[AgentRunRecord, CaseScore]:
                record, score, run_id = await run_live_case(
                    adapter,
                    registry,
                    store,
                    case,
                    snapshot=snapshot,
                    access_token=tokens[case["persona"]],
                    kb_ids=seed_data["kbIds"],
                    key_to_ref=seed_data["refs"],
                    iteration=iteration,
                    attempt=attempt,
                    runtime=base_runtime,
                )
                runs.append(run_audit_entry(record, score, run_id))
                return record, score

            fresh_cfg = case.get("fresh_update")
            if isinstance(fresh_cfg, dict) and fresh_cfg.get("target"):
                async with LiveFreshUpdate(
                    settings,
                    gateway,
                    tokens[case["persona"]],
                    seed_data["refs"][str(fresh_cfg["target"])],
                    str(fresh_cfg["content"]),
                ):
                    record, scored, attempts = await run_with_infra_retry(run_once, retry_infra=retry_infra)
            else:
                record, scored, attempts = await run_with_infra_retry(run_once, retry_infra=retry_infra)
            attempt_scores.extend(attempts)
            if judge is not None:
                scored.judge = await judge.score(case, record)
            scores.append(scored)
            print(
                json.dumps(
                    {
                        "case": case["id"],
                        "iteration": iteration,
                        "attempts": len(attempts),
                        "outcome": scored.outcome,
                        "error": scored.error_category,
                        "durationMs": scored.duration_ms,
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
            if interval_s > 0:
                await asyncio.sleep(interval_s)
    finally:
        await es.close()
    report = summarize_agent_scores(scores, semantic_evaluated=include_semantic)
    report["mode"] = "live"
    report["label"] = label
    report["repeat"] = repeat
    report["retryInfra"] = retry_infra
    report["runtimeOverrides"] = base_runtime.model_dump()
    report["skippedSemanticCases"] = skipped_semantic
    report["perCase"] = aggregate_per_case(attempt_scores)
    report["attempts"] = [asdict(item) for item in attempt_scores]
    report["runs"] = runs
    return report


def main() -> None:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="M16.8 端到端 Agent 评测运行器")
    parser.add_argument("--seed", default="evals/output/seed.json")
    parser.add_argument("--dataset", default="evals/datasets/agent_v1.jsonl")
    parser.add_argument("--gateway", default="http://anynote-gateway:8080")
    parser.add_argument("--report", default="evals/output/agent_report.json")
    parser.add_argument("--only", default="", help="逗号分隔的题目 ID 过滤")
    parser.add_argument("--include-semantic", action="store_true", help="包含 semantic_required 用例")
    parser.add_argument("--judge", action="store_true", help="启用可选 LLM Judge 语义评分")
    parser.add_argument("--judge-model", default="fast", help="LLM Judge 使用的逻辑模型名称")
    parser.add_argument("--repeat", type=int, default=1, help="每题重复次数，题目自带 repeat 时取较大值")
    parser.add_argument("--retry-infra", type=int, default=0, help="模型服务不可用或超时时的最大复跑次数")
    parser.add_argument("--interval-s", type=float, default=0.0, help="相邻两次运行之间的等待秒数")
    parser.add_argument("--label", default="", help="写入报告的标签")
    parser.add_argument(
        "--set", action="append", default=[], help="Harness 运行参数覆盖，形如 visual_read_enabled=true，可重复"
    )
    args = parser.parse_args()
    only_ids = {item.strip() for item in args.only.split(",") if item.strip()} or None
    report = asyncio.run(
        run_live_suite(
            Path(args.seed),
            Path(args.dataset),
            args.gateway,
            only_ids=only_ids,
            include_semantic=args.include_semantic,
            use_judge=args.judge,
            judge_model=args.judge_model,
            repeat=args.repeat,
            retry_infra=args.retry_infra,
            interval_s=args.interval_s,
            label=args.label,
            runtime_overrides=parse_runtime_overrides(args.set),
        )
    )
    output = Path(args.report)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key not in ("details", "attempts", "runs", "perCase")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
