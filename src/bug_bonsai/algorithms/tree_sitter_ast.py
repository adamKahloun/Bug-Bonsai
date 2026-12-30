"""Generic multi-language AST/CST reducer powered by Tree-sitter + W_ProbDD.

Requires optional dependencies:
    pip install "bug-bonsai[treesitter]"

Supports 15+ languages via ``tree-sitter-language-pack`` (JavaScript, TypeScript,
TSX, Lua, Luau, Go, Rust, C, C++, Java, C#, Ruby, PHP, Bash, SQL, Kotlin, Swift)
and falls back to individual ``tree_sitter_<lang>`` packages when installed.
"""

from __future__ import annotations

import importlib
import re
import time
from collections.abc import Callable
from typing import Any

from bug_bonsai.algorithms.probdd import probdd
from bug_bonsai.models import Outcome, ShrinkResult
from bug_bonsai.oracle import MaxRunsExceeded
from bug_bonsai.token_stats import compute_stats

TS_EXTENSION_LANGUAGES: dict[str, str] = {
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".lua": "lua",
    ".luau": "luau",
    ".go": "go",
    ".rs": "rust",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".hxx": "cpp",
    ".java": "java",
    ".cs": "csharp",
    ".rb": "ruby",
    ".php": "php",
    ".sh": "bash",
    ".bash": "bash",
    ".sql": "sql",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".swift": "swift",
}

_CONTAINER_HINTS: tuple[str, ...] = (
    "program",
    "chunk",
    "block",
    "module",
    "source_file",
    "translation_unit",
    "body",
    "list",
    "statements",
    "items",
    "members",
    "arguments",
    "parameters",
    "table_constructor",
    "object",
    "array",
    "enum",
    "declaration_list",
    "field_declaration_list",
    "switch_body",
    "case_block",
)

_LANG_CONTAINER_TYPES: dict[str, frozenset[str]] = {
    "sql": frozenset({"statement", "select_expression", "from"}),
}

_MAX_CONTAINER_PASSES = 64


def _load_parser(language: str) -> Any:
    """Return a Tree-sitter ``Parser`` for ``language``, or raise ``ValueError``."""
    try:
        import tree_sitter_language_pack as tslp  # type: ignore[import-not-found]
    except ImportError:
        tslp = None

    if tslp is not None:
        try:
            return tslp.get_parser(language)
        except Exception as exc:
            # Keep trying individual wheel packages below before failing.
            tslp_err: Exception | None = exc
    else:
        tslp_err = None

    try:
        from tree_sitter import Language, Parser  # type: ignore[import-not-found]

        mod = importlib.import_module(f"tree_sitter_{language}")
        lang_fn = getattr(mod, "language", None)
        if lang_fn is None:
            raise ValueError(f"Package tree_sitter_{language} does not expose language().")
        return Parser(Language(lang_fn()))
    except ImportError as exc:
        if tslp_err is not None:
            raise ValueError(
                f"Failed to load tree-sitter grammar for '{language}': {tslp_err}"
            ) from tslp_err
        raise ValueError(
            "Tree-sitter support requires optional dependencies. "
            "Install with: pip install 'bug-bonsai[treesitter]'"
        ) from exc
    except Exception as exc:
        raise ValueError(
            f"Failed to initialize tree-sitter parser for '{language}': {exc}"
        ) from exc


def _expand_span_to_line(data: bytes, start: int, end: int) -> tuple[int, int]:
    """Expand ``(start, end)`` to cover its full line when it only has surrounding indent."""
    line_start = data.rfind(b"\n", 0, start)
    line_start = 0 if line_start == -1 else line_start + 1
    before = data[line_start:start]

    line_end = data.find(b"\n", end)
    after_end = len(data) if line_end == -1 else line_end
    after = data[end:after_end].rstrip(b"\r")

    if before.strip(b" \t") == b"" and after.strip(b" \t") == b"":
        new_end = line_end + 1 if line_end != -1 else len(data)
        return line_start, new_end
    return start, end


def _expand_comma_delimiter(data: bytes, start: int, end: int) -> tuple[int, int]:
    """Absorb a single adjacent comma (and spaces) when removing a list/arg item."""
    n = len(data)
    right = end
    while right < n and data[right : right + 1] in (b" ", b"\t", b"\r", b"\n"):
        right += 1
    if right < n and data[right : right + 1] == b",":
        right += 1
        while right < n and data[right : right + 1] in (b" ", b"\t"):
            right += 1
        return start, right

    left = start
    while left > 0 and data[left - 1 : left] in (b" ", b"\t", b"\r", b"\n"):
        left -= 1
    if left > 0 and data[left - 1 : left] == b",":
        left -= 1
        return left, end

    return start, end


def _merge_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not spans:
        return []
    ordered = sorted(spans)
    merged: list[tuple[int, int]] = [ordered[0]]
    for s, e in ordered[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e:
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))
    return merged


def _apply_deletions(data: bytes, spans: list[tuple[int, int]], *, comma_aware: bool = False) -> bytes:
    expanded = [
        _expand_span_to_line(data, *_expand_comma_delimiter(data, s, e))
        if comma_aware
        else _expand_span_to_line(data, s, e)
        for s, e in spans
    ]
    merged = _merge_spans(expanded)
    parts: list[bytes] = []
    cursor = 0
    for s, e in merged:
        if s > cursor:
            parts.append(data[cursor:s])
        cursor = max(cursor, e)
    parts.append(data[cursor:])
    result = b"".join(parts)
    # Collapse runs of 3+ blank/whitespace-only lines created by multi-span deletions.
    return re.sub(rb"(?:[ \t]*\r?\n){3,}", b"\n\n", result)


def _is_valid_syntax(parser: Any, data: bytes) -> bool:
    if not data:
        return True
    try:
        tree = parser.parse(data)
        return not bool(tree.root_node.has_error)
    except Exception:
        return False


def _collect_comments(node: Any) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    stack = [node]
    while stack:
        cur = stack.pop()
        if "comment" in str(cur.type).lower():
            spans.append((int(cur.start_byte), int(cur.end_byte)))
            continue
        children = getattr(cur, "children", None) or []
        for child in reversed(children):
            stack.append(child)
    return spans


def _is_container_node(node: Any, language: str = "") -> bool:
    named = getattr(node, "named_children", None) or []
    if len(named) < 2:
        return False
    ntype = str(node.type).lower()
    if ntype in _LANG_CONTAINER_TYPES.get(language, ()):
        return True
    return any(hint in ntype for hint in _CONTAINER_HINTS)


def _find_next_container(
    root: Any,
    data: bytes,
    visited: set[tuple[str, bytes]],
    language: str = "",
) -> Any | None:
    stack = [root]
    while stack:
        cur = stack.pop()
        if _is_container_node(cur, language):
            sig = (str(cur.type), data[int(cur.start_byte) : int(cur.end_byte)])
            if sig not in visited:
                return cur
        named = getattr(cur, "named_children", None) or []
        for child in reversed(named):
            stack.append(child)
    return None


def _shrink_with_spans(
    current: bytes,
    spans: list[tuple[int, int]],
    parser: Any,
    test: Callable[[str], Outcome],
    notify: Callable[[str], None],
    *,
    comma_aware: bool,
) -> tuple[bytes, bool]:
    indices = list(range(len(spans)))
    weights = [float(max(1, e - s)) for s, e in spans]
    best_local = current

    def _build(kept: list[int]) -> bytes:
        kept_set = set(kept)
        dropped = [spans[i] for i in indices if i not in kept_set]
        if not dropped:
            return current
        return _apply_deletions(current, dropped, comma_aware=comma_aware)

    def _test_kept(kept: list[int]) -> Outcome:
        nonlocal best_local
        candidate = _build(kept)
        if candidate == current:
            return Outcome.FAIL
        if not _is_valid_syntax(parser, candidate):
            return Outcome.UNRESOLVED
        text = candidate.decode("utf-8", errors="replace")
        outcome = test(text)
        if outcome is Outcome.FAIL and len(candidate) <= len(best_local):
            best_local = candidate
            notify(text)
        return outcome

    # Use probdd without re-running initial oracle check inside each nested call.
    probdd(indices, _test_kept, weights=weights)
    return best_local, len(best_local) < len(current)


def tree_sitter_shrink(
    source: str,
    language: str,
    test: Callable[[str], Outcome],
    *,
    on_progress: Callable[[str], None] | None = None,
    parser: Any | None = None,
) -> str:
    """Minimize ``source`` for ``language`` via syntax-checked Tree-sitter HDD + W_ProbDD.

    Raises ``ValueError`` if the grammar cannot be loaded, the initial source has
    syntax errors, or the initial source does not reproduce ``Outcome.FAIL``.
    """
    ts_parser = parser if parser is not None else _load_parser(language)
    current = source.encode("utf-8")

    root = ts_parser.parse(current).root_node
    if root.has_error:
        raise ValueError(f"Input has {language} syntax errors; cannot run tree_sitter reducer.")

    if test(source) is not Outcome.FAIL:
        raise ValueError(f"Initial {language} source does not reproduce Outcome.FAIL.")

    def _notify(text: str) -> None:
        if on_progress is not None:
            on_progress(text)

    _notify(source)

    # Fast path: try stripping all comments in a single oracle call.
    comment_spans = _collect_comments(root)
    if comment_spans:
        no_comments = _apply_deletions(current, comment_spans, comma_aware=False)
        if no_comments != current and _is_valid_syntax(ts_parser, no_comments):
            no_comments_text = no_comments.decode("utf-8", errors="replace")
            if test(no_comments_text) is Outcome.FAIL:
                current = no_comments
                _notify(no_comments_text)

    # Top-down hierarchical container reduction using W_ProbDD over byte spans.
    visited: set[tuple[str, bytes]] = set()
    passes = 0
    while passes < _MAX_CONTAINER_PASSES:
        root = ts_parser.parse(current).root_node
        container = _find_next_container(root, current, visited, language)
        if container is None:
            break

        sig = (str(container.type), current[int(container.start_byte) : int(container.end_byte)])
        visited.add(sig)
        passes += 1

        named = container.named_children
        spans = [(int(c.start_byte), int(c.end_byte)) for c in named if int(c.end_byte) > int(c.start_byte)]
        if len(spans) < 2:
            continue

        ntype = str(container.type).lower()
        comma_aware = any(
            tok in ntype
            for tok in ("argument", "parameter", "list", "array", "object", "table_constructor", "select_expression")
        ) or (language == "sql" and ntype == "statement")

        reduced, changed = _shrink_with_spans(
            current,
            spans,
            ts_parser,
            test,
            _notify,
            comma_aware=comma_aware,
        )
        if changed:
            current = reduced

    # Clean up any leftover leading/excessive blank lines if syntax stays valid.
    cleaned = re.sub(rb"(?:[ \t]*\r?\n){3,}", b"\n\n", current).lstrip(b"\r\n")
    if cleaned != current and _is_valid_syntax(ts_parser, cleaned):
        cleaned_text = cleaned.decode("utf-8", errors="replace")
        if test(cleaned_text) is Outcome.FAIL:
            current = cleaned

    return current.decode("utf-8", errors="replace")


def shrink_tree_sitter(
    content: str,
    oracle: Any,
    *,
    mode: str = "javascript",
) -> ShrinkResult:
    """Run Tree-sitter shrinking over ``content`` using an ``Oracle`` or ``CallableOracle``."""
    best = content
    stopped_early = False
    stop_reason: str | None = None
    start_time = time.perf_counter()

    def _on_progress(candidate: str) -> None:
        nonlocal best
        if len(candidate) <= len(best):
            best = candidate

    try:
        best = tree_sitter_shrink(
            content,
            mode,
            lambda text: oracle.test(text),
            on_progress=_on_progress,
        )
    except MaxRunsExceeded as exc:
        stopped_early = True
        stop_reason = str(exc)

    elapsed = time.perf_counter() - start_time
    stats = compute_stats(
        content,
        best,
        test_runs=getattr(oracle, "test_runs", 0),
        cache_hits=getattr(oracle, "cache_hits", 0),
        unresolved_runs=getattr(oracle, "unresolved_runs", 0),
        elapsed_sec=elapsed,
    )
    matched_error = getattr(oracle, "signature", None) or getattr(oracle, "last_output", "").strip()

    return ShrinkResult(
        original_input=content,
        minimized_input=best,
        strategy="tree_sitter",
        mode=mode,
        matched_error=matched_error,
        stats=stats,
        stopped_early=stopped_early,
        stop_reason=stop_reason,
    )
