"""Phase 4: Probabilistic Delta Debugging (ProbDD) speedup."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Any, TypeVar

from bug_bonsai.models import Outcome, ShrinkResult
from bug_bonsai.oracle import MaxRunsExceeded
from bug_bonsai.token_stats import compute_stats

T = TypeVar("T")

DEFAULT_INITIAL_PROB = 0.1


def _select_deletion_batch(
    sorted_indices: list[int],
    probs: dict[int, float],
    weights: dict[int, float] | None = None,
) -> list[int]:
    """Select the prefix maximizing expected removed weight ``sum(w_i) * prod(1 - p_i)``.

    When ``weights`` is ``None``, every element has unit weight (classic ProbDD).
    """
    best_k = 0
    best_gain = -1.0
    survival = 1.0
    removed_weight = 0.0

    for k, idx in enumerate(sorted_indices, start=1):
        survival *= 1.0 - probs[idx]
        removed_weight += weights[idx] if weights is not None else 1.0
        gain = removed_weight * survival
        if gain > best_gain:
            best_gain = gain
            best_k = k
        if survival == 0.0:
            break

    return sorted_indices[:best_k]


def probdd(
    items: Sequence[T],
    test: Callable[[list[T]], Outcome],
    *,
    initial_prob: float = DEFAULT_INITIAL_PROB,
    weights: Sequence[float] | None = None,
    on_progress: Callable[[list[T]], None] | None = None,
) -> list[T]:
    """Minimize ``items`` using probabilistic delta debugging (ProbDD / W_ProbDD).

    Maintains a per-element necessity probability ``p[i]`` and deletes the
    subset maximizing expected reduction ``sum(w[i]) * prod(1 - p[i])``.
    When ``weights`` is provided (W_ProbDD, ICSE 2025), larger elements are
    prioritized for greater byte/token reduction per oracle call.

    When a deletion fails to reproduce ``Outcome.FAIL``, probabilities of elements
    in that batch are updated via Bayes' rule until every surviving element
    has probability ``1.0`` (1-minimal).

    Raises ``ValueError`` if the initial sequence does not produce ``Outcome.FAIL``,
    if ``initial_prob`` is not in ``(0, 1)``, or if ``weights`` length mismatches ``items``.
    Does not mutate ``items``.
    """
    if not (0.0 < initial_prob < 1.0):
        raise ValueError(f"initial_prob must be in (0, 1), got {initial_prob!r}.")

    original = list(items)
    if weights is not None and len(weights) != len(original):
        raise ValueError(
            f"weights length ({len(weights)}) must match items length ({len(original)})."
        )

    if test(list(original)) is not Outcome.FAIL:
        raise ValueError("Initial input does not reproduce Outcome.FAIL.")

    if on_progress is not None:
        on_progress(list(original))

    if not original:
        return []

    if len(original) == 1:
        if test([]) is Outcome.FAIL:
            if on_progress is not None:
                on_progress([])
            return []
        return original

    active: list[int] = list(range(len(original)))
    probs: dict[int, float] = {i: initial_prob for i in active}
    weight_map: dict[int, float] | None = (
        {i: max(float(weights[i]), 0.0) for i in active} if weights is not None else None
    )

    while True:
        uncertain = [i for i in active if probs[i] < 1.0]
        if not uncertain:
            break

        # Try removing elements least likely to be needed first;
        # break ties by larger weight when weights are supplied.
        if weight_map is not None:
            uncertain.sort(key=lambda i: (probs[i], -weight_map[i], i))
        else:
            uncertain.sort(key=lambda i: (probs[i], i))

        batch = _select_deletion_batch(uncertain, probs, weight_map)
        batch_set = set(batch)

        remaining_indices = [i for i in active if i not in batch_set]
        candidate = [original[i] for i in remaining_indices]

        if test(candidate) is Outcome.FAIL:
            active = remaining_indices
            if on_progress is not None:
                on_progress(list(candidate))
            if not active:
                break
            continue

        # Bayes update: at least one element in ``batch`` is required.
        prob_none_needed = 1.0
        for idx in batch:
            prob_none_needed *= 1.0 - probs[idx]
        denom = 1.0 - prob_none_needed

        if denom <= 0.0 or len(batch) == 1:
            for idx in batch:
                probs[idx] = 1.0
        else:
            for idx in batch:
                updated = probs[idx] / denom
                probs[idx] = 1.0 if updated >= 1.0 - 1e-12 else updated

    return [original[i] for i in active]


def shrink_text_probdd(
    content: str,
    oracle: Any,
    *,
    mode: str = "lines",
    initial_prob: float = DEFAULT_INITIAL_PROB,
) -> ShrinkResult:
    """Run ProbDD over ``content`` using an ``Oracle`` or ``CallableOracle``.

    ``mode`` controls chunking: ``"lines"`` (default) or ``"chars"``.
    Gracefully returns the smallest failing candidate seen if ``MaxRunsExceeded``
    is raised mid-run.
    """
    if mode == "lines":
        chunks = content.splitlines(keepends=True)
    elif mode == "chars":
        chunks = list(content)
    else:
        raise ValueError(f"Unsupported probdd mode: {mode!r} (expected 'lines' or 'chars').")

    best = content
    stopped_early = False
    stop_reason: str | None = None
    start_time = time.perf_counter()

    def _on_progress(candidate_chunks: list[str]) -> None:
        nonlocal best
        best = "".join(candidate_chunks)

    try:
        chunk_weights = [float(len(c)) for c in chunks]
        minimized_chunks = probdd(
            chunks,
            lambda c: oracle.test("".join(c)),
            initial_prob=initial_prob,
            weights=chunk_weights,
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
        strategy="probdd",
        mode=mode,
        matched_error=matched_error,
        stats=stats,
        stopped_early=stopped_early,
        stop_reason=stop_reason,
    )
