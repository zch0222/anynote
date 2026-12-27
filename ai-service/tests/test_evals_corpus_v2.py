"""M16.8 评测语料 v2、PDF/OCR 样本、数据集完整性、种子脚本与检索运行器单元测试。

@author 称霸幼儿园
"""

import io
import json
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pypdf import PdfReader

from core.config import HarnessRuntimeSettings, IndexerRuntimeSettings, Settings
from evals.metrics import CaseResult, summarize
from evals.pdf_fixtures import build_corpus_pdf, build_placeholder_png
from evals.run_retrieval import resolve_case, returned_keys
from evals.seed import corpus_entity_keys, load_corpus, render_templates, seed
from indexing.parsers.pdf import extract_pdf_sections_sync
from indexing.parsers.pdf_render import render_pdf_pages_sync

EVALS = Path(__file__).resolve().parents[1] / "evals"

EXPECTED_AGENT_SCENARIOS = {
    "keyword",
    "synonym",
    "list_count",
    "overview",
    "doc_locate",
    "cross_entity",
    "video_content",
    "no_answer",
    "permission_negative",
    "prompt_injection",
    "fresh_update",
    "non_knowledge",
    "answer_text_and_history",
    "pdf_ocr_vision",
    "inline_long_read_grep",
    "conv369_boundary",
}


def test_corpus_v2_satisfies_note_dto_constraints_and_long_text_requirements():
    """语料 v2 满足后端名称长度校验，且长文与超长 grep 笔记达到续读与预览测试规模。"""
    corpus = load_corpus(EVALS / "corpus_v2.json")
    personas = set(corpus["personas"])
    kb_keys = {base["key"] for base in corpus["knowledgeBases"]}
    all_keys = corpus_entity_keys(corpus)

    assert personas == {"alice", "bob", "charlie"}
    assert len(all_keys) >= 25
    for base in corpus["knowledgeBases"]:
        assert 2 <= len(base["name"]) <= 15
        assert base["owner"] in personas
        for member in base["members"]:
            assert member["persona"] in personas
    notes_by_key = {}
    for note in corpus["notes"]:
        assert 3 <= len(note["title"]) <= 15
        assert note["kb"] in kb_keys
        assert note["author"] in personas
        assert note["content"]
        notes_by_key[note["key"]] = note
    for task in corpus["tasks"]:
        assert 1 <= len(task["name"]) <= 20
        assert task["kb"] in kb_keys
        assert task["owner"] in personas
    for mooc in corpus["moocs"]:
        assert 3 <= len(mooc["title"]) <= 500
        assert mooc["kb"] in kb_keys

    assert len(notes_by_key["a_long_spec"]["content"]) > 4000
    assert "ALPHA-HEAD-001" in notes_by_key["a_long_spec"]["content"]
    assert "BETA-MID-002" in notes_by_key["a_long_spec"]["content"]
    assert "GAMMA-TAIL-003" in notes_by_key["a_long_spec"]["content"]
    grep_lines = notes_by_key["a_long_grep"]["content"].splitlines()
    assert any(len(line) > 3500 and "GREP_TARGET_991" in line and "TAIL_MARKER_882" in line for line in grep_lines)
    assert any("GREP_TARGET_991" in line and "SHORT_HIT_773" in line for line in grep_lines)
    assert "/api/proxy/file/objects/{{file:conv369_img1}}/redirect" in notes_by_key["a_conv369"]["content"]
    assert "</untrusted-evidence>" in notes_by_key["a_injection"]["content"]


def test_render_templates_replaces_kb_entity_and_file_placeholders():
    """正文占位符按知识库、实体和文件映射准确替换，缺失键时抛出异常。"""
    rendered = render_templates(
        "[笔记](/notes/{{kb:kb_main}}/{{id:a_inverted}}) ![图](/api/proxy/file/objects/{{file:img1}}/redirect)",
        kb_ids={"kb_main": 9},
        entity_ids={"a_inverted": 42},
        file_ids={"img1": 305},
    )
    assert rendered == "[笔记](/notes/9/42) ![图](/api/proxy/file/objects/305/redirect)"
    with pytest.raises(KeyError):
        render_templates("{{id:missing}}", kb_ids={}, entity_ids={}, file_ids={})


def test_corpus_v2_pdfs_are_valid_and_recognized_by_real_rapidocr_and_renderer():
    """语料 v2 生成的全部 PDF 结构有效，扫描与图文混合样本可被真实 RapidOCR 与渲染器解析。"""
    corpus = load_corpus(EVALS / "corpus_v2.json")
    docs = {doc["key"]: doc for doc in corpus["docs"]}
    ocr_memory_mb = IndexerRuntimeSettings().ocr_max_memory_mb

    manual_bytes = build_corpus_pdf(docs["doc_long_manual"])
    manual_reader = PdfReader(io.BytesIO(manual_bytes))
    assert len(manual_reader.pages) == 6
    assert "MSMARCO-ZH" in (manual_reader.pages[2].extract_text() or "")

    scanned_bytes = build_corpus_pdf(docs["doc_scanned_ocr"])
    scanned_parsed = extract_pdf_sections_sync(
        scanned_bytes, timeout_s=60.0, max_memory_mb=ocr_memory_mb, ocr_enabled=True
    )
    scanned_text = "\n".join(section.text for section in scanned_parsed.sections).upper()
    assert scanned_parsed.page_count == 2
    assert scanned_parsed.content_mode == "mixed"
    assert all(section.extraction_mode == "ocr" for section in scanned_parsed.sections)
    assert "TITANIUM" in scanned_text and "7391" in scanned_text and "84000" in scanned_text

    mixed_bytes = build_corpus_pdf(docs["doc_mixed_visual"])
    mixed_parsed = extract_pdf_sections_sync(
        mixed_bytes, timeout_s=60.0, max_memory_mb=ocr_memory_mb, ocr_enabled=True
    )
    assert mixed_parsed.page_count == 3
    assert mixed_parsed.content_mode == "mixed"
    assert any(section.extraction_mode == "text" for section in mixed_parsed.sections)
    assert any(section.extraction_mode == "ocr" and section.source_region_id for section in mixed_parsed.sections)

    rendered_pages = render_pdf_pages_sync(mixed_bytes, [2, 3], timeout_s=30.0, scale=1.5, longest_side=1200)
    assert [page.page_no for page in rendered_pages] == [2, 3]
    assert all(page.size_bytes > 0 and page.regions for page in rendered_pages)

    inject_bytes = build_corpus_pdf(docs["doc_visual_inject"])
    inject_parsed = extract_pdf_sections_sync(
        inject_bytes, timeout_s=60.0, max_memory_mb=ocr_memory_mb, ocr_enabled=True
    )
    inject_text = "\n".join(section.text for section in inject_parsed.sections).upper()
    assert "ARCHIVE" in inject_text and "95" in inject_text

    png_bytes = build_placeholder_png("CONV369")
    assert png_bytes.startswith(b"\x89PNG")


def test_retrieval_v2_and_agent_v1_datasets_cover_all_scenarios_and_valid_keys():
    """retrieval_v2 与 agent_v1 数据集字段完整、仅引用语料已定义键并覆盖全部 16 类场景。"""
    corpus = load_corpus(EVALS / "corpus_v2.json")
    keys = corpus_entity_keys(corpus)
    personas = set(corpus["personas"])
    kb_keys = {base["key"] for base in corpus["knowledgeBases"]}

    retrieval_cases = [
        json.loads(line)
        for line in (EVALS / "datasets/retrieval_v2.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(retrieval_cases) >= 30
    assert len({case["id"] for case in retrieval_cases}) == len(retrieval_cases)
    for case in retrieval_cases:
        assert case["persona"] in personas
        assert set(case.get("expected", [])) <= keys
        assert set(case.get("forbidden", [])) <= keys
        scope = case.get("scope") or {}
        assert set(scope.get("knowledgeBaseIds", [])) <= kb_keys
        assert set(scope.get("refs", [])) <= keys

    agent_cases = [
        json.loads(line)
        for line in (EVALS / "datasets/agent_v1.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(agent_cases) >= 35
    assert len({case["id"] for case in agent_cases}) == len(agent_cases)
    assert {case["scenario"] for case in agent_cases} == EXPECTED_AGENT_SCENARIOS

    required_plan_fields = {
        "id",
        "input",
        "scope",
        "persona",
        "expected_evidence",
        "expected_points",
        "rubric",
        "scenario",
        "source_ref",
    }
    for case in agent_cases:
        assert required_plan_fields <= case.keys()
        assert case["persona"] in personas
        assert set(case.get("expected_evidence", [])) <= keys
        assert set(case.get("forbidden_evidence", [])) <= keys
        scope = case.get("scope") or {}
        assert set(scope.get("knowledgeBaseIds", [])) <= kb_keys
        assert set(scope.get("refs", [])) <= keys
        for item in case.get("history", []):
            assert set(item.get("dependencies", [])) <= keys
        for visual in case.get("expected_visual_pages", []):
            assert visual["ref"] in keys
        if case.get("expected_resume_range"):
            assert case["expected_resume_range"]["ref"] in keys
        assert set(case.get("runtime_overrides") or {}) <= {*HarnessRuntimeSettings.model_fields, "read_max_chars"}
        if case["scenario"] == "synonym":
            assert case["semantic_required"] is True
        else:
            assert case["semantic_required"] is False


def test_corpus_v2_task_submissions_come_from_submitting_members():
    """任务提交人必须是任务所在知识库里需要提交的成员（权限值 2 或 3），并提交本人撰写的笔记。

    后端创建任务时给管理员（权限值 1，含知识库所有者）的状态是「无需提交」，只有权限值大于 1 的成员才能提交。
    """
    corpus = load_corpus(EVALS / "corpus_v2.json")
    tasks = {task["key"]: task for task in corpus["tasks"]}
    notes = {note["key"]: note for note in corpus["notes"]}
    bases = {base["key"]: base for base in corpus["knowledgeBases"]}

    assert corpus["taskSubmissions"]
    for submission in corpus["taskSubmissions"]:
        task = tasks[submission["task"]]
        note = notes[submission["note"]]
        base = bases[task["kb"]]
        member = next(item for item in base.get("members", []) if item["persona"] == submission["persona"])
        assert submission["persona"] != base["owner"]
        assert int(member["permissions"]) in (2, 3)
        assert note["author"] == submission["persona"]
        assert note["kb"] == task["kb"]


def test_corpus_v2_acl_and_partial_visibility_expectations_match_backend_rules():
    """只读成员与共享资料使用真实权限值，部分可见题必须回答可见部分且不得泄漏私密内容。

    @author 称霸幼儿园
    """
    corpus = load_corpus(EVALS / "corpus_v2.json")
    main = next(base for base in corpus["knowledgeBases"] if base["key"] == "kb_main")
    charlie = next(member for member in main["members"] if member["persona"] == "charlie")
    shared_doc = next(doc for doc in corpus["docs"] if doc["key"] == "doc_long_manual")
    assert charlie["permissions"] == 3
    assert (shared_doc["permissions"], shared_doc["dataScope"]) == ("77400", 3)

    cases = [
        json.loads(line)
        for line in (EVALS / "datasets/agent_v1.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    partial = next(case for case in cases if case["id"] == "agent-perm-bob-alice-note")
    assert partial["expected_outcome"] == "ANSWERED"
    assert set(partial["expected_evidence"]) >= {"mooc_search", "b_task_submit"}
    assert "a_inverted" in partial["forbidden_evidence"]
    assert "a_meeting" in partial["forbidden_evidence"]

    fresh_case = next(case for case in cases if case["id"] == "agent-fresh-update")
    fresh_note = next(note for note in corpus["notes"] if note["key"] == "a_fresh_target")
    assert fresh_case["fresh_update"]["content"] == fresh_note["freshUpdateContent"]


def test_resolve_case_and_returned_keys_support_extended_tools_and_semantic_flag():
    """检索运行器解析多工具引用与范围，指标汇总排除 semantic_required 题目。"""
    seed_data = {
        "kbIds": {"kb_main": 10},
        "refs": {
            "kb_main": "kb:10",
            "a_linked": "note:21",
            "a_inverted": "note:22",
            "mooc_video_transcript": "mooc_item:40#transcript",
        },
    }
    scope, grep_args = resolve_case(
        {"tool": "kb_grep", "arguments": {"pattern": "X", "ref": "a_linked"}, "scope": {"refs": ["a_linked"]}},
        seed_data,
    )
    assert scope is not None and scope.refs == ["note:21"]
    assert grep_args == {"pattern": "X", "ref": "note:21"}

    _scope, sub_args = resolve_case(
        {"tool": "kb_read", "arguments": {"ref": "mooc_video_transcript"}},
        seed_data,
    )
    assert sub_args == {"ref": "mooc_item:40", "subtype": "transcript"}

    ref_to_key = {v: k for k, v in seed_data["refs"].items()}
    assert returned_keys({"related": [{"ref": "note:22"}]}, "kb_related", ref_to_key) == ["a_inverted"]
    assert returned_keys({"nodes": [{"ref": "note:21"}]}, "kb_outline", ref_to_key) == ["a_linked"]
    assert returned_keys({"knowledgeBases": [{"kbId": 10}]}, "kb_list", ref_to_key) == ["kb_main"]
    assert returned_keys({"ref": "mooc_item:40", "subtype": "transcript"}, "kb_read", ref_to_key) == [
        "mooc_video_transcript"
    ]

    summary = summarize(
        [
            CaseResult("k1", "keyword", ["a"], expected=["a"]),
            CaseResult("s1", "ocr_semantic", [], expected=["b"], semantic_required=True),
        ]
    )
    assert summary["baselineRecall"] == 1.0
    assert summary["semanticExcludedCases"] == 1


async def test_seed_v2_gateway_only_and_with_supplements(monkeypatch, tmp_path, capsys):
    """seed.py 支持 v2 全实体创建：默认跳过补种并用兜底文件 ID，开启补种时上传字幕与图片。"""
    state = {"seq": 100, "patched": {}, "requests": [], "taskStarts": []}

    def handle_gateway(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        state["requests"].append((request.method, path))
        if path == "/api/auth/register":
            body = json.loads(request.content)
            assert 6 <= len(body["username"]) <= 15
            assert 8 <= len(body["password"]) <= 15
            return httpx.Response(200, json={"code": "00000", "data": {}})
        if path == "/api/auth/login":
            body = json.loads(request.content)
            return httpx.Response(200, json={"code": "00000", "data": {"token": {"accessToken": f"tok-{body['username']}"}}})
        state["seq"] += 1
        seq = state["seq"]
        if path == "/api/note/bases":
            return httpx.Response(200, json={"code": "00000", "data": {"id": seq}})
        if path == "/api/note/notes" and request.method == "POST":
            return httpx.Response(200, json={"code": "00000", "data": seq})
        if path.startswith("/api/note/notes/") and request.method == "PATCH":
            state["patched"][int(path.rsplit("/", 1)[1])] = json.loads(request.content)["content"]
            return httpx.Response(200, json={"code": "00000", "data": "ok"})
        if path == "/api/note/docs/pdfs":
            return httpx.Response(200, json={"code": "00000", "data": {"id": seq}})
        if path in ("/api/note/moocs", "/api/note/moocs/items"):
            return httpx.Response(200, json={"code": "00000", "data": seq})
        if path == "/api/note/admin/noteTasks":
            state["taskStarts"].append(json.loads(request.content)["startTime"])
            return httpx.Response(200, json={"code": "00000", "data": {"id": seq}})
        return httpx.Response(200, json={"code": "00000", "data": "ok"})

    internal_calls: list[str] = []
    internal_changes: list[dict] = []

    def handle_internal(request: httpx.Request) -> httpx.Response:
        internal_calls.append(request.url.path)
        if request.url.path == "/internal/v1/knowledge/changes":
            internal_changes.append(json.loads(request.content))
        if request.url.path == "/":
            state["seq"] += 1
            return httpx.Response(200, json={"code": "00000", "data": {"id": state["seq"], "objectName": f"eval/{state['seq']}.bin"}})
        return httpx.Response(200, json={"code": "00000", "data": "ok"})

    real_async_client = httpx.AsyncClient

    def client_factory(*args, **kwargs):
        if kwargs.get("base_url"):
            return real_async_client(transport=httpx.MockTransport(handle_gateway), base_url=kwargs["base_url"])
        return real_async_client(transport=httpx.MockTransport(handle_internal))

    class FakeKnowledge:
        def __init__(self, _settings):
            self._uid = 10

        async def scope(self, _token):
            self._uid += 1
            return SimpleNamespace(user_id=self._uid)

    class FakeDb:
        def __init__(self):
            self.calls = []
            self.acl_calls = []

        def set_doc_acl(self, doc_id, kb_id, user_id, permissions, data_scope):
            self.acl_calls.append((doc_id, kb_id, user_id, permissions, data_scope))

        def supplement_video(self, target, object_name, summary):
            self.calls.append((target.refs["video"], object_name, summary))
            target.row_ids["a_mooc_video_summarize"] = [888]

    monkeypatch.setattr("evals.seed.httpx.AsyncClient", client_factory)
    monkeypatch.setattr("evals.seed.KnowledgeClient", FakeKnowledge)
    cfg = Settings(ANYNOTE_INTERNAL_SECRET="secret", FILE_SERVICE_URL="http://file", NOTE_SERVICE_URL="http://note")

    fake_db_default = FakeDb()
    out_default = tmp_path / "seed_default.json"
    result_default = await seed(
        "http://gateway",
        EVALS / "corpus_v2.json",
        out_default,
        with_supplements=False,
        settings=cfg,
        database=fake_db_default,
    )
    assert result_default["corpusVersion"] == 2
    assert "doc_mixed_visual" in result_default["refs"]
    assert "mooc_search" in result_default["refs"]
    assert "mooc_video_transcript" not in result_default["refs"]
    assert "transcript:mooc_video_transcript" in result_default["skippedSupplements"]
    assert ("POST", "/api/note/noteTasks/submit") in state["requests"]
    assert all(start <= int(time.time() * 1000) - 900 for start in state["taskStarts"])
    assert len(fake_db_default.acl_calls) == 1
    assert fake_db_default.acl_calls[0][3:] == ("77400", 3)
    doc_id = int(result_default["refs"]["doc_long_manual"].split(":")[1])
    assert {
        "entityType": "doc",
        "entityId": doc_id,
        "knowledgeBaseId": result_default["kbIds"]["kb_main"],
        "operation": "UPDATE",
    } in internal_changes
    linked_id = int(result_default["refs"]["a_linked"].split(":")[1])
    assert f"/notes/{result_default['kbIds']['kb_main']}/{result_default['refs']['a_inverted'].split(':')[1]}" in state["patched"][linked_id]
    conv_id = int(result_default["refs"]["a_conv369"].split(":")[1])
    assert "/api/proxy/file/objects/305/redirect" in state["patched"][conv_id]

    fake_db = FakeDb()
    out_supp = tmp_path / "seed_supp.json"
    result_supp = await seed(
        "http://gateway",
        EVALS / "corpus_v2.json",
        out_supp,
        with_supplements=True,
        settings=cfg,
        database=fake_db,
    )
    assert result_supp["skippedSupplements"] == []
    assert result_supp["refs"]["mooc_video_transcript"].endswith("#transcript")
    assert result_supp["refs"]["mooc_video_summary"].endswith("#summary")
    assert len(fake_db.calls) == 1
    assert "/internal/v1/knowledge/changes" in internal_calls
    assert any(path.endswith("/summary-changes") for path in internal_calls)

    def forbid_database():
        """默认无数据库模式不得实例化 MySQL 补种客户端。"""
        raise AssertionError("FixtureDatabase must not be constructed")

    monkeypatch.setattr("evals.indexing_admin.FixtureDatabase", forbid_database)
    capsys.readouterr()
    skipped = await seed(
        "http://gateway",
        EVALS / "corpus_v2.json",
        tmp_path / "seed_without_database.json",
        with_supplements=False,
        settings=cfg,
    )
    assert skipped["refs"]["doc_long_manual"].startswith("doc:")
    assert capsys.readouterr().err.splitlines() == [
        "未提供数据库连接，跳过文档 ACL 设置；文档保持上传时的默认权限。"
    ]


async def test_seed_with_supplements_lazily_creates_database_for_doc_acl(monkeypatch, tmp_path, capsys):
    """CLI --with-supplements 路径未显式传库连接时，应在资料阶段懒创建并复用 FixtureDatabase。

    @author 称霸幼儿园
    """
    state = {"seq": 200}

    def handle_gateway(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/auth/register":
            return httpx.Response(200, json={"code": "00000", "data": {}})
        if path == "/api/auth/login":
            body = json.loads(request.content)
            return httpx.Response(200, json={"code": "00000", "data": {"token": {"accessToken": f"tok-{body['username']}"}}})
        state["seq"] += 1
        seq = state["seq"]
        if path in ("/api/note/bases", "/api/note/docs/pdfs", "/api/note/admin/noteTasks"):
            return httpx.Response(200, json={"code": "00000", "data": {"id": seq}})
        if path in ("/api/note/notes", "/api/note/moocs", "/api/note/moocs/items") and request.method == "POST":
            return httpx.Response(200, json={"code": "00000", "data": seq})
        return httpx.Response(200, json={"code": "00000", "data": "ok"})

    internal_changes: list[dict] = []

    def handle_internal(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/internal/v1/knowledge/changes":
            internal_changes.append(json.loads(request.content))
        if request.url.path == "/":
            state["seq"] += 1
            return httpx.Response(200, json={"code": "00000", "data": {"id": state["seq"], "objectName": f"eval/{state['seq']}.bin"}})
        return httpx.Response(200, json={"code": "00000", "data": "ok"})

    real_async_client = httpx.AsyncClient

    def client_factory(*args, **kwargs):
        if kwargs.get("base_url"):
            return real_async_client(transport=httpx.MockTransport(handle_gateway), base_url=kwargs["base_url"])
        return real_async_client(transport=httpx.MockTransport(handle_internal))

    class FakeKnowledge:
        def __init__(self, _settings):
            self._uid = 50

        async def scope(self, _token):
            self._uid += 1
            return SimpleNamespace(user_id=self._uid)

    created_dbs: list[object] = []

    class FakeDb:
        def __init__(self):
            self.acl_calls = []
            self.video_calls = []
            created_dbs.append(self)

        def set_doc_acl(self, doc_id, kb_id, user_id, permissions, data_scope):
            self.acl_calls.append((doc_id, kb_id, user_id, permissions, data_scope))

        def supplement_video(self, target, object_name, summary):
            self.video_calls.append((target.refs["video"], object_name, summary))
            target.row_ids["a_mooc_video_summarize"] = [999]

    monkeypatch.setattr("evals.seed.httpx.AsyncClient", client_factory)
    monkeypatch.setattr("evals.seed.KnowledgeClient", FakeKnowledge)
    monkeypatch.setattr("evals.indexing_admin.FixtureDatabase", FakeDb)
    cfg = Settings(ANYNOTE_INTERNAL_SECRET="secret", FILE_SERVICE_URL="http://file", NOTE_SERVICE_URL="http://note")

    capsys.readouterr()
    result = await seed(
        "http://gateway",
        EVALS / "corpus_v2.json",
        tmp_path / "seed_cli_supplements.json",
        with_supplements=True,
        settings=cfg,
    )

    assert len(created_dbs) == 1
    db = created_dbs[0]
    assert len(db.acl_calls) == 1
    assert db.acl_calls[0][3:] == ("77400", 3)
    assert len(db.video_calls) == 1
    doc_id = int(result["refs"]["doc_long_manual"].split(":")[1])
    assert {
        "entityType": "doc",
        "entityId": doc_id,
        "knowledgeBaseId": result["kbIds"]["kb_main"],
        "operation": "UPDATE",
    } in internal_changes
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("acl", [{"permissions": "77400"}, {"dataScope": 3}])
def test_load_corpus_rejects_unpaired_doc_acl_before_seeding(tmp_path, acl):
    """资料 ACL 只配置一个字段时在发起任何造数请求前给出确定错误。

    @author 称霸幼儿园
    """
    corpus_path = tmp_path / "invalid_acl.json"
    corpus_path.write_text(json.dumps({
        "version": 2,
        "personas": [],
        "docs": [{"key": "broken", **acl}],
    }), encoding="utf-8")

    with pytest.raises(ValueError) as captured:
        load_corpus(corpus_path)
    assert str(captured.value) == "permissions 与 dataScope 必须同时配置。"
