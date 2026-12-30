"""DOM/HTML Hierarchical Delta Debugging (HDD) with hoisting and W_ProbDD."""

from __future__ import annotations

import html
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

from bug_bonsai.algorithms.probdd import probdd
from bug_bonsai.models import Outcome, ShrinkResult
from bug_bonsai.oracle import MaxRunsExceeded
from bug_bonsai.token_stats import compute_stats

VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)

RAW_TEXT_TAGS = frozenset({"script", "style", "pre", "textarea"})


@dataclass
class _Element:
    tag: str
    attrs: list[tuple[str, str | None]] = field(default_factory=list)
    children: list[_Node] = field(default_factory=list)
    self_closing: bool = False


@dataclass
class _Text:
    text: str


@dataclass
class _Comment:
    text: str


@dataclass
class _Doctype:
    decl: str


_Node = _Element | _Text | _Comment | _Doctype


def _format_attrs(attrs: list[tuple[str, str | None]]) -> str:
    parts: list[str] = []
    for name, value in attrs:
        if value is None:
            parts.append(name)
        else:
            escaped = html.escape(value, quote=True)
            parts.append(f'{name}="{escaped}"')
    return (" " + " ".join(parts)) if parts else ""


def _serialize_node(node: _Node) -> str:
    if isinstance(node, _Doctype):
        return f"<!{node.decl}>"
    if isinstance(node, _Comment):
        return f"<!--{node.text}-->"
    if isinstance(node, _Text):
        return node.text
    # _Element
    attr_str = _format_attrs(node.attrs)
    if node.self_closing or node.tag in VOID_TAGS:
        suffix = " /" if node.self_closing else ""
        return f"<{node.tag}{attr_str}{suffix}>"
    if not node.children:
        return f"<{node.tag}{attr_str}></{node.tag}>"
    if node.tag in RAW_TEXT_TAGS or (
        node.tag != "html" and len(node.children) == 1 and isinstance(node.children[0], _Text)
    ):
        inner = "".join(_serialize_node(child) for child in node.children)
        return f"<{node.tag}{attr_str}>{inner}</{node.tag}>"
    inner_lines = [_serialize_node(child) for child in node.children]
    return "\n".join([f"<{node.tag}{attr_str}>", *inner_lines, f"</{node.tag}>"])


def _serialize_doc(nodes: list[_Node]) -> str:
    return "\n".join(_serialize_node(node) for node in nodes) + ("\n" if nodes else "")


class _DOMBuilder(HTMLParser):
    """Forgiving stdlib HTML parser producing a lightweight node tree."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.root: list[_Node] = []
        self._stack: list[_Element] = []

    def _append(self, node: _Node) -> None:
        if self._stack:
            self._stack[-1].children.append(node)
        else:
            self.root.append(node)

    def _in_raw_text(self) -> bool:
        return any(el.tag in RAW_TEXT_TAGS for el in self._stack)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        el = _Element(tag=tag_l, attrs=list(attrs), self_closing=False)
        self._append(el)
        if tag_l not in VOID_TAGS:
            self._stack.append(el)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        el = _Element(tag=tag.lower(), attrs=list(attrs), self_closing=True)
        self._append(el)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx].tag == tag_l:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if self._in_raw_text():
            self._append(_Text(data))
        elif data.strip():
            self._append(_Text(data.strip()))

    def handle_comment(self, data: str) -> None:
        self._append(_Comment(data))

    def handle_decl(self, decl: str) -> None:
        self._append(_Doctype(decl))

    def handle_entityref(self, name: str) -> None:
        self._append(_Text(f"&{name};"))

    def handle_charref(self, name: str) -> None:
        self._append(_Text(f"&#{name};"))


def _parse_html(source: str) -> list[_Node]:
    builder = _DOMBuilder()
    builder.feed(source)
    builder.close()
    return builder.root


def _shrink_node_list(
    nodes: list[_Node],
    rebuild: Callable[[list[_Node]], list[_Node]],
    test: Callable[[str], Outcome],
    notify: Callable[[str], None],
) -> tuple[list[_Node], bool]:
    """Shrink a list of sibling DOM nodes using W_ProbDD, hoisting, and attribute pruning."""
    if not nodes:
        return nodes, False

    changed = False
    indices = list(range(len(nodes)))
    weights = [float(len(_serialize_node(n))) for n in nodes]

    def _test_kept(kept: list[int]) -> Outcome:
        candidate_doc = rebuild([nodes[i] for i in kept])
        return test(_serialize_doc(candidate_doc))

    def _on_kept_progress(kept: list[int]) -> None:
        notify(_serialize_doc(rebuild([nodes[i] for i in kept])))

    kept_indices = probdd(
        indices,
        _test_kept,
        weights=weights,
        on_progress=_on_kept_progress,
    )
    if len(kept_indices) < len(indices):
        changed = True
    current = [nodes[i] for i in kept_indices]

    # Recurse into children BEFORE hoisting so large wrapper subtrees are pruned
    # via W_ProbDD instead of flattened into huge sibling lists.
    for pos, node in enumerate(current):
        if isinstance(node, _Element) and node.children:
            def _child_rebuild(
                new_children: list[_Node],
                _pos: int = pos,
                _node: _Element = node,
            ) -> list[_Node]:
                updated_node = _Element(
                    tag=_node.tag,
                    attrs=_node.attrs,
                    children=new_children,
                    self_closing=_node.self_closing,
                )
                updated_list = list(current)
                updated_list[_pos] = updated_node
                return rebuild(updated_list)

            new_children, child_changed = _shrink_node_list(
                node.children,
                _child_rebuild,
                test,
                notify,
            )
            if child_changed:
                node.children = new_children
                changed = True

    # Hoist unnecessary wrapper elements (replace <wrapper><child/></wrapper> with <child/>).
    # Never hoist raw-text tags like <script>/<style>, since bare text loses execution semantics.
    pos = 0
    while pos < len(current):
        node = current[pos]
        if isinstance(node, _Element) and node.children and node.tag not in RAW_TEXT_TAGS:
            hoisted = current[:pos] + node.children + current[pos + 1 :]
            candidate_str = _serialize_doc(rebuild(hoisted))
            if test(candidate_str) is Outcome.FAIL:
                current = hoisted
                changed = True
                notify(candidate_str)
                # Re-examine the newly hoisted child at the same index.
                continue
        pos += 1

    # Prune attributes on surviving elements after pruning & hoisting.
    for pos, node in enumerate(current):
        if not isinstance(node, _Element) or not node.attrs:
            continue

        attrs = list(node.attrs)
        attr_indices = list(range(len(attrs)))
        attr_weights = [float(len(_format_attrs([a]))) for a in attrs]

        def _build_attr_doc(kept_a: list[int], _pos: int = pos, _node: _Element = node) -> list[_Node]:
            updated_node = _Element(
                tag=_node.tag,
                attrs=[attrs[i] for i in kept_a],
                children=_node.children,
                self_closing=_node.self_closing,
            )
            updated_list = list(current)
            updated_list[_pos] = updated_node
            return rebuild(updated_list)

        kept_a = probdd(
            attr_indices,
            lambda ka, _b=_build_attr_doc: test(_serialize_doc(_b(ka))),
            weights=attr_weights,
            on_progress=lambda ka, _b=_build_attr_doc: notify(_serialize_doc(_b(ka))),
        )
        if len(kept_a) < len(attr_indices):
            node.attrs = [attrs[i] for i in kept_a]
            changed = True

    return current, changed


def hdd_html(
    source: str,
    test: Callable[[str], Outcome],
    *,
    on_progress: Callable[[str], None] | None = None,
) -> str:
    """Minimize HTML markup using DOM-tree HDD with hoisting and W_ProbDD.

    Raises ``ValueError`` if ``source`` does not initially produce ``Outcome.FAIL``.
    """
    if test(source) is not Outcome.FAIL:
        raise ValueError("Initial HTML input does not reproduce Outcome.FAIL.")

    def _notify(candidate: str) -> None:
        if on_progress is not None:
            on_progress(candidate)

    _notify(source)

    nodes = _parse_html(source)
    if not nodes:
        return source

    normalized = _serialize_doc(nodes)
    if test(normalized) is not Outcome.FAIL:
        # Failure depends on raw formatting that the DOM serializer normalizes away.
        return source

    _notify(normalized)

    while True:
        nodes, changed = _shrink_node_list(nodes, lambda x: x, test, _notify)
        if not changed:
            break

    return _serialize_doc(nodes)


def shrink_html(
    content: str,
    oracle: Any,
    *,
    mode: str = "html",
) -> ShrinkResult:
    """Run DOM-based HDD over HTML using an ``Oracle`` or ``CallableOracle``.

    Gracefully returns the smallest failing candidate seen if ``MaxRunsExceeded``
    is raised mid-run.
    """
    best = content
    stopped_early = False
    stop_reason: str | None = None
    start_time = time.perf_counter()

    def _on_progress(candidate: str) -> None:
        nonlocal best
        if len(candidate) <= len(best):
            best = candidate

    try:
        best = hdd_html(
            content,
            lambda doc: oracle.test(doc),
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
        strategy="hdd_html",
        mode=mode,
        matched_error=matched_error,
        stats=stats,
        stopped_early=stopped_early,
        stop_reason=stop_reason,
    )
