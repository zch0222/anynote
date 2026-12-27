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


def _outline_node(ref: str, children: list[dict]) -> dict:
    """构造带下级条目的目录节点。"""
    return {"evidenceId": f"E-{ref}", "ref": ref, "title": f"{ref} 课程内容讲解", "children": children}


def _refs(nodes: list[dict]) -> list[str]:
    """按展示顺序列出目录树里的全部引用。"""
    return [ref for node in nodes for ref in (node["ref"], *_refs(node.get("children", [])))]


def _omitted_total(node: dict) -> int:
    """累加目录树各级记录的省略条数。"""
    nested = sum(_omitted_total(child) for child in node.get("children", node.get("nodes", [])))
    return nested + sum(node.get(OMITTED_KEY, {}).values())


def test_oversized_nested_outline_keeps_a_prefix_at_every_level():
    """一门课的章节目录放不下时逐级保留前面的条目，并在所在层级记录省略条数。

    @author 称霸幼儿园
    """
    chapters = [
        _outline_node(f"mooc_item:{chapter}0", [_outline_node(f"mooc_item:{chapter}{index}", []) for index in range(1, 8)])
        for chapter in range(1, 9)
    ]
    nodes = [_outline_node("mooc:1", chapters)]
    content = _dumps({"ref": "kb:1", "nodes": nodes, "total": 1, "hasMore": False})
    budget = len(content) * 3 // 4

    preview = structured_preview(content, budget)
    payload = json.loads(preview)

    shown = _refs(payload["nodes"])
    assert len(preview) <= budget
    assert shown == _refs(nodes)[: len(shown)]
    assert len(shown) > 40
    course = payload["nodes"][0]
    assert OMITTED_KEY not in payload
    assert payload[OMITTED_HINT_KEY] == OMITTED_HINT
    assert course["children"][0] == chapters[0]
    assert course[OMITTED_KEY] == {"children": 8 - len(course["children"])}
    last = course["children"][-1]
    assert len(last["children"]) + last.get(OMITTED_KEY, {}).get("children", 0) == 7
    assert (payload["total"], payload["hasMore"]) == (1, False)


def test_whole_result_within_budget_has_no_omitted_fields():
    """去掉多余空白后能完整放下时不添加省略字段。

    @author 称霸幼儿园
    """
    value = {"nodes": [_outline_node("mooc:1", [_outline_node("mooc_item:1", [])])]}
    content = json.dumps(value, ensure_ascii=False, indent=4)

    assert json.loads(structured_preview(content, len(content) - 1)) == value


def test_nested_prefix_counts_later_siblings_as_omitted():
    """首个放不下的条目只保留部分下级，其后的同级条目计入省略条数。

    @author 称霸幼儿园
    """
    nodes = [_outline_node(f"mooc:{index}", [_outline_node(f"mooc_item:{index}{sub}", []) for sub in range(6)])
             for index in range(1, 5)]
    content = _dumps({"nodes": nodes})

    payload = json.loads(structured_preview(content, len(content) // 2))

    kept = payload["nodes"]
    assert kept[0] == nodes[0]
    assert 0 < len(kept[-1]["children"]) < 6
    assert kept[-1][OMITTED_KEY] == {"children": 6 - len(kept[-1]["children"])}
    assert payload[OMITTED_KEY] == {"nodes": 4 - len(kept)}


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


def test_metadata_alone_over_budget_falls_back():
    """元数据本身超出预算时不做结构化预览。"""
    rows = [{"id": index} for index in range(50)]
    assert structured_preview(_dumps({"note": "y" * 400, "rows": rows}), 300) is None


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


def test_content_list_omits_only_the_tail_when_skeletons_do_not_fit():
    """元数据骨架放不下时只省略尾部条目，并记录省略条数。"""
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


def test_original_empty_document_does_not_invent_display_truncation():
    """原始空正文且未展示裁剪时不添加裁剪字段。"""
    assert structured_preview(_dumps({"ref": "note:1", "content": ""}), 1000) is None


def test_document_display_offset_is_null_when_locator_offset_is_not_integer():
    """locator.offset 非整数时保留裁剪状态并显式返回空续读点。"""
    source = {"ref": "note:1", "locator": {"offset": "0"}, "content": "正文"}
    expected = {**source, "content": "", "contentTruncated": True, "contentNextOffset": None}

    preview = structured_preview(_dumps(source), len(_dumps(expected)))

    assert json.loads(preview) == expected
