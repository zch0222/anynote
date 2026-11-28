"""超长工具结果的结构化预览。

@author 称霸幼儿园
"""

import json
from collections.abc import Callable
from typing import Any

from retrieval.text import utf16_length

OMITTED_KEY = "omitted"
OMITTED_HINT_KEY = "omittedHint"
OMITTED_HINT = "结果超出单次展示上限，各列表只保留了前面的条目，omitted 是省略的条数；需要其余条目时缩小条件、翻页或减少每页条数后再查。"
CONTENT_TRUNCATED_KEY = "contentTruncated"
CONTENT_NEXT_OFFSET_KEY = "contentNextOffset"
Measure = Callable[[str], int]


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _prior_omitted(value: dict[str, Any]) -> dict[str, int] | None:
    """取出上一次预览记下的省略条数，并从结果里移除两个保留字段。

    :param value: 解析后的结果对象
    :return: 省略条数；没有保留字段时为空字典，保留字段不是本模块写入的格式时为 None
    """
    if OMITTED_KEY not in value and OMITTED_HINT_KEY not in value:
        return {}
    omitted = value.pop(OMITTED_KEY, None)
    hint = value.pop(OMITTED_HINT_KEY, None)
    valid = (
        hint == OMITTED_HINT
        and isinstance(omitted, dict)
        and all(isinstance(count, int) and not isinstance(count, bool) and count >= 0 for count in omitted.values())
    )
    return dict(omitted) if valid else None


def _content_source(value: dict[str, Any]) -> tuple[dict[str, Any], str, bool] | None:
    """读取正文与既往展示状态，并移除需要重算的展示字段。

    :param value: 含正文的单文档或列表条目
    :return: 原始字段、当前可见正文和既往裁剪标记；字段冲突时为 None
    """
    content = value.get("content")
    if not isinstance(content, str):
        return None
    has_truncated = CONTENT_TRUNCATED_KEY in value
    has_next_offset = CONTENT_NEXT_OFFSET_KEY in value
    if not has_truncated and not has_next_offset:
        return dict(value), content, False
    truncated = value.get(CONTENT_TRUNCATED_KEY)
    next_offset = value.get(CONTENT_NEXT_OFFSET_KEY)
    valid_offset = next_offset is None or (
        isinstance(next_offset, int) and not isinstance(next_offset, bool) and next_offset >= 0
    )
    if truncated is not True or not valid_offset:
        return None
    source = dict(value)
    source.pop(CONTENT_TRUNCATED_KEY, None)
    source.pop(CONTENT_NEXT_OFFSET_KEY, None)
    return source, content, True


def _next_offset(source: dict[str, Any], visible: str) -> int | None:
    """按源读取实现计算展示正文终点。

    :param source: 含 ref 与 locator 的原始字段
    :param visible: 当前展示正文前缀
    :return: 原读取范围内的续读位置；locator 没有整数 offset 时为 None
    """
    locator = source.get("locator")
    offset = locator.get("offset") if isinstance(locator, dict) else None
    if not isinstance(offset, int) or isinstance(offset, bool):
        return None
    ref = source.get("ref")
    length = len(visible) if isinstance(ref, str) and ref.startswith("doc:") else utf16_length(visible)
    return offset + length


def _visible_item(
    source: dict[str, Any],
    content: str,
    previously_truncated: bool,
    visible_length: int,
    *,
    list_item: bool,
) -> dict[str, Any]:
    """生成正文前缀候选，并按需添加独立展示裁剪字段。

    :param source: 不含展示字段的原始字段
    :param content: 当前可见正文
    :param previously_truncated: 输入是否已经是展示预览
    :param visible_length: 本次保留的正文前缀长度
    :param list_item: 是否为列表条目
    :return: 正文预览候选
    """
    visible = content[:visible_length]
    candidate = {**source, "content": visible}
    if previously_truncated or visible_length < len(content):
        candidate[CONTENT_TRUNCATED_KEY] = True
        next_offset = _next_offset(source, visible)
        if next_offset is not None or not list_item:
            candidate[CONTENT_NEXT_OFFSET_KEY] = next_offset
    return candidate


def _document_content_preview(value: dict[str, Any], budget: int, measure: Measure) -> str | None:
    """收缩单文档正文并保留源分页与独立展示续读元数据。

    :param value: 解析后的结果对象
    :param budget: 预览预算
    :param measure: 完整候选序列化结果的计量函数
    :return: 预览文本；没有可预览正文、字段冲突或最小骨架超预算时返回 None
    """
    parsed = _content_source(value)
    if parsed is None:
        return None
    source, content, previously_truncated = parsed
    if not content and not previously_truncated:
        return None
    best = _dumps(_visible_item(source, content, previously_truncated, 0, list_item=False))
    if measure(best) > budget:
        return None
    low, high = 1, len(content)
    while low <= high:
        middle = (low + high) // 2
        candidate = _dumps(_visible_item(source, content, previously_truncated, middle, list_item=False))
        if measure(candidate) <= budget:
            best, low = candidate, middle + 1
        else:
            high = middle - 1
    return best if measure(best) <= budget else None


def _is_content_list(items: list[Any]) -> bool:
    """判断列表是否全部由直接含字符串正文的对象组成。"""
    return bool(items) and all(
        isinstance(item, dict) and isinstance(item.get("content"), str)
        for item in items
    )


def _drop_empty_omitted(preview: dict[str, Any], omitted: dict[str, int]) -> None:
    """移除值为零的整条省略计数及不再需要的提示字段。"""
    for key in [key for key, count in omitted.items() if count == 0]:
        del omitted[key]
    if omitted:
        preview[OMITTED_KEY] = omitted
        preview[OMITTED_HINT_KEY] = OMITTED_HINT
    else:
        preview.pop(OMITTED_KEY, None)
        preview.pop(OMITTED_HINT_KEY, None)


def _fill_content_entries(
    preview: dict[str, Any],
    entries: list[tuple[str, int, dict[str, Any], str, bool]],
    budget: int,
    measure: Measure,
) -> str | None:
    """用统一正文水位分配剩余预算，短正文完整保留并释放余额。

    :param preview: 已保留条目的空正文骨架
    :param entries: 可分配正文的列表位置与原始快照
    :param budget: 预览预算
    :param measure: 完整候选序列化结果的计量函数
    :return: 搜索到的最大可行预览；骨架超预算时返回 None
    """
    best = _dumps(preview)
    if measure(best) > budget:
        return None
    if not entries:
        return best

    def candidate_at(limit: int) -> str:
        candidate = dict(preview)
        for key in {entry[0] for entry in entries}:
            candidate[key] = list(preview[key])
        for key, index, source, content, previously_truncated in entries:
            candidate[key][index] = _visible_item(
                source, content, previously_truncated, min(limit, len(content)), list_item=True,
            )
        return _dumps(candidate)

    low, high = 1, max(len(content) for _key, _index, _source, content, _previous in entries)
    while low <= high:
        middle = (low + high) // 2
        candidate = candidate_at(middle)
        if measure(candidate) <= budget:
            best, low = candidate, middle + 1
        else:
            high = middle - 1
    return best if measure(best) <= budget else None


def _content_lists_preview(
    value: dict[str, Any],
    lists: list[str],
    prior: dict[str, int],
    budget: int,
    measure: Measure,
) -> str | None:
    """优先保留全部正文条目的元数据骨架，必要时才省略尾部。

    :param value: 不含既往 omitted 字段的结果对象
    :param lists: 直接含字符串正文的对象列表字段
    :param prior: 既往整条省略数
    :param budget: 预览预算
    :param measure: 完整候选序列化结果的计量函数
    :return: 合法 JSON 预览；字段冲突或最小骨架超预算时返回 None
    """
    normalized: dict[str, list[tuple[dict[str, Any], str, bool]]] = {}
    for key in lists:
        parsed = [_content_source(item) for item in value[key]]
        if any(item is None for item in parsed):
            return None
        normalized[key] = [item for item in parsed if item is not None]

    all_preview = {key: [] if key in lists else item for key, item in value.items()}
    all_omitted = dict(prior)
    all_entries: list[tuple[str, int, dict[str, Any], str, bool]] = []
    for key in lists:
        for source, content, previously_truncated in normalized[key]:
            if not content and not previously_truncated:
                skeleton = {**source, "content": ""}
            else:
                skeleton = _visible_item(source, content, previously_truncated, 0, list_item=True)
            all_preview[key].append(skeleton)
            all_entries.append((key, len(all_preview[key]) - 1, source, content, previously_truncated))
    _drop_empty_omitted(all_preview, all_omitted)
    if measure(_dumps(all_preview)) <= budget:
        return _fill_content_entries(all_preview, all_entries, budget, measure)

    preview = {key: [] if key in lists else item for key, item in value.items()}
    omitted = dict(prior)
    for key in lists:
        omitted[key] = omitted.get(key, 0) + len(value[key])
    _drop_empty_omitted(preview, omitted)
    if measure(_dumps(preview)) > budget:
        return None
    entries: list[tuple[str, int, dict[str, Any], str, bool]] = []
    for key in lists:
        for source, content, previously_truncated in normalized[key]:
            skeleton = _visible_item(source, content, previously_truncated, 0, list_item=True)
            preview[key].append(skeleton)
            omitted[key] -= 1
            _drop_empty_omitted(preview, omitted)
            if measure(_dumps(preview)) > budget:
                preview[key].pop()
                omitted[key] = omitted.get(key, 0) + 1
                _drop_empty_omitted(preview, omitted)
                break
            entries.append((key, len(preview[key]) - 1, source, content, previously_truncated))
    _drop_empty_omitted(preview, omitted)
    return _fill_content_entries(preview, entries, budget, measure)


def _whole_lists_preview(
    value: dict[str, Any],
    lists: list[str],
    prior: dict[str, int],
    budget: int,
    measure: Measure,
) -> str | None:
    """按原顺序保留无正文对象列表的完整条目前缀。

    :param value: 不含既往 omitted 字段的结果对象
    :param lists: 含对象的列表字段
    :param prior: 既往整条省略数
    :param budget: 预览预算
    :param measure: 完整候选序列化结果的计量函数
    :return: 合法 JSON 预览；空列表骨架超预算时返回 None
    """
    preview = {key: [] if key in lists else item for key, item in value.items()}
    omitted = dict(prior)
    for key in lists:
        omitted[key] = omitted.get(key, 0) + len(value[key])
    preview[OMITTED_KEY] = omitted
    preview[OMITTED_HINT_KEY] = OMITTED_HINT
    if measure(_dumps(preview)) > budget:
        return None
    for key in lists:
        for item in value[key]:
            preview[key].append(item)
            omitted[key] -= 1
            if measure(_dumps(preview)) > budget:
                preview[key].pop()
                omitted[key] += 1
                break
    _drop_empty_omitted(preview, omitted)
    result = _dumps(preview)
    return result if measure(result) <= budget else None


def _lists_preview(
    value: dict[str, Any],
    lists: list[str],
    prior: dict[str, int],
    budget: int,
    measure: Measure,
) -> str | None:
    """按列表形态选择正文公平收缩或完整条目前缀预览。"""
    if lists and all(_is_content_list(value[key]) for key in lists):
        return _content_lists_preview(value, lists, prior, budget, measure)
    return _whole_lists_preview(value, lists, prior, budget, measure)


def structured_preview(content: str, budget: int, measure: Measure = len) -> str | None:
    """把超长的 JSON 对象结果压成不超过预算的合法 JSON。

    标量与字符串列表等元数据原样保留。正文列表先保留可保留条目的定位并公平收缩正文，
    元数据骨架放不下时才省略尾部；其他对象列表按原顺序整条保留。整条省略数累计到 omitted，
    单文档与列表条目的展示正文裁剪分别使用 contentTruncated 和 contentNextOffset 表达。

    :param content: 完整结果或上一次的预览
    :param budget: 在 measure 量纲下的预览预算
    :param measure: 完整候选序列化结果的计量函数
    :return: 预览文本；输入形态不支持、保留字段冲突或最小骨架超预算时返回 None
    """
    try:
        value = json.loads(content)
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    prior = _prior_omitted(value)
    if prior is None:
        return None
    lists = [
        key for key, item in value.items()
        if isinstance(item, list) and any(isinstance(entry, dict) for entry in item)
    ]
    if not lists and not prior:
        return _document_content_preview(value, budget, measure)
    return _lists_preview(value, lists, prior, budget, measure)
