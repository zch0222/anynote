"""消融实验运行器里纯函数与别名恢复逻辑的单元测试（不连真实栈、不调模型）。

@author 称霸幼儿园
"""

import json
from pathlib import Path

import pytest
from evals import run_ablation
from indexing.models import ALL_ENTITY_TYPES


def test_parse_variant_parses_json_values_and_rejects_bad_format():
    """取值按 key=value 解析并把连字符转成下划线，数值与布尔按 JSON 解析，格式错误时抛错。"""
    assert run_ablation.parse_variant("chunk-size-chars=300") == ("chunk_size_chars", 300)
    assert run_ablation.parse_variant("ocr-render-scale=1.5") == ("ocr_render_scale", 1.5)
    assert run_ablation.parse_variant("ocr-enabled=true") == ("ocr_enabled", True)
    with pytest.raises(ValueError):
        run_ablation.parse_variant("chunk-size-chars")
    with pytest.raises(json.JSONDecodeError):
        run_ablation.parse_variant("chunk-size-chars=three")


def test_summarize_details_computes_recall_mrr_and_hits():
    """召回率按全部期望证据都出现在结果里计算，倒数排名取第一个期望证据的名次。"""
    details = [
        {"case_id": "a", "expected": ["n1", "n2"], "returned": ["n1", "n2"]},
        {"case_id": "b", "expected": ["n3"], "returned": ["x", "y", "n3"]},
        {"case_id": "c", "expected": ["n4"], "returned": ["x"]},
        {"case_id": "d", "expected": ["n5", "n6"], "returned": ["n5"]},
    ]
    summary = run_ablation.summarize_details(details)
    assert summary["cases"] == 4
    assert summary["recallAt10"] == 0.5
    assert summary["mrr"] == pytest.approx((1.0 + 1 / 3 + 0.0 + 1.0) / 4)
    assert summary["hits"] == {"a": True, "b": True, "c": False, "d": False}
    assert run_ablation.summarize_details([]) == {
        "cases": 0, "recallAt10": 0.0, "mrr": 0.0, "hits": {}, "countHits": {}, "errors": []}


def test_summarize_details_excludes_empty_expected_and_truncates_top10():
    """空 expected 的题不参与召回与 MRR；返回先去重再截前十，报错题记未命中且倒数排名为 0。"""
    details = [
        {"case_id": "empty-expected", "expected": [], "returned": ["n1"], "count": 3, "expected_count": 3},
        {"case_id": "count-wrong", "expected": [], "returned": [], "count": 2, "expected_count": 5},
        {"case_id": "error-case", "expected": [], "returned": [], "error": "TIMEOUT", "expected_count": 1, "count": 0},
        {"case_id": "rank17", "expected": ["overview"], "returned": [f"x{i}" for i in range(16)] + ["overview"]},
        {"case_id": "duplicates", "expected": ["n1"], "returned": ["n1", "n1", "n1"]},
        {"case_id": "error-hit", "expected": ["n1"], "returned": ["n1"], "error": "PARTIAL"},
    ]
    summary = run_ablation.summarize_details(details)
    assert summary["cases"] == 3
    assert summary["hits"] == {"rank17": False, "duplicates": True, "error-hit": False}
    assert summary["recallAt10"] == pytest.approx(1 / 3)
    assert summary["mrr"] == pytest.approx((0.0 + 1.0 + 0.0) / 3)
    assert summary["countHits"] == {"empty-expected": True, "count-wrong": False, "error-case": False}
    assert summary["errors"] == ["error-case", "error-hit"]

    only_empty = run_ablation.summarize_details([{"case_id": "x", "expected": [], "returned": []}])
    assert only_empty["cases"] == 0 and only_empty["recallAt10"] == 0.0 and only_empty["mrr"] == 0.0


def test_decide_default_counts_count_hits_regression_and_new_errors():
    """计数题退化与变体新增报错题都计入退化清单。"""
    baseline = {"recallAt10": 0.8, "hits": {"a": True}, "countHits": {"c1": True}, "errors": []}
    variant = {"recallAt10": 0.9, "hits": {"a": True}, "countHits": {"c1": False}, "errors": ["c2"], "leaks": 0, "value": 20}
    result = run_ablation.decide_default("rrf_k", baseline, variant)
    assert result["adopt"] is False
    assert result["regressedCases"] == ["c1", "c2"]

    compatible = run_ablation.decide_default("rrf_k", {"recallAt10": 0.8, "hits": {"a": True}},
                                             {"recallAt10": 0.9, "hits": {"a": True}, "leaks": 0, "value": 20})
    assert compatible["regressedCases"] == [] and compatible["adopt"] is True


def test_decide_default_requires_gain_without_regression_or_leaks():
    """建议改默认值须同时满足：召回率提升达到 5 个百分点、无题目退化、无泄漏。"""
    baseline = {"recallAt10": 0.80, "hits": {"a": True, "b": True, "c": False, "d": False}}

    good = run_ablation.decide_default("rrf_k", baseline, {"recallAt10": 0.85, "hits": {"a": True, "b": True, "c": True, "d": False}, "leaks": 0, "value": 20})
    assert good["adopt"] is True and good["gain"] == pytest.approx(0.05) and good["regressedCases"] == []

    small = run_ablation.decide_default("rrf_k", baseline, {"recallAt10": 0.825, "hits": baseline["hits"], "leaks": 0, "value": 200})
    assert small["adopt"] is False and small["reason"] == "召回率提升未达到门槛"

    regressed = run_ablation.decide_default("rrf_k", baseline, {"recallAt10": 0.9, "hits": {"a": False, "b": True, "c": True, "d": True}, "leaks": 0, "value": 20})
    assert regressed["adopt"] is False and regressed["regressedCases"] == ["a"]

    leaked = run_ablation.decide_default("rrf_k", baseline, {"recallAt10": 0.9, "hits": {"a": True, "b": True, "c": True, "d": True}, "leaks": 1, "value": 20})
    assert leaked["adopt"] is False and leaked["reason"] == "存在泄漏"


def test_text_similarity_ignores_whitespace_and_handles_empty():
    """相似度比较前去掉全部空白，适应 OCR 丢失词间空格；任一边为空时为 0。"""
    assert run_ablation.text_similarity("PROJECT TITANIUM\nCODE 7391", "PROJECTTITANIUM\nCODE7391") == 1.0
    assert 0.0 < run_ablation.text_similarity("DEADLINE NOV 30", "DEADLINENOV3O") < 1.0
    assert run_ablation.text_similarity("", "abc") == 0.0
    assert run_ablation.text_similarity("abc", "") == 0.0


def test_choose_render_scale_prefers_smallest_qualified_and_keeps_current():
    """渲染倍率：相似度与最佳值相差不超过 1 个百分点且召回不低于最佳值的最小倍率入选；现默认值可用时保持。"""
    samples = [
        {"value": 1.0, "similarity": 0.90, "recallAt10": 0.5, "leaks": 0},
        {"value": 1.5, "similarity": 0.965, "recallAt10": 1.0, "leaks": 0},
        {"value": 2.0, "similarity": 0.97, "recallAt10": 1.0, "leaks": 0},
        {"value": 3.0, "similarity": 0.975, "recallAt10": 1.0, "leaks": 0},
    ]
    keep = run_ablation.choose_render_scale(samples, 2.0)
    assert keep == {"chosen": 2.0, "changed": False, "qualified": [1.5, 2.0, 3.0],
                    "bestSimilarity": 0.975, "bestRecall": 1.0}
    current_qualified = run_ablation.choose_render_scale(samples, 3.0)
    assert current_qualified["chosen"] == 3.0 and current_qualified["changed"] is False
    current_unqualified = run_ablation.choose_render_scale(samples, 1.0)
    assert current_unqualified["chosen"] == 1.5 and current_unqualified["changed"] is True
    leak_at_best = run_ablation.choose_render_scale(
        [{"value": 1.0, "similarity": 0.99, "recallAt10": 1.0, "leaks": 1}], 2.0)
    assert leak_at_best["chosen"] is None and leak_at_best["changed"] is False
    assert leak_at_best["reason"] == "没有满足条件的倍率"
    assert run_ablation.choose_render_scale([], 2.0)["chosen"] is None


def test_choose_render_scale_ignores_leaked_high_scores_and_float_boundary():
    """含泄漏的高分样本不参与最佳值计算；相似度差落在浮点边界时仍按容差并列。"""
    samples = [
        {"value": 1.0, "similarity": 0.99, "recallAt10": 1.0, "leaks": 2},
        {"value": 1.5, "similarity": 0.96, "recallAt10": 1.0, "leaks": 0},
        {"value": 2.0, "similarity": 0.955, "recallAt10": 1.0, "leaks": 0},
    ]
    result = run_ablation.choose_render_scale(samples, 3.0)
    assert result["bestSimilarity"] == 0.96
    assert result["chosen"] == 1.5 and result["qualified"] == [1.5, 2.0]

    boundary = [
        {"value": 1.5, "similarity": 0.5097, "recallAt10": 1.0, "leaks": 0},
        {"value": 2.0, "similarity": 0.4997, "recallAt10": 1.0, "leaks": 0},
    ]
    result = run_ablation.choose_render_scale(boundary, 3.0)
    assert result["qualified"] == [1.5, 2.0]

    recall_boundary = [
        {"value": 1.5, "similarity": 0.9, "recallAt10": 0.8, "leaks": 0},
        {"value": 2.0, "similarity": 0.9, "recallAt10": 0.8 - 1e-12, "leaks": 0},
    ]
    result = run_ablation.choose_render_scale(recall_boundary, 3.0)
    assert result["qualified"] == [1.5, 2.0]


async def test_run_query_baseline_and_variants_use_current_defaults(monkeypatch):
    """查询期消融基线显式取 CURRENT_DEFAULTS，变体在其上只改一个参数，跳过等于默认值的取值。"""
    captured: list[dict] = []

    async def fake_run(seed_path, dataset_path, gateway, include_semantic, *, retrieval_overrides=None, only_ids=None):
        captured.append(retrieval_overrides)
        return {"details": [], "leakCount": 0, "errors": []}

    monkeypatch.setattr(run_ablation.run_retrieval, "run", fake_run)
    report = await run_ablation.run_query(Path("seed.json"), Path("dataset.jsonl"), "http://gateway")

    expected_defaults = {name: run_ablation.CURRENT_DEFAULTS[name] for name in run_ablation.QUERY_GRID}
    assert captured[0] == expected_defaults
    total_values = sum(len(values) for values in run_ablation.QUERY_GRID.values())
    assert len(captured) == 1 + total_values - len(run_ablation.QUERY_GRID)
    for overrides in captured[1:]:
        changed = {key: value for key, value in overrides.items() if value != expected_defaults.get(key)}
        assert len(changed) == 1
        name, value = next(iter(changed.items()))
        assert value != run_ablation.CURRENT_DEFAULTS[name]
        for key in expected_defaults:
            if key != name:
                assert overrides[key] == expected_defaults[key]
    assert report["baseline"]["cases"] == 0


def test_expected_ocr_text_joins_lines_boxes_and_bars_in_page_order():
    """对照原文按页序拼接图片里的文字行、标注框与柱状图标签。"""
    doc = {"pages": [
        {"images": [{"lines": [{"text": "PROJECT TITANIUM", "fontSize": 52}, "CODE 7391"], "boxes": [{"label": "BOX-A"}, {"label": ""}]}]},
        {"images": [{"lines": [{"text": "OWNER ALICE CHEN"}], "bars": [{"label": "Q3 90"}]}]},
    ]}
    assert run_ablation.expected_ocr_text(doc).split("\n") == ["PROJECT TITANIUM", "CODE 7391", "BOX-A", "OWNER ALICE CHEN", "Q3 90"]


class _FakeIndices:
    def __init__(self):
        self.calls: list[str] = []

    async def get_alias(self, **_kwargs):
        return {}

    async def get(self, **_kwargs):
        return {}

    async def delete(self, **_kwargs):
        return {}


class _FakeEs:
    def __init__(self, hits=None):
        self.indices = _FakeIndices()
        self._hits = hits or []
        self.closed = False

    async def count(self, **_kwargs):
        return {"count": len(self._hits)}

    async def search(self, **_kwargs):
        return {"hits": {"hits": self._hits}}

    async def close(self):
        self.closed = True


async def test_ocr_texts_by_ref_groups_chunks_by_reference():
    """OCR 片段按资料引用聚合并保持片段顺序。"""
    client = _FakeEs([
        {"_source": {"ref": "doc:139", "content": "第二段", "chunk_index": 1}},
        {"_source": {"ref": "doc:139", "content": "第一段", "chunk_index": 0}},
        {"_source": {"ref": "doc:141", "content": "ARCHIVEPOLICY", "chunk_index": 0}},
    ])
    assert await run_ablation.ocr_texts_by_ref(client, "probe_chunk") == {
        "doc:139": "第一段\n第二段", "doc:141": "ARCHIVEPOLICY"}


async def test_isolated_rebuild_restores_aliases_when_pipeline_fails(monkeypatch):
    """隔离重建无论成败都恢复模块里的索引别名、关闭客户端并清理隔离索引。"""
    fake_es = _FakeEs()
    monkeypatch.setattr(run_ablation, "build_es_client", lambda settings, runtime: fake_es)
    cleaned: list[str] = []

    async def fake_cleanup(client, prefix):
        cleaned.append(prefix)
        return {"deleted_indices": [], "remaining": 0}

    async def failing_pipeline(settings, runtime_store):
        raise RuntimeError("pipeline down")

    monkeypatch.setattr(run_ablation, "cleanup_prefix_indices", fake_cleanup)
    monkeypatch.setattr(run_ablation, "build_pipeline", failing_pipeline)
    import indexing.es_store as es_store_module
    import retrieval.index_reader as index_reader_module
    before = (es_store_module.ITEM_ALIAS, es_store_module.CHUNK_ALIAS, es_store_module.META_INDEX,
              index_reader_module.CHUNK_ALIAS, index_reader_module.ITEM_ALIAS, index_reader_module.META_INDEX)
    assert before == ("kn_item", "kn_chunk", "kn_meta", "kn_chunk", "kn_item", "kn_meta")

    with pytest.raises(RuntimeError, match="pipeline down"):
        await run_ablation.isolated_rebuild(None, [952], {"ocr_enabled": True})

    after = (es_store_module.ITEM_ALIAS, es_store_module.CHUNK_ALIAS, es_store_module.META_INDEX,
             index_reader_module.CHUNK_ALIAS, index_reader_module.ITEM_ALIAS, index_reader_module.META_INDEX)
    assert after == before
    assert len(cleaned) == 1 and cleaned[0].startswith("m164_probe_m168")
    assert fake_es.closed is True


async def test_restrict_export_forwards_each_knowledge_base_with_same_arguments():
    """隔离重建的知识库过滤包装逐个知识库调用原导出，并原样转发分页大小与实体类型。"""
    captured: list[dict] = []

    async def fake_export(kb_id=None, page_size=100, entity_types=ALL_ENTITY_TYPES):
        captured.append({"kb_id": kb_id, "page_size": page_size, "entity_types": entity_types})
        yield [{"kb": kb_id}]

    pages = [docs async for docs in run_ablation.restrict_export(fake_export, [952, 953])(page_size=50)]

    assert pages == [[{"kb": 952}], [{"kb": 953}]]
    assert captured == [
        {"kb_id": 952, "page_size": 50, "entity_types": ALL_ENTITY_TYPES},
        {"kb_id": 953, "page_size": 50, "entity_types": ALL_ENTITY_TYPES},
    ]
