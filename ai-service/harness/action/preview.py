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


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _object_lists(value: dict[str, Any]) -> list[str]:
    """返回值为对象列表的字段名。"""
    return [
        key for key, item in value.items()
        if isinstance(item, list) and any(isinstance(entry, dict) for entry in item)
    ]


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


def _visible_item(source: dict[str, Any], visible_length: int, *, list_item: bool) -> dict[str, Any]:
    """生成正文前缀候选，并按需添加独立展示裁剪字段。

    :param source: 含正文的单文档或列表条目
    :param visible_length: 本次保留的正文前缀长度
    :param list_item: 是否为列表条目
    :return: 正文预览候选
    """
    visible = source["content"][:visible_length]
    candidate = {**source, "content": visible}
    if visible_length < len(source["content"]):
        candidate[CONTENT_TRUNCATED_KEY] = True
        next_offset = _next_offset(source, visible)
        if next_offset is not None or not list_item:
            candidate[CONTENT_NEXT_OFFSET_KEY] = next_offset
    return candidate


def _longest_fitting(longest: int, budget: int, render: Callable[[int], str]) -> str | None:
    """二分查找不超过预算的最长正文前缀。

    :param longest: 正文最大长度
    :param budget: 预览字符上限
    :param render: 按正文长度生成完整预览的函数
    :return: 最大可行预览；正文为空仍超预算时返回 None
    """
    best = render(0)
    if len(best) > budget:
        return None
    low, high = 1, longest
    while low <= high:
        middle = (low + high) // 2
        candidate = render(middle)
        if len(candidate) <= budget:
            best, low = candidate, middle + 1
        else:
            high = middle - 1
    return best


def _document_content_preview(value: dict[str, Any], budget: int) -> str | None:
    """收缩单文档正文并保留源分页与独立展示续读元数据。

    :param value: 解析后的结果对象
    :param budget: 预览字符上限
    :return: 预览文本；没有可收缩正文或最小骨架超预算时返回 None
    """
    content = value.get("content")
    if not isinstance(content, str) or not content:
        return None
    return _longest_fitting(
        len(content), budget, lambda length: _dumps(_visible_item(value, length, list_item=False)),
    )


def _is_content_list(items: list[Any]) -> bool:
    """判断列表是否全部由直接含字符串正文的对象组成。"""
    return bool(items) and all(
        isinstance(item, dict) and isinstance(item.get("content"), str)
        for item in items
    )


def _set_omitted(container: dict[str, Any], key: str, count: int) -> None:
    """在列表所在对象上记录省略条数，为零时移除记录。

    :param container: 列表所在对象
    :param key: 列表字段名
    :param count: 省略条数
    """
    omitted = {**container.get(OMITTED_KEY, {}), key: count}
    omitted = {name: value for name, value in omitted.items() if value}
    if omitted:
        container[OMITTED_KEY] = omitted
    else:
        container.pop(OMITTED_KEY, None)


def _content_lists_preview(value: dict[str, Any], lists: list[str], budget: int) -> str | None:
    """优先保留全部正文条目的元数据骨架，必要时才省略尾部，再公平分配正文长度。

    :param value: 解析后的结果对象
    :param lists: 直接含字符串正文的对象列表字段
    :param budget: 预览字符上限
    :return: 合法 JSON 预览；最小骨架超预算时返回 None
    """
    kept = {key: len(value[key]) for key in lists}

    def render(length: int) -> str:
        preview = {
            key: [_visible_item(entry, length, list_item=True) for entry in item[: kept[key]]] if key in lists else item
            for key, item in value.items()
        }
        for key in lists:
            _set_omitted(preview, key, len(value[key]) - kept[key])
        if OMITTED_KEY in preview:
            preview[OMITTED_HINT_KEY] = OMITTED_HINT
        return _dumps(preview)

    if len(render(0)) > budget:
        kept = dict.fromkeys(lists, 0)
        for key in lists:
            while kept[key] < len(value[key]):
                kept[key] += 1
                if len(render(0)) > budget:
                    kept[key] -= 1
                    break
    longest = max((len(entry["content"]) for key in lists for entry in value[key][: kept[key]]), default=0)
    return _longest_fitting(longest, budget, render)


def _without_nested(item: Any) -> dict[str, Any] | None:
    """清空条目的下级列表并记录省略条数。

    :param item: 列表条目
    :return: 只含自身字段的条目；没有下级对象列表时返回 None
    """
    nested = _object_lists(item) if isinstance(item, dict) else []
    if not nested:
        return None
    skeleton = {**item, **{key: [] for key in nested}}
    for key in nested:
        _set_omitted(skeleton, key, len(item[key]))
    return skeleton


def _append_items(container: dict[str, Any], key: str, items: list[Any], fits: Callable[[], bool]) -> bool:
    """按原顺序放入完整条目，首个放不下的条目逐级保留其下级列表的前缀。

    :param container: 预览中列表所在的对象，列表为空且已记录省略条数
    :param key: 列表字段名
    :param items: 原列表
    :param fits: 判断当前整份预览是否仍在预算内
    :return: 是否全部条目都完整保留
    """
    for index, item in enumerate(items):
        container[key].append(item)
        _set_omitted(container, key, len(items) - index - 1)
        if fits():
            continue
        skeleton = _without_nested(item)
        if skeleton is not None:
            container[key][-1] = skeleton
            if fits():
                for name in _object_lists(item):
                    _append_items(skeleton, name, item[name], fits)
                return False
        container[key].pop()
        _set_omitted(container, key, len(items) - index)
        return False
    return True


def _whole_lists_preview(value: dict[str, Any], lists: list[str], budget: int) -> str | None:
    """按原顺序保留无正文对象列表的条目前缀，嵌套列表逐级保留。

    :param value: 解析后的结果对象
    :param lists: 含对象的列表字段
    :param budget: 预览字符上限
    :return: 合法 JSON 预览；空列表骨架超预算时返回 None
    """
    preview = {**value, **{key: [] for key in lists}, OMITTED_HINT_KEY: OMITTED_HINT}
    for key in lists:
        _set_omitted(preview, key, len(value[key]))

    def fits() -> bool:
        return len(_dumps(preview)) <= budget

    if not fits():
        return None
    complete = [_append_items(preview, key, value[key], fits) for key in lists]
    if all(complete):
        del preview[OMITTED_HINT_KEY]
    return _dumps(preview)


def structured_preview(content: str, budget: int) -> str | None:
    """把超长的 JSON 对象结果压成不超过预算的合法 JSON。

    标量与字符串列表等元数据原样保留。正文列表先保留可保留条目的定位并公平收缩正文，
    元数据骨架放不下时才省略尾部；其他对象列表按原顺序保留，首个放不下的条目逐级保留下级列表的前缀。
    省略条数记在列表所在对象的 omitted，单文档与列表条目的展示正文裁剪分别使用
    contentTruncated 和 contentNextOffset 表达。

    :param content: 完整结果
    :param budget: 预览字符上限
    :return: 预览文本；输入形态不支持或最小骨架超预算时返回 None
    """
    try:
        value = json.loads(content)
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    lists = _object_lists(value)
    if not lists:
        return _document_content_preview(value, budget)
    if all(_is_content_list(value[key]) for key in lists):
        return _content_lists_preview(value, lists, budget)
    return _whole_lists_preview(value, lists, budget)
