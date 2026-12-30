"""Unit tests for probabilistic delta debugging (ProbDD)."""

from __future__ import annotations

import pytest

from bug_bonsai.algorithms.probdd import probdd
from bug_bonsai.models import Outcome


def test_probdd_single_failing_element() -> None:
    items = [f"noise-{i}" for i in range(50)]
    items[31] = "boom"

    result = probdd(items, lambda c: Outcome.FAIL if "boom" in c else Outcome.PASS)

    assert result == ["boom"]


def test_probdd_interacting_pair() -> None:
    items = list(range(16))

    def test(candidate: list[int]) -> Outcome:
        return Outcome.FAIL if 3 in candidate and 11 in candidate else Outcome.PASS

    result = probdd(items, test)

    assert result == [3, 11]


def test_probdd_classic_zeller_triple() -> None:
    items = [1, 2, 3, 4, 5, 6, 7, 8]

    def test(candidate: list[int]) -> Outcome:
        return Outcome.FAIL if {1, 7, 8}.issubset(candidate) else Outcome.PASS

    result = probdd(items, test)

    assert result == [1, 7, 8]


def test_probdd_preserves_relative_order() -> None:
    items = ["a", "x", "b", "y", "c", "z"]

    def test(candidate: list[str]) -> Outcome:
        return Outcome.FAIL if "c" in candidate and "a" in candidate else Outcome.PASS

    result = probdd(items, test)

    assert result == ["a", "c"]


def test_probdd_already_minimal_single_item() -> None:
    result = probdd(["only"], lambda c: Outcome.FAIL if c == ["only"] else Outcome.PASS)

    assert result == ["only"]


def test_probdd_empty_input_failing() -> None:
    result = probdd([], lambda _: Outcome.FAIL)

    assert result == []


def test_probdd_handles_unresolved_candidates() -> None:
    items = ["<", "noise-1", "noise-2", "BUG", "noise-3", ">"]

    def test(candidate: list[str]) -> Outcome:
        if not candidate or candidate[0] != "<" or candidate[-1] != ">":
            return Outcome.UNRESOLVED
        return Outcome.FAIL if "BUG" in candidate else Outcome.PASS

    result = probdd(items, test)

    assert result == ["<", "BUG", ">"]


@pytest.mark.parametrize("outcome", [Outcome.PASS, Outcome.UNRESOLVED])
def test_probdd_raises_when_initial_input_does_not_fail(outcome: Outcome) -> None:
    with pytest.raises(ValueError):
        probdd(["a", "b"], lambda _: outcome)


@pytest.mark.parametrize("bad_prob", [0.0, -0.1, 1.0, 1.5])
def test_probdd_rejects_invalid_initial_prob(bad_prob: float) -> None:
    with pytest.raises(ValueError):
        probdd(["a"], lambda _: Outcome.FAIL, initial_prob=bad_prob)


def test_probdd_does_not_mutate_original_input() -> None:
    items = ["keep", "drop-1", "drop-2", "drop-3"]
    snapshot = list(items)

    result = probdd(items, lambda c: Outcome.FAIL if "keep" in c else Outcome.PASS)

    assert result == ["keep"]
    assert items == snapshot


def test_probdd_weighted_mode_minimizes_correctly() -> None:
    items = ["x" * 100, "small", "BUG", "y" * 200, "tiny"]
    weights = [float(len(item)) for item in items]

    result = probdd(
        items,
        lambda c: Outcome.FAIL if "BUG" in c else Outcome.PASS,
        weights=weights,
    )

    assert result == ["BUG"]


def test_probdd_rejects_mismatched_weights_length() -> None:
    with pytest.raises(ValueError, match="weights length"):
        probdd(["a", "b"], lambda _: Outcome.FAIL, weights=[1.0])
