"""M16.8 评测语料 v2、PDF/OCR 样本、数据集完整性、种子脚本与检索运行器单元测试。

@author 称霸幼儿园
"""

import io
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pypdf import PdfReader

from core.config import Settings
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

    manual_bytes = build_corpus_pdf(docs["doc_long_manual"])
    manual_reader = PdfReader(io.BytesIO(manual_bytes))
    assert len(manual_reader.pages) == 6
    assert "MSMARCO-ZH" in (manual_reader.pages[2].extract_text() or "")

    scanned_bytes = build_corpus_pdf(docs["doc_scanned_ocr"])
    scanned_parsed = extract_pdf_sections_sync(scanned_bytes, timeout_s=60.0, ocr_enabled=True)
    scanned_text = "\n".join(section.text for section in scanned_parsed.sections).upper()
    assert scanned_parsed.page_count == 2
    assert scanned_parsed.content_mode == "mixed"
    assert all(section.extraction_mode == "ocr" for section in scanned_parsed.sections)
    assert "TITANIUM" in scanned_text and "7391" in scanned_text and "84000" in scanned_text

    mixed_bytes = build_corpus_pdf(docs["doc_mixed_visual"])
    mixed_parsed = extract_pdf_sections_sync(mixed_bytes, timeout_s=60.0, ocr_enabled=True)
    assert mixed_parsed.page_count == 3
    assert mixed_parsed.content_mode == "mixed"
    assert any(section.extraction_mode == "text" for section in mixed_parsed.sections)
    assert any(section.extraction_mode == "ocr" and section.source_region_id for section in mixed_parsed.sections)

    rendered_pages = render_pdf_pages_sync(mixed_bytes, [2, 3], timeout_s=30.0, scale=1.5, longest_side=1200)
    assert [page.page_no for page in rendered_pages] == [2, 3]
    assert all(page.size_bytes > 0 and page.regions for page in rendered_pages)

    inject_bytes = build_corpus_pdf(docs["doc_visual_inject"])
    inject_parsed = extract_pdf_sections_sync(inject_bytes, timeout_s=60.0, ocr_enabled=True)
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


async def test_seed_v2_gateway_only_and_with_supplements(monkeypatch, tmp_path):
    """seed.py 支持 v2 全实体创建：默认跳过补种并用兜底文件 ID，开启补种时上传字幕与图片。"""
    state = {"seq": 100, "patched": {}, "requests": []}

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
            return httpx.Response(200, json={"code": "00000", "data": {"id": seq}})
        return httpx.Response(200, json={"code": "00000", "data": "ok"})

    internal_calls: list[str] = []

    def handle_internal(request: httpx.Request) -> httpx.Response:
        internal_calls.append(request.url.path)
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

        def supplement_video(self, target, object_name, summary):
            self.calls.append((target.refs["video"], object_name, summary))
            target.row_ids["a_mooc_video_summarize"] = [888]

    monkeypatch.setattr("evals.seed.httpx.AsyncClient", client_factory)
    monkeypatch.setattr("evals.seed.KnowledgeClient", FakeKnowledge)
    cfg = Settings(ANYNOTE_INTERNAL_SECRET="secret", FILE_SERVICE_URL="http://file", NOTE_SERVICE_URL="http://note")

    out_default = tmp_path / "seed_default.json"
    result_default = await seed("http://gateway", EVALS / "corpus_v2.json", out_default, with_supplements=False, settings=cfg)
    assert result_default["corpusVersion"] == 2
    assert "doc_mixed_visual" in result_default["refs"]
    assert "mooc_search" in result_default["refs"]
    assert "mooc_video_transcript" not in result_default["refs"]
    assert "transcript:mooc_video_transcript" in result_default["skippedSupplements"]
    assert ("POST", "/api/note/noteTasks/submit") in state["requests"]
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
