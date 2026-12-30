"""Shared pytest fixtures."""

from __future__ import annotations

import pytest

from bug_bonsai.history import ENV_STATS_PATH


@pytest.fixture(autouse=True)
def _isolate_history_ledger(
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep tests isolated from both the real ledger and each test's own tmp_path."""
    ledger_dir = tmp_path_factory.mktemp("bug_bonsai_history")
    monkeypatch.setenv(ENV_STATS_PATH, str(ledger_dir / "test_history.jsonl"))
