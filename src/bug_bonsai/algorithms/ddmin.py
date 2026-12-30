"""Classic flat ddmin algorithm over a sequence of chunks."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Any, TypeVar

from bug_bonsai.models import Outcome, ShrinkResult
from bug_bonsai.oracle import MaxRunsExceeded
from bug_bonsai.token_stats import compute_stats

T = TypeVar("T")


def _partition(length: int, n: int) -> list[tuple[int, int]]:
    """Split ``range(length)`` into ``n`` balanced contiguous ``(start, end)`` slices."""
    base, extra = divmod(length, n)
    ranges: list[tuple[int, int]] = []
    start = 0
    for i in range(n):
        end = start + base + (1 if i < extra else 0)
        if end > start:
            ranges.append((start, end))
        start = end
    return ranges


def ddmin(
    items: Sequence[T],
    test: Callable[[list[T]], Outcome],
    *,
    on_progress: Callable[[list[T]], None] | None = None,
) -> list[T]:
    """Minimize ``items`` using classic delta debugging (ddmin).

    Raises ``ValueError`` if the initial sequence does not produce ``Outcome.FAIL``.
    Does not mutate ``items``.
    """
    current = list(items)

    if test(list(current)) is not Outcome.FAIL:
        raise ValueError("Initial input does not reproduce Outcome.FAIL.")

    if on_progress is not None:
        on_progress(list(current))

    if not current:
        return []

    if len(current) == 1:
        if test([]) is Outcome.FAIL:
            if on_progress is not None:
                on_progress([])
            return []
        return current

    n = 2
    while len(current) >= 2:
        ranges = _partition(len(current), n)
        reduced = False

        # 1. Try reducing to a single subset chunk.
        for start, end in ranges:
            subset = current[start:end]
            if test(subset) is Outcome.FAIL:
                current = subset
                n = 2
                reduced = True
                if on_progress is not None:
                    on_progress(list(current))
                break

        if reduced:
            if len(current) == 1 and test([]) is Outcome.FAIL:
                if on_progress is not None:
                    on_progress([])
                return []
            continue

        # 2. Try removing one chunk (complement).
        # When n == 2, each complement equals the other subset we already tested.
        if n > 2:
            for start, end in ranges:
                complement = current[:start] + current[end:]
                if test(complement) is Outcome.FAIL:
                    current = complement
                    n = max(n - 1, 2)
                    reduced = True
                    if on_progress is not None:
                        on_progress(list(current))
                    break

        if reduced:
            if len(current) == 1 and test([]) is Outcome.FAIL:
                if on_progress is not None:
                    on_progress([])
                return []
            continue

        # 3. Increase granularity until 1-minimal.
        if n < len(current):
            n = min(n * 2, len(current))
        else:
            break

    return current


def shrink_text(
    content: str,
    oracle: Any,
    *,
    mode: str = "lines",
) -> ShrinkResult:
    """Run ddmin over ``content`` using an ``Oracle`` or ``CallableOracle``.

    ``mode`` controls chunking: ``"lines"`` (default) or ``"chars"``.
    Gracefully returns the smallest failing candidate seen if ``MaxRunsExceeded``
    is raised mid-run.
    """
    if mode == "lines":
        chunks = content.splitlines(keepends=True)
    elif mode == "chars":
        chunks = list(content)
    else:
        raise ValueError(f"Unsupported ddmin mode: {mode!r} (expected 'lines' or 'chars').")

    best = content
    stopped_early = False
    stop_reason: str | None = None
    start_time = time.perf_counter()

    def _on_progress(candidate_chunks: list[str]) -> None:
        nonlocal best
        best = "".join(candidate_chunks)

    try:
        minimized_chunks = ddmin(
            chunks,
            lambda c: oracle.test("".join(c)),
            on_progress=_on_progress,
        )
        best = "".join(minimized_chunks)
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
        strategy="ddmin",
        mode=mode,
        matched_error=matched_error,
        stats=stats,
        stopped_early=stopped_early,
        stop_reason=stop_reason,
    )
