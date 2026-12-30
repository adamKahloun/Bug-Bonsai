"""Hierarchical Delta Debugging (HDD) for nested JSON trees."""

from __future__ import annotations

import copy
import json
import time
from collections.abc import Callable
from typing import Any

from bug_bonsai.algorithms.probdd import probdd
from bug_bonsai.models import Outcome, ShrinkResult
from bug_bonsai.oracle import MaxRunsExceeded
from bug_bonsai.token_stats import compute_stats

RebuildFn = Callable[[Any], Any]


def _shrink_node(
    node: Any,
    rebuild: RebuildFn,
    test: Callable[[Any], Outcome],
    notify: Callable[[Any], None],
) -> tuple[Any, bool]:
    """Recursively shrink a JSON container node in-place along fresh copies."""
    changed = False

    if isinstance(node, dict):
        if not node:
            return node, False

        keys = list(node.keys())
        key_weights = [float(len(_dump_json({k: node[k]}))) for k in keys]

        def _test_keys(kept_keys: list[str]) -> Outcome:
            candidate_node = {k: node[k] for k in kept_keys}
            return test(rebuild(candidate_node))

        def _on_key_progress(kept_keys: list[str]) -> None:
            notify(rebuild({k: node[k] for k in kept_keys}))

        kept_keys = probdd(keys, _test_keys, weights=key_weights, on_progress=_on_key_progress)
        if len(kept_keys) < len(keys):
            changed = True
        current: dict[str, Any] = {k: node[k] for k in kept_keys}

        # Recurse into each surviving value while rebuilding around the latest state.
        for key in list(current.keys()):
            value = current[key]
            if isinstance(value, (dict, list)) and value:
                def _child_rebuild(subvalue: Any, _k: str = key, _base: dict[str, Any] = current) -> Any:
                    return rebuild({**_base, _k: subvalue})

                new_value, child_changed = _shrink_node(value, _child_rebuild, test, notify)
                if child_changed:
                    current[key] = new_value
                    changed = True
        return current, changed

    if isinstance(node, list):
        if not node:
            return node, False

        indices = list(range(len(node)))
        item_weights = [float(len(_dump_json(item))) for item in node]

        def _test_indices(kept_indices: list[int]) -> Outcome:
            candidate_node = [node[i] for i in kept_indices]
            return test(rebuild(candidate_node))

        def _on_index_progress(kept_indices: list[int]) -> None:
            notify(rebuild([node[i] for i in kept_indices]))

        kept_indices = probdd(
            indices,
            _test_indices,
            weights=item_weights,
            on_progress=_on_index_progress,
        )
        if len(kept_indices) < len(indices):
            changed = True
        current_list: list[Any] = [node[i] for i in kept_indices]

        # Recurse into each surviving element while rebuilding around the latest list.
        for pos, item in enumerate(current_list):
            if isinstance(item, (dict, list)) and item:
                def _item_rebuild(subitem: Any, _pos: int = pos, _base: list[Any] = current_list) -> Any:
                    updated = list(_base)
                    updated[_pos] = subitem
                    return rebuild(updated)

                new_item, child_changed = _shrink_node(item, _item_rebuild, test, notify)
                if child_changed:
                    current_list[pos] = new_item
                    changed = True
        return current_list, changed

    return node, False


def hdd_json(
    data: Any,
    test: Callable[[Any], Outcome],
    *,
    on_progress: Callable[[Any], None] | None = None,
) -> Any:
    """Minimize a parsed JSON structure while preserving ``Outcome.FAIL``.

    Raises ``ValueError`` if the initial structure does not produce ``Outcome.FAIL``.
    Does not mutate ``data``.
    """
    current = copy.deepcopy(data)

    if test(copy.deepcopy(current)) is not Outcome.FAIL:
        raise ValueError("Initial JSON input does not reproduce Outcome.FAIL.")

    def _notify(candidate: Any) -> None:
        if on_progress is not None:
            on_progress(copy.deepcopy(candidate))

    _notify(current)

    if not isinstance(current, (dict, list)):
        return current

    while True:
        current, changed = _shrink_node(current, lambda x: x, test, _notify)
        if not changed:
            break

    return current


def _dump_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)


def _parse_json_with_preamble(content: str) -> tuple[Any, bool]:
    """Parse JSON directly, or after a leading non-JSON preamble (e.g. MCP tool notes).

    Returns ``(parsed_value, had_preamble)``. Only accepts embedded JSON objects
    or arrays on a line boundary so plain-text logs with stray brackets still
    fall back cleanly.
    """
    try:
        return json.loads(content), False
    except json.JSONDecodeError as orig_exc:
        offset = 0
        lines = content.splitlines(keepends=True)
        for line in lines:
            stripped = line.lstrip()
            if stripped.startswith(("{", "[")):
                candidate = content[offset + (len(line) - len(stripped)):]
                try:
                    parsed = json.loads(candidate)
                except json.JSONDecodeError:
                    pass
                else:
                    if isinstance(parsed, (dict, list)):
                        return parsed, True
            offset += len(line)
        raise ValueError(f"Input is not valid JSON: {orig_exc}") from orig_exc


def shrink_json(
    content: str,
    oracle: Any,
    *,
    mode: str = "json",
) -> ShrinkResult:
    """Run HDD over a JSON string using an ``Oracle`` or ``CallableOracle``.

    If ``content`` starts with a non-JSON preamble (such as a tool truncation
    notice) followed by a JSON object/array, HDD is used when the stripped JSON
    alone still reproduces ``Outcome.FAIL``.

    Gracefully returns the smallest failing candidate seen if ``MaxRunsExceeded``
    is raised mid-run.
    """
    parsed, had_preamble = _parse_json_with_preamble(content)

    start_time = time.perf_counter()
    if had_preamble:
        stripped_text = _dump_json(parsed)
        try:
            if oracle.test(stripped_text) is not Outcome.FAIL:
                raise ValueError("Input has a non-JSON preamble required to reproduce the failure.")
        except MaxRunsExceeded as exc:
            elapsed = time.perf_counter() - start_time
            stats = compute_stats(
                content,
                content,
                test_runs=getattr(oracle, "test_runs", 0),
                cache_hits=getattr(oracle, "cache_hits", 0),
                unresolved_runs=getattr(oracle, "unresolved_runs", 0),
                elapsed_sec=elapsed,
            )
            matched_error = getattr(oracle, "signature", None) or getattr(oracle, "last_output", "").strip()
            return ShrinkResult(
                original_input=content,
                minimized_input=content,
                strategy="hdd_json",
                mode=mode,
                matched_error=matched_error,
                stats=stats,
                stopped_early=True,
                stop_reason=str(exc),
            )
        best = stripped_text
    else:
        best = content

    stopped_early = False
    stop_reason: str | None = None

    def _on_progress(candidate: Any) -> None:
        nonlocal best
        serialized = _dump_json(candidate)
        if len(serialized) <= len(best):
            best = serialized

    try:
        minimized = hdd_json(
            parsed,
            lambda node: oracle.test(_dump_json(node)),
            on_progress=_on_progress,
        )
        best = _dump_json(minimized)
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
        strategy="hdd_json",
        mode=mode,
        matched_error=matched_error,
        stats=stats,
        stopped_early=stopped_early,
        stop_reason=stop_reason,
    )
