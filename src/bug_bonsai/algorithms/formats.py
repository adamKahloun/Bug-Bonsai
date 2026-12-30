"""Format adapters reusing HDD and W_ProbDD for YAML, TOML, CSV/TSV, and XML/SVG."""

from __future__ import annotations

import copy
import csv
import io
import json
import math
import re
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from typing import Any

from bug_bonsai.algorithms.hdd_json import hdd_json
from bug_bonsai.algorithms.probdd import probdd
from bug_bonsai.models import Outcome, ShrinkResult
from bug_bonsai.oracle import MaxRunsExceeded
from bug_bonsai.token_stats import compute_stats

try:
    import tomllib  # type: ignore[import-not-found]
except ImportError:
    try:
        import tomli as tomllib  # type: ignore[import-not-found, no-redef]
    except ImportError:
        tomllib = None  # type: ignore[assignment]

try:
    import yaml  # type: ignore[import-not-found]
except ImportError:
    yaml = None  # type: ignore[assignment]


def _make_result(
    original: str,
    minimized: str,
    oracle: Any,
    *,
    strategy: str,
    mode: str,
    elapsed: float,
    stopped_early: bool,
    stop_reason: str | None,
) -> ShrinkResult:
    stats = compute_stats(
        original,
        minimized,
        test_runs=getattr(oracle, "test_runs", 0),
        cache_hits=getattr(oracle, "cache_hits", 0),
        unresolved_runs=getattr(oracle, "unresolved_runs", 0),
        elapsed_sec=elapsed,
    )
    matched_error = getattr(oracle, "signature", None) or getattr(oracle, "last_output", "").strip()
    return ShrinkResult(
        original_input=original,
        minimized_input=minimized,
        strategy=strategy,
        mode=mode,
        matched_error=matched_error,
        stats=stats,
        stopped_early=stopped_early,
        stop_reason=stop_reason,
    )


# ---------------------------------------------------------------------------
# YAML (.yaml / .yml)
# ---------------------------------------------------------------------------


def _dump_yaml(data: Any) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def shrink_yaml(
    content: str,
    oracle: Any,
    *,
    mode: str = "yaml",
) -> ShrinkResult:
    """Minimize YAML documents by reusing ``hdd_json`` on the parsed structure."""
    if yaml is None:
        raise ValueError("PyYAML is not installed; cannot use yaml shrinker.")

    try:
        parsed = yaml.safe_load(content)
    except Exception as exc:
        raise ValueError(f"Input is not valid YAML: {exc}") from exc

    best = content
    stopped_early = False
    stop_reason: str | None = None
    start_time = time.perf_counter()

    def _on_progress(candidate: Any) -> None:
        nonlocal best
        serialized = _dump_yaml(candidate)
        if len(serialized) <= len(best):
            best = serialized

    try:
        minimized = hdd_json(
            parsed,
            lambda node: oracle.test(_dump_yaml(node)),
            on_progress=_on_progress,
        )
        best = _dump_yaml(minimized)
    except MaxRunsExceeded as exc:
        stopped_early = True
        stop_reason = str(exc)

    return _make_result(
        content,
        best,
        oracle,
        strategy="hdd_yaml",
        mode=mode,
        elapsed=time.perf_counter() - start_time,
        stopped_early=stopped_early,
        stop_reason=stop_reason,
    )


# ---------------------------------------------------------------------------
# TOML (.toml)
# ---------------------------------------------------------------------------

_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _format_toml_key(key: str) -> str:
    if _BARE_KEY_RE.match(key):
        return key
    return json.dumps(key, ensure_ascii=False)


def _format_toml_value(value: Any) -> str:
    # Check bool before int because bool subclasses int in Python.
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "nan"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        inner = ", ".join(_format_toml_value(item) for item in value)
        return f"[{inner}]"
    if isinstance(value, dict):
        pairs = ", ".join(f"{_format_toml_key(k)} = {_format_toml_value(v)}" for k, v in value.items())
        return "{" + pairs + "}"
    # Dates/times and other TOML-native types stringify cleanly in ISO format.
    return str(value)


def _dump_toml_table(data: dict[str, Any], prefix: list[str] | None = None) -> list[str]:
    lines: list[str] = []
    subtables: list[tuple[str, Any]] = []

    for key, value in data.items():
        if isinstance(value, dict):
            subtables.append((key, value))
        elif isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            subtables.append((key, value))
        else:
            lines.append(f"{_format_toml_key(key)} = {_format_toml_value(value)}")

    for key, value in subtables:
        path = [*(prefix or []), key]
        header = ".".join(_format_toml_key(p) for p in path)
        if isinstance(value, dict):
            if lines:
                lines.append("")
            lines.append(f"[{header}]")
            lines.extend(_dump_toml_table(value, path))
        else:
            for item in value:
                if lines:
                    lines.append("")
                lines.append(f"[[{header}]]")
                lines.extend(_dump_toml_table(item, path))

    return lines


def _dump_toml(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    text = "\n".join(_dump_toml_table(data))
    if text:
        text += "\n"
    if tomllib is not None:
        try:
            tomllib.loads(text)
        except Exception:
            return None
    return text


def shrink_toml(
    content: str,
    oracle: Any,
    *,
    mode: str = "toml",
) -> ShrinkResult:
    """Minimize TOML files by reusing ``hdd_json`` on the parsed table."""
    if tomllib is None:
        raise ValueError("tomllib/tomli is not installed; cannot use toml shrinker.")

    try:
        parsed = tomllib.loads(content)
    except Exception as exc:
        raise ValueError(f"Input is not valid TOML: {exc}") from exc

    best = content
    stopped_early = False
    stop_reason: str | None = None
    start_time = time.perf_counter()

    def _test_node(node: Any) -> Outcome:
        serialized = _dump_toml(node)
        if serialized is None:
            return Outcome.UNRESOLVED
        return oracle.test(serialized)

    def _on_progress(candidate: Any) -> None:
        nonlocal best
        serialized = _dump_toml(candidate)
        if serialized is not None and len(serialized) <= len(best):
            best = serialized

    try:
        minimized = hdd_json(parsed, _test_node, on_progress=_on_progress)
        final = _dump_toml(minimized)
        if final is not None:
            best = final
    except MaxRunsExceeded as exc:
        stopped_early = True
        stop_reason = str(exc)

    return _make_result(
        content,
        best,
        oracle,
        strategy="hdd_toml",
        mode=mode,
        elapsed=time.perf_counter() - start_time,
        stopped_early=stopped_early,
        stop_reason=stop_reason,
    )


# ---------------------------------------------------------------------------
# CSV / TSV (.csv / .tsv)
# ---------------------------------------------------------------------------


def _serialize_csv(rows: list[list[str]], delimiter: str) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter, lineterminator="\n")
    writer.writerows(rows)
    return buf.getvalue()


def shrink_csv_rows(
    rows: list[list[str]],
    test: Callable[[list[list[str]]], Outcome],
    *,
    on_progress: Callable[[list[list[str]]], None] | None = None,
) -> list[list[str]]:
    """Minimize a CSV/TSV table by shrinking data rows, optional header, and columns."""
    current = [list(r) for r in rows]

    if test([list(r) for r in current]) is not Outcome.FAIL:
        raise ValueError("Initial CSV/TSV input does not reproduce Outcome.FAIL.")

    def _notify(table: list[list[str]]) -> None:
        if on_progress is not None:
            on_progress([list(r) for r in table])

    _notify(current)

    if not current:
        return current

    # 1. Shrink data rows first (preserving row 0 so DictReader-based oracles stay valid).
    if len(current) > 1:
        header = current[0]
        data_rows = current[1:]
        row_indices = list(range(len(data_rows)))
        row_weights = [float(sum(len(cell) for cell in r) + len(r)) for r in data_rows]

        kept_rows = probdd(
            row_indices,
            lambda kept: test([header, *(data_rows[i] for i in kept)]),
            weights=row_weights,
            on_progress=lambda kept: _notify([header, *(data_rows[i] for i in kept)]),
        )
        current = [header, *(data_rows[i] for i in kept_rows)]

    # 2. Check if row 0 itself can be removed (handles headerless CSVs).
    if current and test(current[1:]) is Outcome.FAIL:
        current = current[1:]
        _notify(current)

    # 3. Shrink columns independently across all remaining rows.
    max_cols = max((len(r) for r in current), default=0)
    if max_cols > 1:
        col_indices = list(range(max_cols))
        col_weights = [
            float(sum(len(r[c]) for r in current if c < len(r)) + len(current))
            for c in col_indices
        ]

        def _project(kept_cols: list[int]) -> list[list[str]]:
            return [[r[c] for c in kept_cols if c < len(r)] for r in current]

        kept_cols = probdd(
            col_indices,
            lambda kc: test(_project(kc)),
            weights=col_weights,
            on_progress=lambda kc: _notify(_project(kc)),
        )
        current = _project(kept_cols)

    return current


def shrink_csv(
    content: str,
    oracle: Any,
    *,
    mode: str = "csv",
    delimiter: str | None = None,
) -> ShrinkResult:
    """Minimize CSV or TSV content across both rows and columns using ``W_ProbDD``."""
    sep = delimiter if delimiter is not None else ("\t" if mode == "tsv" else ",")
    rows = list(csv.reader(io.StringIO(content), delimiter=sep))

    best = content
    stopped_early = False
    stop_reason: str | None = None
    start_time = time.perf_counter()

    def _on_progress(table: list[list[str]]) -> None:
        nonlocal best
        serialized = _serialize_csv(table, sep)
        if len(serialized) <= len(best):
            best = serialized

    try:
        minimized_rows = shrink_csv_rows(
            rows,
            lambda table: oracle.test(_serialize_csv(table, sep)),
            on_progress=_on_progress,
        )
        best = _serialize_csv(minimized_rows, sep)
    except MaxRunsExceeded as exc:
        stopped_early = True
        stop_reason = str(exc)

    return _make_result(
        content,
        best,
        oracle,
        strategy="hdd_csv",
        mode=mode,
        elapsed=time.perf_counter() - start_time,
        stopped_early=stopped_early,
        stop_reason=stop_reason,
    )


# ---------------------------------------------------------------------------
# XML / SVG (.xml / .svg)
# ---------------------------------------------------------------------------

_DEFAULT_NS_RE = re.compile(r'xmlns="([^"]+)"')


def _serialize_xml(root: ET.Element) -> str:
    return ET.tostring(root, encoding="unicode")


def _shrink_xml_children(
    parent: ET.Element,
    rebuild_parent: Callable[[ET.Element], ET.Element],
    test: Callable[[str], Outcome],
    notify: Callable[[str], None],
) -> bool:
    children = list(parent)
    if not children:
        return False

    changed = False
    indices = list(range(len(children)))
    weights = [float(len(_serialize_xml(c))) for c in children]

    def _build_children(kept: list[int]) -> ET.Element:
        clone = copy.deepcopy(parent)
        for child in list(clone):
            clone.remove(child)
        for idx in kept:
            clone.append(copy.deepcopy(children[idx]))
        return rebuild_parent(clone)

    kept_indices = probdd(
        indices,
        lambda kept: test(_serialize_xml(_build_children(kept))),
        weights=weights,
        on_progress=lambda kept: notify(_serialize_xml(_build_children(kept))),
    )
    if len(kept_indices) < len(indices):
        changed = True
    kept_children = [children[i] for i in kept_indices]

    # Sync parent's children list before recursing into surviving subtrees.
    for c in list(parent):
        parent.remove(c)
    for c in kept_children:
        parent.append(c)

    # Recurse into surviving children BEFORE hoisting so large wrapper subtrees
    # are pruned via W_ProbDD instead of flattened into huge sibling lists.
    for pos, child in enumerate(kept_children):
        if list(child):
            if _shrink_xml_children(
                child,
                lambda updated, _pos=pos: _replace_child_copy(parent, _pos, updated, rebuild_parent),
                test,
                notify,
            ):
                changed = True

    # Hoist unnecessary wrapper elements now that subtrees are already pruned.
    pos = 0
    hoisted_any = False
    while pos < len(kept_children):
        child = kept_children[pos]
        subchildren = list(child)
        if subchildren:
            hoisted = kept_children[:pos] + subchildren + kept_children[pos + 1 :]
            clone = copy.deepcopy(parent)
            for c in list(clone):
                clone.remove(c)
            for c in hoisted:
                clone.append(copy.deepcopy(c))
            candidate = _serialize_xml(rebuild_parent(clone))
            if test(candidate) is Outcome.FAIL:
                kept_children = hoisted
                changed = True
                hoisted_any = True
                notify(candidate)
                continue
        pos += 1

    if hoisted_any:
        for c in list(parent):
            parent.remove(c)
        for c in kept_children:
            parent.append(c)

    # Prune attributes on the surviving children after pruning & hoisting.
    for pos, child in enumerate(kept_children):
        if _shrink_xml_attrs(
            child,
            lambda updated, _pos=pos: _replace_child_copy(parent, _pos, updated, rebuild_parent),
            test,
            notify,
        ):
            changed = True

    return changed


def _replace_child_copy(
    parent: ET.Element,
    pos: int,
    updated_child: ET.Element,
    rebuild_parent: Callable[[ET.Element], ET.Element],
) -> ET.Element:
    clone = copy.deepcopy(parent)
    items = list(clone)
    for c in items:
        clone.remove(c)
    items[pos] = updated_child
    for c in items:
        clone.append(c)
    return rebuild_parent(clone)


def _shrink_xml_attrs(
    element: ET.Element,
    rebuild_element: Callable[[ET.Element], ET.Element],
    test: Callable[[str], Outcome],
    notify: Callable[[str], None],
) -> bool:
    if not element.attrib:
        return False

    keys = list(element.attrib.keys())
    weights = [float(len(k) + len(element.attrib[k]) + 3) for k in keys]

    def _build_elem(kept_keys: list[str]) -> ET.Element:
        clone = copy.deepcopy(element)
        clone.attrib = {k: element.attrib[k] for k in kept_keys}
        return rebuild_element(clone)

    kept_keys = probdd(
        keys,
        lambda kk: test(_serialize_xml(_build_elem(kk))),
        weights=weights,
        on_progress=lambda kk: notify(_serialize_xml(_build_elem(kk))),
    )
    if len(kept_keys) < len(keys):
        element.attrib = {k: element.attrib[k] for k in kept_keys}
        return True
    return False


def hdd_xml(
    source: str,
    test: Callable[[str], Outcome],
    *,
    on_progress: Callable[[str], None] | None = None,
) -> str:
    """Minimize XML/SVG documents via tree HDD with hoisting, attr pruning, and W_ProbDD."""
    default_ns = _DEFAULT_NS_RE.search(source)
    if default_ns:
        ET.register_namespace("", default_ns.group(1))

    try:
        root = ET.fromstring(source)
    except ET.ParseError as exc:
        raise ValueError(f"Input is not valid XML: {exc}") from exc

    if test(source) is not Outcome.FAIL:
        raise ValueError("Initial XML input does not reproduce Outcome.FAIL.")

    def _notify(candidate: str) -> None:
        if on_progress is not None:
            on_progress(candidate)

    _notify(source)

    normalized = _serialize_xml(root)
    if test(normalized) is not Outcome.FAIL:
        return source

    _notify(normalized)

    while True:
        changed = _shrink_xml_attrs(root, lambda x: x, test, _notify)
        if _shrink_xml_children(root, lambda x: x, test, _notify):
            changed = True
        if not changed:
            break

    return _serialize_xml(root)


def shrink_xml(
    content: str,
    oracle: Any,
    *,
    mode: str = "xml",
) -> ShrinkResult:
    """Run XML/SVG HDD over ``content`` using an ``Oracle`` or ``CallableOracle``."""
    best = content
    stopped_early = False
    stop_reason: str | None = None
    start_time = time.perf_counter()

    def _on_progress(candidate: str) -> None:
        nonlocal best
        if len(candidate) <= len(best):
            best = candidate

    try:
        best = hdd_xml(
            content,
            lambda doc: oracle.test(doc),
            on_progress=_on_progress,
        )
    except MaxRunsExceeded as exc:
        stopped_early = True
        stop_reason = str(exc)

    return _make_result(
        content,
        best,
        oracle,
        strategy="hdd_xml",
        mode=mode,
        elapsed=time.perf_counter() - start_time,
        stopped_early=stopped_early,
        stop_reason=stop_reason,
    )
