"""Unit tests for hierarchical JSON delta debugging (HDD)."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from bug_bonsai.algorithms.hdd_json import hdd_json, shrink_json
from bug_bonsai.models import Outcome
from bug_bonsai.oracle import CallableOracle


def test_hdd_json_minimizes_webhook_negative_tax_rate() -> None:
    payload: dict[str, Any] = {
        "event": "order.created",
        "meta": {"request_id": "req_123", "retries": 3, "tags": ["prod", "eu"]},
        "orders": [
            {"id": 1, "item": "widget", "qty": 2, "tax": 0.08},
            {"id": 2, "item": "gadget", "qty": 1, "tax": -0.02, "notes": "promo"},
            {"id": 3, "item": "cable", "qty": 5, "tax": 0.05},
        ],
    }

    def test(candidate: Any) -> Outcome:
        if not isinstance(candidate, dict):
            return Outcome.PASS
        for order in candidate.get("orders", []):
            if isinstance(order, dict) and isinstance(order.get("tax"), (int, float)):
                if order["tax"] < 0:
                    return Outcome.FAIL
        return Outcome.PASS

    result = hdd_json(payload, test)

    assert result == {"orders": [{"tax": -0.02}]}


def test_hdd_json_removes_irrelevant_sibling_keys_and_items() -> None:
    payload = {
        "a": [1, 2, 3, 4],
        "b": {"x": "ignore", "y": "target"},
        "c": True,
    }

    def test(candidate: Any) -> Outcome:
        if isinstance(candidate, dict) and isinstance(candidate.get("b"), dict):
            if candidate["b"].get("y") == "target":
                return Outcome.FAIL
        return Outcome.PASS

    result = hdd_json(payload, test)

    assert result == {"b": {"y": "target"}}


def test_hdd_json_preserves_interacting_keys() -> None:
    payload = {
        "currency": "USD",
        "amount": -10,
        "customer": "acme",
        "description": "refund",
    }

    def test(candidate: Any) -> Outcome:
        if (
            isinstance(candidate, dict)
            and candidate.get("currency") == "USD"
            and isinstance(candidate.get("amount"), (int, float))
            and candidate["amount"] < 0
        ):
            return Outcome.FAIL
        return Outcome.PASS

    result = hdd_json(payload, test)

    assert result == {"currency": "USD", "amount": -10}


def test_hdd_json_deeply_nested_structure() -> None:
    payload = {
        "level1": [
            {"noop": 1},
            {
                "level2": {
                    "extra": [0, 1, 2],
                    "level3": [{"ok": True}, {"boom": True, "pad": "xyz"}],
                }
            },
        ],
        "top_noise": "abc",
    }

    def test(candidate: Any) -> Outcome:
        def has_boom(node: Any) -> bool:
            if isinstance(node, dict):
                if node.get("boom") is True:
                    return True
                return any(has_boom(v) for v in node.values())
            if isinstance(node, list):
                return any(has_boom(item) for item in node)
            return False

        return Outcome.FAIL if has_boom(candidate) else Outcome.PASS

    result = hdd_json(payload, test)

    assert result == {"level1": [{"level2": {"level3": [{"boom": True}]}}]}


def test_hdd_json_does_not_mutate_original_input() -> None:
    payload = {"keep": 1, "drop": [1, 2, 3]}
    snapshot = copy.deepcopy(payload)

    result = hdd_json(
        payload,
        lambda c: Outcome.FAIL if isinstance(c, dict) and c.get("keep") == 1 else Outcome.PASS,
    )

    assert result == {"keep": 1}
    assert payload == snapshot


@pytest.mark.parametrize("outcome", [Outcome.PASS, Outcome.UNRESOLVED])
def test_hdd_json_raises_when_initial_input_does_not_fail(outcome: Outcome) -> None:
    with pytest.raises(ValueError):
        hdd_json({"a": 1}, lambda _: outcome)


def test_hdd_json_handles_unresolved_candidates() -> None:
    payload = {"schema_version": 2, "noise": "ignore", "value": -1}

    def test(candidate: Any) -> Outcome:
        if not isinstance(candidate, dict) or candidate.get("schema_version") != 2:
            return Outcome.UNRESOLVED
        if isinstance(candidate.get("value"), (int, float)) and candidate["value"] < 0:
            return Outcome.FAIL
        return Outcome.PASS

    result = hdd_json(payload, test)

    assert result == {"schema_version": 2, "value": -1}


def test_shrink_json_handles_leading_preamble_notice() -> None:
    content = (
        "Note: Output limited to 200 nodes (results truncated)\n\n"
        '[{"name": "Ok1", "className": "Part"}, '
        '{"name": "BrokenPortal", "className": "Part", "extra": "drop"}, '
        '{"name": "Ok2", "className": "Part"}]'
    )
    oracle = CallableOracle(lambda text: Outcome.FAIL if "BrokenPortal" in text else Outcome.PASS)

    res = shrink_json(content, oracle)

    assert res.strategy == "hdd_json"
    assert res.minimized_input == '[{"name": "BrokenPortal"}]'
    assert res.original_input == content


def test_shrink_json_preamble_raises_when_oracle_needs_preamble() -> None:
    content = "Note: REQUIRED_HEADER\n\n" + '[{"name": "BrokenPortal"}]'
    oracle = CallableOracle(
        lambda text: Outcome.FAIL if ("REQUIRED_HEADER" in text and "BrokenPortal" in text) else Outcome.PASS
    )

    with pytest.raises(ValueError, match="preamble"):
        shrink_json(content, oracle)
