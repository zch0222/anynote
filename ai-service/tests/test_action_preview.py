"""大结果结构化预览的单元测试。

@author 称霸幼儿园
"""

import json

import pytest

from harness.action.preview import OMITTED_HINT, OMITTED_HINT_KEY, OMITTED_KEY, structured_preview


def _dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def test_lists_keep_a_prefix_of_whole_items_and_metadata_stays():
    """每个对象列表从前往后保留完整条目，标量与字符串列表原样保留，并记录各列表省略的条数。"""
    results = [{"evidenceId": f"E{index}", "title": "标题" * 10} for index in range(20)]
    related = [{"ref": f"note:{index}"} for index in range(3)]
    content = _dumps({"results": results, "related": related, "total": 23, "notices": ["语义检索不可用"]})

    preview = structured_preview(content, 700)
    payload = json.loads(preview)

    assert len(preview) <= 700
    assert payload["total"] == 23
    assert payload["notices"] == ["语义检索不可用"]
    assert payload["results"] == results[: len(payload["results"])]
    assert payload["related"] == related[: len(payload["related"])]
    expected = {key: total - len(payload[key]) for key, total in (("results", 20), ("related", 3))}
    assert payload[OMITTED_KEY] == {key: count for key, count in expected.items() if count}
    assert payload[OMITTED_KEY]["results"] > 0
    assert payload[OMITTED_HINT_KEY]


def test_budget_is_filled_as_far_as_whole_items_allow():
    """再多放一条就会超出预算时才停止，不会过早截断。"""
    rows = [{"id": index, "text": "abcdefghij"} for index in range(40)]
    content = _dumps({"rows": rows, "count": 40})

    for budget in range(260, 600, 37):
        payload = json.loads(structured_preview(content, budget))
        kept = len(payload["rows"])
        payload["rows"] = rows[: kept + 1]
        payload[OMITTED_KEY] = {"rows": 40 - kept - 1}
        assert len(_dumps(payload)) > budget


def test_shrinking_a_preview_again_accumulates_omitted_counts():
    """上下文预算不足时对预览再收缩，省略条数累加，展示与省略之和仍等于原总数。"""
    rows = [{"id": index, "text": "abcdefghij"} for index in range(40)]
    first = structured_preview(_dumps({"rows": rows, "count": 40}), 600)
    second = structured_preview(first, 300)
    payload = json.loads(second)

    assert len(second) <= 300
    assert len(payload["rows"]) < len(json.loads(first)["rows"])
    assert payload["rows"] == rows[: len(payload["rows"])]
    assert payload[OMITTED_KEY] == {"rows": 40 - len(payload["rows"])}
    assert payload["count"] == 40


def test_single_document_content_is_shrunk_as_valid_json():
    """单文档结果预算不足时收缩正文字段，保留合法 JSON 与定位元数据。"""
    body = "正文" * 400
    content = _dumps({
        "evidenceId": "E1",
        "ref": "note:1",
        "subtype": None,
        "title": "笔记",
        "locator": {"offset": 0, "heading": "第一章"},
        "truncated": False,
        "nextOffset": None,
        "notices": [],
        "content": body,
    })

    preview = structured_preview(content, 300)
    payload = json.loads(preview)

    assert len(preview) <= 300
    assert payload["evidenceId"] == "E1"
    assert payload["ref"] == "note:1"
    assert payload["locator"] == {"offset": 0, "heading": "第一章"}
    assert payload["truncated"] is False
    assert payload["nextOffset"] is None
    assert payload["content"]
    assert body.startswith(payload["content"])
    assert len(payload["content"]) < len(body)
    assert payload["contentTruncated"] is True
    assert payload["contentNextOffset"] == len(payload["content"])


def test_unstructured_content_has_no_structured_preview():
    """非 JSON、顶层不是对象、没有对象列表时交还调用方按字符截取。"""
    assert structured_preview("x" * 300, 100) is None
    assert structured_preview(_dumps([{"id": index} for index in range(50)]), 100) is None
    assert structured_preview(_dumps({"text": "y" * 300, "tags": ["a"] * 30}), 100) is None


def test_metadata_alone_over_budget_or_reserved_key_falls_back():
    """元数据本身超出预算，或工具结果自己用了同名保留字段时不做结构化预览。"""
    rows = [{"id": index} for index in range(50)]
    assert structured_preview(_dumps({"note": "y" * 400, "rows": rows}), 300) is None
    assert structured_preview(_dumps({OMITTED_KEY: 1, "rows": rows}), 300) is None
    assert structured_preview(_dumps({OMITTED_KEY: {"rows": 2}, OMITTED_HINT_KEY: "别的说明", "rows": rows}), 300) is None


def test_content_list_preserves_locations_and_shrinks_long_content_fairly():
    """长命中只收缩正文，全部定位与后面的短命中继续保留。"""
    rows = [
        {
            "evidenceId": "E1", "ref": "note:1", "locator": {"line": 2},
            "content": "长" * 10000,
        },
        {
            "evidenceId": "E2", "ref": "note:2", "locator": {"line": 8},
            "content": "较短命中",
        },
    ]
    minimum = {
        "results": [
            {**rows[0], "content": "", "contentTruncated": True},
            rows[1],
        ]
    }
    budget = len(_dumps(minimum)) + 80

    preview = structured_preview(_dumps({"results": rows}), budget)
    payload = json.loads(preview)

    assert len(preview) <= budget
    assert [row["evidenceId"] for row in payload["results"]] == ["E1", "E2"]
    assert [row["locator"] for row in payload["results"]] == [{"line": 2}, {"line": 8}]
    first, second = payload["results"]
    assert 0 < len(first["content"]) < len(rows[0]["content"])
    assert rows[0]["content"].startswith(first["content"])
    assert first["contentTruncated"] is True
    assert "contentNextOffset" not in first
    assert second["content"] == rows[1]["content"]
    assert "contentTruncated" not in second
    assert OMITTED_KEY not in payload


def test_content_list_omits_only_tail_when_metadata_skeletons_do_not_fit():
    """元数据骨架超预算时只省略尾部，并累计既往整条省略数。"""
    rows = [
        {"evidenceId": "E1", "ref": "note:1", "locator": {"line": 1}, "content": "长" * 500},
        {"evidenceId": "E2", "ref": "note:2", "title": "长标题" * 200,
         "locator": {"line": 2}, "content": "短"},
    ]
    expected = {
        "results": [{**rows[0], "content": "", "contentTruncated": True}],
        "omitted": {"results": 3},
        "omittedHint": OMITTED_HINT,
    }
    content = _dumps({"results": rows, "omitted": {"results": 2}, "omittedHint": OMITTED_HINT})
    budget = len(_dumps(expected))

    preview = structured_preview(content, budget)

    assert len(preview) <= budget
    assert json.loads(preview) == expected


def test_content_list_omits_last_skeleton_without_prior_omitted_counts():
    """单列表既往无省略计数时，最后一条骨架放不下仍保留正确省略数。"""
    rows = [
        {"evidenceId": "E1", "ref": "note:1", "locator": {"line": 1}, "content": "长" * 500},
        {"evidenceId": "E2", "ref": "note:2", "title": "长标题" * 200,
         "locator": {"line": 2}, "content": "短"},
    ]
    expected = {
        "results": [{**rows[0], "content": "", "contentTruncated": True}],
        "omitted": {"results": 1},
        "omittedHint": OMITTED_HINT,
    }
    budget = len(_dumps(expected))

    preview = structured_preview(_dumps({"results": rows}), budget)

    assert len(preview) <= budget
    assert json.loads(preview) == expected


@pytest.mark.parametrize(
    ("ref", "locator", "expected_offset"),
    [
        ("note:1", {"offset": 7, "heading": "第一章"}, 10),
        ("note:1", {"offset": 7, "startLine": 3, "endLine": 8}, 10),
        ("doc:1", {"offset": 7, "pageStart": 2, "pageEnd": 2}, 9),
        ("mooc_item:1", {"offset": 7, "startTimeMs": 1000, "endTimeMs": 2000}, 10),
    ],
)
def test_document_display_offset_uses_source_unit_and_preserves_source_pagination(
    ref, locator, expected_offset,
):
    """展示续读按 doc 字符或其他正文 UTF-16 计算，源分页字段不变。"""
    body = "😀字" + "后" * 100
    source = {
        "evidenceId": "E1", "ref": ref, "subtype": None, "title": "标题", "locator": locator,
        "content": body, "truncated": True, "nextOffset": 999, "notices": ["原始分页提示"],
    }
    visible = "😀字"
    expected = {
        **source, "content": visible, "contentTruncated": True, "contentNextOffset": expected_offset,
    }
    budget = len(_dumps(expected))

    preview = structured_preview(_dumps(source), budget)

    assert len(preview) <= budget
    assert json.loads(preview) == expected


def test_document_repreview_recalculates_from_original_offset_including_empty_content():
    """二次预览不累加旧终点，空可见正文也保留展示裁剪状态。"""
    source = {
        "evidenceId": "E1", "ref": "note:1", "locator": {"offset": 11},
        "content": "abcdef", "truncated": False, "nextOffset": None, "notices": [],
    }

    def expected(visible: str, next_offset: int) -> dict:
        return {
            **source, "content": visible, "contentTruncated": True, "contentNextOffset": next_offset,
        }

    first = structured_preview(_dumps(source), len(_dumps(expected("abcd", 15))))
    second = structured_preview(first, len(_dumps(expected("ab", 13))))
    third = structured_preview(second, len(_dumps(expected("", 11))))

    assert json.loads(first) == expected("abcd", 15)
    assert json.loads(second) == expected("ab", 13)
    assert json.loads(third) == expected("", 11)


def test_content_list_computes_display_offset_when_locator_has_offset():
    """列表条目仅在定位含 offset 时返回对应单位的展示续读点。"""
    row = {
        "evidenceId": "E1", "ref": "note:1", "locator": {"offset": 4, "startLine": 2, "endLine": 2},
        "content": "😀字后",
    }
    expected = {**row, "content": "😀", "contentTruncated": True, "contentNextOffset": 6}
    budget = len(_dumps({"results": [expected]}))

    preview = structured_preview(_dumps({"results": [row]}), budget)

    assert json.loads(preview) == {"results": [expected]}


def test_structured_preview_uses_the_supplied_measure_for_all_candidates():
    """预览骨架与正文候选统一使用调用方提供的量纲。"""
    source = {"ref": "note:1", "locator": {"offset": 0}, "content": "字" * 100}
    expected = {**source, "content": "字字", "contentTruncated": True, "contentNextOffset": 2}

    def measure(content: str) -> int:
        return len(content.encode("utf-8"))

    budget = measure(_dumps(expected))
    preview = structured_preview(_dumps(source), budget, measure=measure)

    assert measure(preview) <= budget
    assert json.loads(preview) == expected


@pytest.mark.parametrize(
    "fields",
    [
        {"contentTruncated": False},
        {"contentTruncated": "true"},
        {"contentNextOffset": 1},
        {"contentTruncated": True, "contentNextOffset": -1},
        {"contentTruncated": True, "contentNextOffset": True},
        {"contentTruncated": True, "contentNextOffset": "1"},
    ],
)
def test_display_reserved_field_conflicts_fall_back(fields):
    """非法展示裁剪字段组合不做结构化预览。"""
    source = {"ref": "note:1", "locator": {"offset": 0}, "content": "正文", **fields}
    assert structured_preview(_dumps(source), 1000) is None


def test_original_empty_document_does_not_invent_display_truncation():
    """原始空正文且未展示裁剪时不添加裁剪字段。"""
    assert structured_preview(_dumps({"ref": "note:1", "content": ""}), 1000) is None


def test_document_display_offset_is_null_when_locator_offset_is_not_integer():
    """locator.offset 非整数时保留裁剪状态并显式返回空续读点。"""
    source = {"ref": "note:1", "locator": {"offset": "0"}, "content": "正文"}
    expected = {**source, "content": "", "contentTruncated": True, "contentNextOffset": None}

    preview = structured_preview(_dumps(source), len(_dumps(expected)))

    assert json.loads(preview) == expected
