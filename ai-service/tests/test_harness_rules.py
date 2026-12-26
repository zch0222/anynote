"""Harness 结构门禁：检查依赖边界、文本匹配、评测原文、复杂度与指令长度。

@author 称霸幼儿园
"""

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKED = ("harness", "agents")
BUSINESS_PACKAGES = {"agents", "clients", "fastapi", "retrieval", "tools"}
NATURAL_TEXT = re.compile(r"[一-鿿]|\S\s+\S")
TEXT_METHODS = {"startswith", "endswith", "find", "index", "count"}
COMPLEXITY_RULES = "C901,PLR0911,PLR0912,PLR0915"
INSTRUCTION_LIMIT = 2000

KNOWN_IMPORTS = {
    "harness/action/preview.py -> retrieval.text",
}
KNOWN_TEXT_MATCHES = set()
KNOWN_EVAL_TEXT = set()
KNOWN_COMPLEX = {
    "agents/knowledge_retrieval/citations.py::_citation_rule",
    "harness/action/plane.py::execute",
    "harness/action/preview.py::_content_lists_preview",
    "harness/context/builder.py::_compile_exchange_selection",
    "harness/view/middleware.py::target_label",
}


def _modules():
    """逐个返回受检文件的相对路径与语法树。"""
    for package in CHECKED:
        for path in sorted((ROOT / package).rglob("*.py")):
            yield path.relative_to(ROOT).as_posix(), ast.parse(path.read_text(encoding="utf-8"))


def _function_at(tree: ast.Module, line: int) -> str:
    """返回某一行所在的最内层函数名，不在函数里时为 <module>。"""
    owners = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.lineno <= line <= (node.end_lineno or node.lineno)
    ]
    return max(owners, key=lambda node: node.lineno).name if owners else "<module>"


def _natural_texts(nodes) -> list[ast.Constant]:
    """返回包含自然语言的字符串常量节点。"""
    return [
        node
        for node in nodes
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and NATURAL_TEXT.search(node.value)
    ]


def test_harness_does_not_depend_on_business_packages():
    """循环内核不导入具体 Agent、工具或业务客户端；组装入口 runtime.py 除外。"""
    found = set()
    for name, tree in _modules():
        if not name.startswith("harness/") or name == "harness/runtime.py":
            continue
        for node in ast.walk(tree):
            modules = [node.module or ""] if isinstance(node, ast.ImportFrom) else (
                [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
            )
            found |= {
                f"{name} -> {module}"
                for module in modules
                if module.split(".")[0] in BUSINESS_PACKAGES
            }
    assert found == KNOWN_IMPORTS


def test_code_does_not_match_natural_language_literals():
    """不拿中文或带空格的英文短句去匹配模型回答、证据或历史。"""
    found = set()
    for name, tree in _modules():
        for node in ast.walk(tree):
            if isinstance(node, ast.Compare):
                operands = [node.left, *node.comparators]
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in TEXT_METHODS
            ):
                operands = node.args
            else:
                continue
            if _natural_texts(operands):
                found.add(f"{name}::{_function_at(tree, node.lineno)}")
    assert found == KNOWN_TEXT_MATCHES


def test_eval_corpus_text_is_not_hardcoded():
    """评测语料与题目里的原文不能作为常量出现在生产代码里。"""
    corpus = "\n".join(
        (ROOT / "evals" / name).read_text(encoding="utf-8")
        for name in ("corpus_v2.json", "datasets/agent_v1.jsonl")
    )
    found = set()
    for name, tree in _modules():
        docs = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body
            and isinstance(node.body[0], ast.Expr)
        }
        for node in _natural_texts(ast.walk(tree)):
            text = node.value.strip()
            if (
                id(node) not in docs
                and len(text) >= 6
                and json.dumps(text, ensure_ascii=False)[1:-1] in corpus
            ):
                found.add(f"{name}::{_function_at(tree, node.lineno)}")
    assert found == KNOWN_EVAL_TEXT


def test_function_complexity_stays_within_ruff_defaults():
    """圈复杂度、分支、返回与语句数不超过 ruff 默认阈值。"""
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--isolated",
            "--no-cache",
            "--select",
            COMPLEXITY_RULES,
            "--output-format",
            "json",
            *CHECKED,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    trees = dict(_modules())
    found = set()
    for item in json.loads(result.stdout):
        name = Path(item["filename"]).relative_to(ROOT).as_posix()
        found.add(f"{name}::{_function_at(trees[name], item['location']['row'])}")
    assert found == KNOWN_COMPLEX


def test_instructions_stay_within_length_limit():
    """指令超过上限时先合并或删除旧句子，再加新句子。"""
    for path in sorted((ROOT / "agents").rglob("instructions.md")):
        assert len(path.read_text(encoding="utf-8").strip()) <= INSTRUCTION_LIMIT, path
