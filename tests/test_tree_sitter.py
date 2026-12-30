"""Unit tests for the generic Tree-sitter AST/CST reducer."""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from bug_bonsai.algorithms import detect_strategy
from bug_bonsai.algorithms.tree_sitter_ast import (
    _apply_deletions,
    _expand_comma_delimiter,
    _expand_span_to_line,
    tree_sitter_shrink,
)
from bug_bonsai.models import Outcome
from bug_bonsai.runner import CODE_STRATEGIES, shrink_file


def test_detect_strategy_for_tree_sitter_extensions() -> None:
    assert detect_strategy("app.js") == ("tree_sitter", "javascript")
    assert detect_strategy("component.tsx") == ("tree_sitter", "tsx")
    assert detect_strategy("types.ts") == ("tree_sitter", "typescript")
    assert detect_strategy("script.luau") == ("tree_sitter", "luau")
    assert detect_strategy("script.lua") == ("tree_sitter", "lua")
    assert detect_strategy("main.go") == ("tree_sitter", "go")
    assert detect_strategy("lib.rs") == ("tree_sitter", "rust")
    assert detect_strategy("query.sql") == ("tree_sitter", "sql")
    assert detect_strategy("engine.cpp") == ("tree_sitter", "cpp")
    assert "tree_sitter" in CODE_STRATEGIES


def test_span_expansion_and_deletion_helpers() -> None:
    src = b"alpha();\n  beta();\ngamma();\n"
    s, e = _expand_span_to_line(src, src.index(b"beta();"), src.index(b"beta();") + len(b"beta();"))
    assert src[s:e] == b"  beta();\n"
    assert _apply_deletions(src, [(src.index(b"beta();"), src.index(b"beta();") + len(b"beta();"))]) == b"alpha();\ngamma();\n"

    arg_src = b"f(a, b, c)"
    cs, ce = _expand_comma_delimiter(arg_src, arg_src.index(b"b"), arg_src.index(b"b") + 1)
    assert arg_src[:cs] + arg_src[ce:] == b"f(a, c)"

    cs2, ce2 = _expand_comma_delimiter(arg_src, arg_src.index(b"c"), arg_src.index(b"c") + 1)
    assert arg_src[:cs2] + arg_src[ce2:] == b"f(a, b)"


@dataclass
class _FakeNode:
    type: str
    start_byte: int
    end_byte: int
    children: list[_FakeNode] = field(default_factory=list)
    named_children: list[_FakeNode] = field(default_factory=list)
    has_error: bool = False


class _FakeTree:
    def __init__(self, root: _FakeNode) -> None:
        self.root_node = root


class _FakeLineLangParser:
    """Minimal deterministic CST parser splitting semicolon-terminated lines."""

    def __init__(self, *, reject_token: bytes | None = None) -> None:
        self.reject_token = reject_token

    def parse(self, data: bytes) -> _FakeTree:
        if self.reject_token and self.reject_token in data:
            return _FakeTree(_FakeNode("program", 0, len(data), has_error=True))

        children: list[_FakeNode] = []
        offset = 0
        for raw_line in data.splitlines(keepends=True):
            stripped = raw_line.strip()
            if stripped:
                leading = len(raw_line) - len(raw_line.lstrip(b" \t"))
                content_end = offset + len(raw_line.rstrip(b"\r\n"))
                ntype = "comment" if stripped.startswith(b"//") else "statement"
                children.append(_FakeNode(ntype, offset + leading, content_end))
            offset += len(raw_line)

        root = _FakeNode("program", 0, len(data), children=children, named_children=children)
        return _FakeTree(root)


def test_tree_sitter_shrink_strips_comments_and_minimizes_statements() -> None:
    source = (
        "// header comment\n"
        "local a = 1\n"
        "local b = 2\n"
        "local boom = nil\n"
        "local c = 3\n"
        "print(boom.x)\n"
    )
    parser = _FakeLineLangParser()

    def test(candidate: str) -> Outcome:
        return Outcome.FAIL if ("local boom = nil" in candidate and "print(boom.x)" in candidate) else Outcome.PASS

    minimized = tree_sitter_shrink(source, "luau", test, parser=parser)

    assert "// header comment" not in minimized
    assert minimized == "local boom = nil\nprint(boom.x)\n"


def test_tree_sitter_shrink_raises_on_initial_syntax_error() -> None:
    parser = _FakeLineLangParser(reject_token=b"BROKEN_SYNTAX")
    with pytest.raises(ValueError, match="syntax errors"):
        tree_sitter_shrink("BROKEN_SYNTAX\n", "luau", lambda _: Outcome.FAIL, parser=parser)


def test_tree_sitter_shrink_raises_when_initial_source_does_not_fail() -> None:
    parser = _FakeLineLangParser()
    with pytest.raises(ValueError, match="Outcome.FAIL"):
        tree_sitter_shrink("local a = 1\n", "luau", lambda _: Outcome.PASS, parser=parser)


def test_runner_falls_back_gracefully_when_grammar_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import bug_bonsai.algorithms.tree_sitter_ast as ts_mod

    def _fail_loader(language: str) -> None:
        raise ValueError(f"Grammar unavailable for {language}")

    monkeypatch.setattr(ts_mod, "_load_parser", _fail_loader)

    luau_file = tmp_path / "sample.luau"
    luau_file.write_text("local a = 1\nlocal BAD = 2\nlocal c = 3\n", encoding="utf-8")
    cmd = subprocess.list2cmdline(
        [
            sys.executable,
            "-c",
            "import sys; d = sys.stdin.read(); sys.stderr.write('BoomError\\n') if 'BAD' in d else None; sys.exit(1 if 'BAD' in d else 0)",
        ]
    )

    result, payload = shrink_file(luau_file, cmd)

    assert result is not None
    assert payload["strategy"] == "probdd"
    assert payload["mode"] == "lines"
    assert "fallback_reason" in payload["metadata"]
    assert payload["minimized_input"].strip() == "local BAD = 2"


def test_explicit_probdd_or_ddmin_defaults_mode_to_lines(tmp_path: Path) -> None:
    from bug_bonsai.runner import _resolve_strategy

    assert _resolve_strategy(tmp_path / "script.luau", "probdd", "auto") == ("probdd", "lines")
    assert _resolve_strategy(tmp_path / "script.js", "ddmin", "auto") == ("ddmin", "lines")
    assert _resolve_strategy(tmp_path / "script.js", "probdd", "chars") == ("probdd", "chars")
    assert _resolve_strategy(tmp_path / "script.luau", "auto", "auto") == ("tree_sitter", "luau")


def test_sql_container_hints_match_expected_nodes() -> None:
    from bug_bonsai.algorithms.tree_sitter_ast import _is_container_node

    child_a = _FakeNode("term", 0, 5)
    child_b = _FakeNode("term", 6, 12)
    sel = _FakeNode("select_expression", 0, 12, named_children=[child_a, child_b])
    frm = _FakeNode("from", 0, 12, named_children=[child_a, child_b])
    stmt = _FakeNode("statement", 0, 12, named_children=[child_a, child_b])

    assert _is_container_node(sel, "sql") is True
    assert _is_container_node(frm, "sql") is True
    assert _is_container_node(stmt, "sql") is True
    assert _is_container_node(stmt, "javascript") is False
