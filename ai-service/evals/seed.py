"""按固定语料经网关公开接口创建评测数据，并支持离线语料物化与可选补种。

用法（在 compose 网络内执行）::

    python -m evals.seed --gateway http://anynote-gateway:8080 --corpus evals/corpus_v2.json --output evals/output/seed.json

账号密码随机生成，只写入本地输出文件（已在 .gitignore 中忽略）。

@author 称霸幼儿园
"""

import argparse
import asyncio
import json
import re
import secrets
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from clients._internal import internal_headers, unwrap_res_data
from clients.knowledge import KnowledgeClient
from core.config import Settings, get_settings
from evals.pdf_fixtures import build_corpus_pdf, build_placeholder_png

DEFAULT_BASE_COVER = "https://anynote.obs.cn-east-3.myhuaweicloud.com/images/knowledge_base_cover.png"
TASK_DURATION_MS = 7 * 24 * 3600 * 1000
_TEMPLATE_RE = re.compile(r"\{\{(kb|id|file):([A-Za-z0-9_]+)\}\}")


class GatewayError(RuntimeError):
    """网关返回非成功响应。

    @author 称霸幼儿园
    """


@dataclass
class _VideoSupplementTarget:
    """复用 FixtureDatabase.supplement_video 所需的最小清单适配器。

    @author 称霸幼儿园
    """

    prefix: str
    user_id: int
    kb_id: int
    mooc_id: int
    refs: dict[str, str] = field(default_factory=dict)
    row_ids: dict[str, list[int]] = field(default_factory=dict)


def materialize_note_content(note: dict[str, Any]) -> str:
    """将语料笔记的 content 或 contentParts 展开为确定性正文字符串。

    :param note: 语料中的单条笔记定义
    :return: 展开后的 Markdown 正文
    """
    if "content" in note and note["content"] is not None:
        return str(note["content"])
    parts: list[str] = []
    for part in note.get("contentParts", []):
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict) and "repeat" in part:
            parts.append(str(part["repeat"]) * int(part.get("count", 1)))
        else:
            raise ValueError(f"unsupported contentPart in note {note.get('key')}")
    return "".join(parts)


def load_corpus(corpus_path: Path) -> dict[str, Any]:
    """读取并物化语料定义文件，为每篇笔记补全展开后的 content。

    :param corpus_path: 语料 JSON 路径
    :return: 物化后的语料字典
    """
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    for doc in corpus.get("docs", []):
        if ("permissions" in doc) != ("dataScope" in doc):
            raise ValueError("permissions 与 dataScope 必须同时配置。")
    notes = []
    for note in corpus.get("notes", []):
        materialized = dict(note)
        materialized["content"] = materialize_note_content(note)
        notes.append(materialized)
    corpus["notes"] = notes
    return corpus


def render_templates(
    text: str,
    *,
    kb_ids: dict[str, int],
    entity_ids: dict[str, int],
    file_ids: dict[str, int],
) -> str:
    """将正文中引用的知识库、实体与文件占位符替换为实际标识。

    :param text: 含 {{kb:key}}、{{id:key}} 或 {{file:key}} 的原始文本
    :param kb_ids: 语料知识库键到整数标识的映射
    :param entity_ids: 语料实体键到整数标识的映射
    :param file_ids: 语料文件键到整数标识的映射
    :return: 替换后的文本
    """

    def replace(match: re.Match[str]) -> str:
        kind, key = match.group(1), match.group(2)
        mapping = {"kb": kb_ids, "id": entity_ids, "file": file_ids}[kind]
        if key not in mapping:
            raise KeyError(f"unknown template reference {kind}:{key}")
        return str(mapping[key])

    return _TEMPLATE_RE.sub(replace, text)


def corpus_entity_keys(corpus: dict[str, Any]) -> set[str]:
    """汇总语料中全部实体与子类型引用键，供数据集完整性校验使用。

    :param corpus: 语料定义字典
    :return: 所有可被引用的语料键集合
    """
    keys: set[str] = set()
    for group in ("knowledgeBases", "notes", "docs", "tasks"):
        for item in corpus.get(group, []):
            keys.add(item["key"])
    for mooc in corpus.get("moocs", []):
        keys.add(mooc["key"])
        for item in mooc.get("items", []):
            keys.add(item["key"])
            if item.get("transcriptKey"):
                keys.add(item["transcriptKey"])
            if item.get("summaryKey"):
                keys.add(item["summaryKey"])
    return keys


async def _call(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    token: str | None = None,
    body: dict[str, Any] | None = None,
    **kwargs: Any,
) -> Any:
    """调用网关公开接口并校验成功信封。

    :param client: 指向网关的 HTTP 客户端
    :param method: HTTP 方法
    :param path: 请求路径
    :param token: 可选访问令牌
    :param body: 可选 JSON 请求体
    :param kwargs: 透传给 httpx 的其他参数
    :return: 响应信封的 data 字段
    """
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    response = await client.request(method, path, json=body, headers=headers, **kwargs)
    try:
        envelope = response.json()
    except ValueError as error:
        raise GatewayError(f"{method} {path} HTTP {response.status_code}") from error
    if envelope.get("code") != "00000":
        raise GatewayError(f"{method} {path} {envelope.get('code')} {envelope.get('msg')}")
    return envelope.get("data")


async def login(client: httpx.AsyncClient, username: str, password: str) -> str:
    """登录并返回 accessToken。

    :param client: 指向网关的 HTTP 客户端
    :param username: 用户名
    :param password: 密码
    :return: accessToken
    """
    data = await _call(client, "POST", "/api/auth/login", body={"username": username, "password": password})
    return data["token"]["accessToken"]


async def _upload_internal_file(
    settings: Settings,
    *,
    user_id: int,
    path: str,
    upload_id: str,
    source: str,
    filename: str,
    content: bytes,
    content_type: str,
) -> tuple[int, str]:
    """经签名内部文件服务上传受控文件。

    :param settings: 服务运行配置
    :param user_id: 归属用户标识
    :param path: 对象存储子目录
    :param upload_id: 上传批次标识
    :param source: 文件来源编码
    :param filename: 文件名
    :param content: 文件字节
    :param content_type: MIME 类型
    :return: （文件主键, 对象路径）
    """
    async with httpx.AsyncClient(timeout=60.0) as client:
        response = await client.post(
            f"{settings.FILE_SERVICE_URL.rstrip('/')}/",
            headers=internal_headers(settings),
            data={"path": path, "userId": str(user_id), "uploadId": upload_id, "source": source},
            files={"file": (filename, content, content_type)},
        )
    data = unwrap_res_data(response, "anynote-file")
    return int(data["id"]), str(data["objectName"])


async def _record_video_changes(settings: Settings, kb_id: int, item_id: int) -> None:
    """登记视频字幕与视频总结的内部知识变更记录。

    :param settings: 服务运行配置
    :param kb_id: 知识库标识
    :param item_id: 视频慕课条目主键
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(
            f"{settings.NOTE_SERVICE_URL.rstrip('/')}/internal/v1/knowledge/changes",
            headers=internal_headers(settings),
            json={
                "entityType": "transcript",
                "entityId": item_id,
                "knowledgeBaseId": kb_id,
                "operation": "UPDATE",
            },
        )
        unwrap_res_data(response, "anynote-note")
        response = await client.post(
            f"{settings.NOTE_SERVICE_URL.rstrip('/')}/internal/v1/knowledge/mooc-items/{item_id}/summary-changes",
            headers=internal_headers(settings),
        )
        unwrap_res_data(response, "anynote-note")


async def _record_doc_change(settings: Settings, kb_id: int, doc_id: int) -> None:
    """登记资料 ACL 更新对应的内部知识变更事件。

    :param settings: 服务运行配置
    :param kb_id: 知识库标识
    :param doc_id: 资料主键
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(
            f"{settings.NOTE_SERVICE_URL.rstrip('/')}/internal/v1/knowledge/changes",
            headers=internal_headers(settings),
            json={
                "entityType": "doc",
                "entityId": doc_id,
                "knowledgeBaseId": kb_id,
                "operation": "UPDATE",
            },
        )
        unwrap_res_data(response, "anynote-note")


async def seed(
    gateway: str,
    corpus_path: Path,
    output: Path,
    *,
    with_supplements: bool = False,
    settings: Settings | None = None,
    database: Any | None = None,
) -> dict[str, Any]:
    """按语料定义创建评测数据并写出种子文件。

    :param gateway: 网关地址
    :param corpus_path: 语料定义文件
    :param output: 输出文件
    :param with_supplements: 是否经内部接口补种视频字幕、总结与受控图片对象
    :param settings: 可选服务配置，缺省读取全局配置
    :param database: 可选数据库补种客户端，用于补种视频字幕与总结
    :return: 种子内容
    """
    cfg = settings or get_settings()
    corpus = load_corpus(corpus_path)
    knowledge = KnowledgeClient(cfg)
    suffix = secrets.token_hex(4)
    prefix = f"eval{suffix}"
    personas: dict[str, dict[str, Any]] = {}
    refs: dict[str, str] = {}
    kb_ids: dict[str, int] = {}
    entity_ids: dict[str, int] = {}
    file_ids: dict[str, int] = {}
    object_names: list[str] = []
    skipped_supplements: list[str] = []
    supplement_rows: dict[str, list[int]] = {}

    async with httpx.AsyncClient(base_url=gateway, timeout=60.0) as client:
        for name in corpus["personas"]:
            username = f"e{name[:3]}{suffix}"
            password = f"Aa1{secrets.token_hex(6)}"
            await _call(
                client,
                "POST",
                "/api/auth/register",
                body={"username": username, "password": password, "nickname": f"M16评测{name}", "sex": 0},
            )
            token = await login(client, username, password)
            scope = await knowledge.scope(token)
            personas[name] = {"username": username, "password": password, "userId": scope.user_id, "token": token}

        for file_spec in corpus.get("files", []):
            key = file_spec["key"]
            if with_supplements:
                owner = personas[file_spec["owner"]]
                fid, obj_name = await _upload_internal_file(
                    cfg,
                    user_id=owner["userId"],
                    path="eval/img",
                    upload_id=f"{prefix}_{key}",
                    source="1",
                    filename=file_spec["filename"],
                    content=build_placeholder_png(file_spec.get("label", key)),
                    content_type="image/png",
                )
                file_ids[key] = fid
                object_names.append(obj_name)
            else:
                file_ids[key] = int(file_spec["fallbackId"])
                skipped_supplements.append(f"file:{key}")

        for base in corpus.get("knowledgeBases", []):
            owner = personas[base["owner"]]
            created = await _call(
                client,
                "POST",
                "/api/note/bases",
                owner["token"],
                {"name": base["name"], "detail": "", "cover": DEFAULT_BASE_COVER, "type": 0},
            )
            kb_id = int(created["id"])
            kb_ids[base["key"]] = kb_id
            entity_ids[base["key"]] = kb_id
            refs[base["key"]] = f"kb:{kb_id}"
            for member in base.get("members", []):
                await _call(
                    client,
                    "POST",
                    "/api/note/manage/bases/addUser",
                    owner["token"],
                    {
                        "knowledgeBaseId": kb_id,
                        "userId": personas[member["persona"]]["userId"],
                        "permissions": member["permissions"],
                    },
                )

        notes = corpus.get("notes", [])
        for note in notes:
            author = personas[note["author"]]
            note_id = int(
                await _call(
                    client,
                    "POST",
                    "/api/note/notes",
                    author["token"],
                    {"knowledgeBaseId": kb_ids[note["kb"]], "title": note["title"]},
                )
            )
            entity_ids[note["key"]] = note_id
            refs[note["key"]] = f"note:{note_id}"

        for note in notes:
            author = personas[note["author"]]
            rendered = render_templates(
                note["content"],
                kb_ids=kb_ids,
                entity_ids=entity_ids,
                file_ids=file_ids,
            )
            await _call(
                client,
                "PATCH",
                f"/api/note/notes/{entity_ids[note['key']]}",
                author["token"],
                {"content": rendered},
            )

        db_client = database
        for doc_spec in corpus.get("docs", []):
            owner = personas[doc_spec["owner"]]
            pdf_bytes = build_corpus_pdf(doc_spec)
            created = await _call(
                client,
                "POST",
                "/api/note/docs/pdfs",
                owner["token"],
                files={"pdf": (doc_spec["filename"], pdf_bytes, "application/pdf")},
                data={"knowledgeBaseId": str(kb_ids[doc_spec["kb"]]), "uploadId": f"{prefix}_{doc_spec['key']}"},
            )
            doc_id = int(created["id"])
            entity_ids[doc_spec["key"]] = doc_id
            refs[doc_spec["key"]] = f"doc:{doc_id}"
            if "permissions" in doc_spec and "dataScope" in doc_spec:
                if db_client is None and with_supplements:
                    from evals.indexing_admin import FixtureDatabase

                    db_client = FixtureDatabase()
                if db_client is None:
                    print(
                        "未提供数据库连接，跳过文档 ACL 设置；文档保持上传时的默认权限。",
                        file=sys.stderr,
                    )
                else:
                    db_client.set_doc_acl(
                        doc_id,
                        kb_ids[doc_spec["kb"]],
                        owner["userId"],
                        doc_spec["permissions"],
                        int(doc_spec["dataScope"]),
                    )
                    await _record_doc_change(cfg, kb_ids[doc_spec["kb"]], doc_id)

        for mooc in corpus.get("moocs", []):
            owner = personas[mooc["owner"]]
            kb_id = kb_ids[mooc["kb"]]
            mooc_id = int(
                await _call(
                    client,
                    "POST",
                    "/api/note/moocs",
                    owner["token"],
                    {
                        "title": mooc["title"],
                        "cover": DEFAULT_BASE_COVER,
                        "moocDescription": mooc.get("description", ""),
                        "knowledgeBaseId": kb_id,
                        "dataScope": int(mooc.get("dataScope", 3)),
                    },
                )
            )
            entity_ids[mooc["key"]] = mooc_id
            refs[mooc["key"]] = f"mooc:{mooc_id}"
            for item in mooc.get("items", []):
                item_id = int(
                    await _call(
                        client,
                        "POST",
                        "/api/note/moocs/items",
                        owner["token"],
                        {
                            "moocId": mooc_id,
                            "item": {
                                "title": item["title"],
                                "moocItemType": int(item["itemType"]),
                                "parentId": int(item.get("parentId", 0)),
                                "itemText": item.get("itemText"),
                            },
                        },
                    )
                )
                entity_ids[item["key"]] = item_id
                refs[item["key"]] = f"mooc_item:{item_id}"
                if item.get("subtitle") or item.get("summary"):
                    transcript_key = item.get("transcriptKey")
                    summary_key = item.get("summaryKey")
                    if with_supplements:
                        if db_client is None:
                            from evals.indexing_admin import FixtureDatabase

                            db_client = FixtureDatabase()
                        fid, srt_obj = await _upload_internal_file(
                            cfg,
                            user_id=owner["userId"],
                            path="mooc/srt",
                            upload_id=f"{prefix}_{item['key']}_srt",
                            source="5",
                            filename=f"{prefix}_{item['key']}.srt",
                            content=str(item.get("subtitle", "")).encode("utf-8"),
                            content_type="application/x-subrip",
                        )
                        file_ids[f"{item['key']}_srt"] = fid
                        object_names.append(srt_obj)
                        target = _VideoSupplementTarget(
                            prefix=prefix,
                            user_id=owner["userId"],
                            kb_id=kb_id,
                            mooc_id=mooc_id,
                            refs={"video": f"mooc_item:{item_id}"},
                        )
                        db_client.supplement_video(target, srt_obj, str(item.get("summary", "")))
                        await _record_video_changes(cfg, kb_id, item_id)
                        for table, ids in target.row_ids.items():
                            supplement_rows.setdefault(table, []).extend(ids)
                        if transcript_key:
                            refs[transcript_key] = f"mooc_item:{item_id}#transcript"
                        if summary_key:
                            refs[summary_key] = f"mooc_item:{item_id}#summary"
                    else:
                        if transcript_key:
                            skipped_supplements.append(f"transcript:{transcript_key}")
                        if summary_key:
                            skipped_supplements.append(f"summary:{summary_key}")

        now = int(time.time() * 1000) - 1000
        for task in corpus.get("tasks", []):
            owner = personas[task["owner"]]
            created = await _call(
                client,
                "POST",
                "/api/note/admin/noteTasks",
                owner["token"],
                {
                    "taskName": task["name"],
                    "taskDescribe": task["describe"],
                    "knowledgeBaseId": kb_ids[task["kb"]],
                    "startTime": now,
                    "endTime": now + TASK_DURATION_MS,
                },
            )
            task_id = int(created["id"])
            entity_ids[task["key"]] = task_id
            refs[task["key"]] = f"task:{task_id}"

        for submission in corpus.get("taskSubmissions", []):
            submitter = personas[submission["persona"]]
            await _call(
                client,
                "POST",
                "/api/note/noteTasks/submit",
                submitter["token"],
                {
                    "noteTaskId": entity_ids[submission["task"]],
                    "noteId": entity_ids[submission["note"]],
                },
            )

    for persona in personas.values():
        persona.pop("token", None)

    result: dict[str, Any] = {
        "corpusVersion": corpus["version"],
        "prefix": prefix,
        "personas": personas,
        "refs": refs,
        "kbIds": kb_ids,
        "fileIds": file_ids,
        "withSupplements": with_supplements,
        "skippedSupplements": skipped_supplements,
        "objectNames": object_names,
        "supplementRows": supplement_rows,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def main() -> None:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="创建固定评测语料数据")
    parser.add_argument("--gateway", default="http://anynote-gateway:8080")
    parser.add_argument("--corpus", default="evals/corpus_v2.json")
    parser.add_argument("--output", default="evals/output/seed.json")
    parser.add_argument(
        "--with-supplements",
        action="store_true",
        help="经内部签名接口补种视频字幕、视频总结与受控图片对象",
    )
    args = parser.parse_args()
    result = asyncio.run(
        seed(
            args.gateway,
            Path(args.corpus),
            Path(args.output),
            with_supplements=args.with_supplements,
        )
    )
    print(
        json.dumps(
            {
                "corpusVersion": result["corpusVersion"],
                "refs": result["refs"],
                "kbIds": result["kbIds"],
                "skippedSupplements": result["skippedSupplements"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
