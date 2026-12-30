"""Unit tests for classic flat ddmin shrinking."""

from __future__ import annotations

import pytest

from bug_bonsai.algorithms.ddmin import ddmin
from bug_bonsai.models import Outcome


def test_ddmin_single_failing_element() -> None:
    items = [f"noise-{i}" for i in range(50)]
    items[31] = "boom"

    result = ddmin(items, lambda c: Outcome.FAIL if "boom" in c else Outcome.PASS)

    assert result == ["boom"]


def test_ddmin_interacting_pair() -> None:
    items = list(range(16))

    def test(candidate: list[int]) -> Outcome:
        return Outcome.FAIL if 3 in candidate and 11 in candidate else Outcome.PASS

    result = ddmin(items, test)

    assert result == [3, 11]


def test_ddmin_classic_zeller_triple() -> None:
    items = [1, 2, 3, 4, 5, 6, 7, 8]

    def test(candidate: list[int]) -> Outcome:
        return Outcome.FAIL if {1, 7, 8}.issubset(candidate) else Outcome.PASS

    result = ddmin(items, test)

    assert result == [1, 7, 8]


def test_ddmin_preserves_relative_order() -> None:
    items = ["a", "x", "b", "y", "c", "z"]

    def test(candidate: list[str]) -> Outcome:
        return Outcome.FAIL if "c" in candidate and "a" in candidate else Outcome.PASS

    result = ddmin(items, test)

    assert result == ["a", "c"]


def test_ddmin_already_minimal_single_item() -> None:
    result = ddmin(["only"], lambda c: Outcome.FAIL if c == ["only"] else Outcome.PASS)

    assert result == ["only"]


def test_ddmin_empty_input_failing() -> None:
    result = ddmin([], lambda _: Outcome.FAIL)

    assert result == []


def test_ddmin_handles_unresolved_candidates() -> None:
    # Candidate must start with "<" and end with ">" to be syntactically valid;
    # otherwise the oracle returns UNRESOLVED.
    items = ["<", "noise-1", "noise-2", "BUG", "noise-3", ">"]

    def test(candidate: list[str]) -> Outcome:
        if not candidate or candidate[0] != "<" or candidate[-1] != ">":
            return Outcome.UNRESOLVED
        return Outcome.FAIL if "BUG" in candidate else Outcome.PASS

    result = ddmin(items, test)

    assert result == ["<", "BUG", ">"]


@pytest.mark.parametrize("outcome", [Outcome.PASS, Outcome.UNRESOLVED])
def test_ddmin_raises_when_initial_input_does_not_fail(outcome: Outcome) -> None:
    with pytest.raises(ValueError):
        ddmin(["a", "b"], lambda _: outcome)


def test_ddmin_does_not_mutate_original_input() -> None:
    items = ["keep", "drop-1", "drop-2", "drop-3"]
    snapshot = list(items)

    result = ddmin(items, lambda c: Outcome.FAIL if "keep" in c else Outcome.PASS)

    assert result == ["keep"]
    assert items == snapshot


def test_ddmin_single_trigger_scales_logarithmically() -> None:
    items = list(range(100))
    calls = 0

    def test(candidate: list[int]) -> Outcome:
        nonlocal calls
        calls += 1
        return Outcome.FAIL if 73 in candidate else Outcome.PASS

    result = ddmin(items, test)

    assert result == [73]
    # Classic ddmin finds a single trigger in 100 items in well under 30 calls.
    assert calls <= 30
