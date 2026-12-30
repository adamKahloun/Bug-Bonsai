"""Phase 4: AST/block-level shrinking for Python source files."""

from __future__ import annotations

import ast
import copy
import time
from collections.abc import Callable
from typing import Any

from bug_bonsai.algorithms.probdd import probdd
from bug_bonsai.models import Outcome, ShrinkResult
from bug_bonsai.oracle import MaxRunsExceeded
from bug_bonsai.token_stats import compute_stats

RebuildModuleFn = Callable[[ast.Module], ast.Module]

# Block attributes that hold lists of AST statements.
_BLOCK_ATTRS: tuple[str, ...] = ("body", "orelse", "finalbody")

# Statement node types whose ``body`` must stay non-empty in valid Python.
_NON_EMPTY_BODY_TYPES = (
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.If,
    ast.With,
    ast.AsyncWith,
    ast.Try,
    ast.ExceptHandler,
)


def _requires_non_empty(parent: ast.AST, attr: str) -> bool:
    return attr == "body" and isinstance(parent, _NON_EMPTY_BODY_TYPES)


def _is_pass_only(stmts: list[ast.stmt]) -> bool:
    return len(stmts) == 1 and isinstance(stmts[0], ast.Pass)


def _safe_unparse(tree: ast.Module) -> str | None:
    """Unparse ``tree`` and verify it parses back into valid Python syntax."""
    try:
        code = ast.unparse(tree)
        ast.parse(code)
        return code
    except (SyntaxError, ValueError):
        return None


def _node_weight(node: ast.AST) -> float:
    try:
        return float(len(ast.unparse(node)))
    except Exception:
        return 1.0


def _shrink_block(
    parent: ast.AST,
    attr: str,
    rebuild_parent: Callable[[ast.AST], ast.Module],
    test: Callable[[str], Outcome],
    notify: Callable[[str], None],
) -> bool:
    """Shrink the statement list ``getattr(parent, attr)`` in-place. Returns True if reduced."""
    stmts: list[ast.stmt] = getattr(parent, attr)
    if not stmts:
        return False

    non_empty_required = _requires_non_empty(parent, attr)
    if non_empty_required and _is_pass_only(stmts):
        return False

    changed = False
    indices = list(range(len(stmts)))

    def _build_candidate_stmts(kept: list[int]) -> list[ast.stmt]:
        selected = [stmts[i] for i in kept]
        if not selected and non_empty_required:
            return [ast.Pass()]
        return selected

    def _build_tree(kept: list[int]) -> str | None:
        cloned = copy.deepcopy(parent)
        setattr(cloned, attr, _build_candidate_stmts(kept))
        return _safe_unparse(rebuild_parent(cloned))

    def _test_kept(kept: list[int]) -> Outcome:
        code = _build_tree(kept)
        if code is None:
            return Outcome.UNRESOLVED
        return test(code)

    def _on_kept_progress(kept: list[int]) -> None:
        code = _build_tree(kept)
        if code is not None:
            notify(code)

    kept_indices = probdd(
        indices,
        _test_kept,
        weights=[_node_weight(s) for s in stmts],
        on_progress=_on_kept_progress,
    )
    new_stmts = _build_candidate_stmts(kept_indices)
    if len(kept_indices) < len(indices):
        changed = True
    setattr(parent, attr, new_stmts)

    # Recurse into nested statement blocks of each surviving statement.
    for pos, stmt in enumerate(new_stmts):
        def _rebuild_stmt(
            updated_stmt: ast.AST,
            _pos: int = pos,
            _stmts: list[ast.stmt] = new_stmts,
            _parent: ast.AST = parent,
            _attr: str = attr,
        ) -> ast.Module:
            parent_copy = copy.deepcopy(_parent)
            stmt_list = list(_stmts)
            stmt_list[_pos] = updated_stmt  # type: ignore[assignment]
            setattr(parent_copy, _attr, stmt_list)
            return rebuild_parent(parent_copy)

        if _shrink_nested(stmt, _rebuild_stmt, test, notify):
            changed = True

    return changed


def _shrink_nested(
    node: ast.AST,
    rebuild_node: Callable[[ast.AST], ast.Module],
    test: Callable[[str], Outcome],
    notify: Callable[[str], None],
) -> bool:
    """Recursively shrink nested statement blocks and except handlers inside ``node``."""
    changed = False

    for attr in _BLOCK_ATTRS:
        if hasattr(node, attr) and isinstance(getattr(node, attr), list):
            if _shrink_block(node, attr, rebuild_node, test, notify):
                changed = True

    if isinstance(node, ast.Try) and node.handlers:
        handlers = list(node.handlers)
        indices = list(range(len(handlers)))

        def _build_handlers_tree(kept: list[int]) -> str | None:
            cloned = copy.deepcopy(node)
            cloned.handlers = [handlers[i] for i in kept]
            return _safe_unparse(rebuild_node(cloned))

        def _test_handlers(kept: list[int]) -> Outcome:
            if not kept and not node.finalbody:
                return Outcome.UNRESOLVED
            code = _build_handlers_tree(kept)
            if code is None:
                return Outcome.UNRESOLVED
            return test(code)

        def _on_handler_progress(kept: list[int]) -> None:
            code = _build_handlers_tree(kept)
            if code is not None:
                notify(code)

        kept_h = probdd(
            indices,
            _test_handlers,
            weights=[_node_weight(h) for h in handlers],
            on_progress=_on_handler_progress,
        )
        if len(kept_h) < len(indices):
            changed = True
        node.handlers = [handlers[i] for i in kept_h]

        for pos, handler in enumerate(node.handlers):
            def _rebuild_handler(
                updated_handler: ast.AST,
                _pos: int = pos,
                _node: ast.Try = node,
            ) -> ast.Module:
                node_copy = copy.deepcopy(_node)
                handler_list = list(_node.handlers)
                handler_list[_pos] = updated_handler  # type: ignore[assignment]
                node_copy.handlers = handler_list
                return rebuild_node(node_copy)

            if _shrink_block(handler, "body", _rebuild_handler, test, notify):
                changed = True

    return changed


def shrink_python_ast(
    source: str,
    test: Callable[[str], Outcome],
    *,
    on_progress: Callable[[str], None] | None = None,
) -> str:
    """Minimize Python ``source`` at the AST/block level.

    Every candidate tested is unparsed and validated with ``ast.parse``.
    Raises ``ValueError`` if ``source`` is not valid Python or does not
    initially produce ``Outcome.FAIL``.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise ValueError(f"Input is not valid Python: {exc}") from exc

    if test(source) is not Outcome.FAIL:
        raise ValueError("Initial Python source does not reproduce Outcome.FAIL.")

    def _notify(code: str) -> None:
        if on_progress is not None:
            on_progress(code)

    _notify(source)

    unparsed = _safe_unparse(tree)
    if unparsed is None or test(unparsed) is not Outcome.FAIL:
        # Failure depends on formatting/comments/line numbers that ast.unparse alters.
        return source

    _notify(unparsed)

    while True:
        changed = _shrink_block(
            tree,
            "body",
            lambda updated: updated,  # type: ignore[arg-type, return-value]
            test,
            _notify,
        )
        if not changed:
            break

    return _safe_unparse(tree) or source


def shrink_python(
    content: str,
    oracle: Any,
    *,
    mode: str = "ast",
) -> ShrinkResult:
    """Run AST-level shrinking over Python source using an ``Oracle`` or ``CallableOracle``.

    Gracefully returns the smallest failing candidate seen if ``MaxRunsExceeded``
    is raised mid-run.
    """
    best = content
    stopped_early = False
    stop_reason: str | None = None
    start_time = time.perf_counter()

    def _on_progress(code: str) -> None:
        nonlocal best
        if len(code) <= len(best):
            best = code

    try:
        best = shrink_python_ast(
            content,
            lambda code: oracle.test(code),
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
        strategy="python_ast",
        mode=mode,
        matched_error=matched_error,
        stats=stats,
        stopped_early=stopped_early,
        stop_reason=stop_reason,
    )
