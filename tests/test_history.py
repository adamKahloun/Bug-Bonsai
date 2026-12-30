"""Tests for local token-savings history ledger, CLI --stats, and MCP token_savings."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from typer.testing import CliRunner

from bug_bonsai.cli import app
from bug_bonsai.history import (
    ENV_DISABLE_STATS,
    ESTIMATE_BASIS,
    estimate_tokens,
    record_run,
    reset_history,
    summarize_history,
)
from bug_bonsai.models import ShrinkResult, ShrinkStats
from bug_bonsai.server import prune_repro, token_savings


def _py_cmd(code: str) -> str:
    return subprocess.list2cmdline([sys.executable, "-c", code])


def _make_result(
    original: str,
    minimized: str,
    *,
    strategy: str = "hdd_json",
    mode: str = "json",
    matched_error: str = "SECRET_ERROR_TEXT",
) -> ShrinkResult:
    stats = ShrinkStats(
        original_bytes=len(original.encode("utf-8")),
        minimized_bytes=len(minimized.encode("utf-8")),
        original_lines=len(original.splitlines()),
        minimized_lines=len(minimized.splitlines()),
        original_tokens=estimate_tokens(original),
        minimized_tokens=estimate_tokens(minimized),
        test_runs=5,
        cache_hits=1,
        unresolved_runs=0,
        elapsed_sec=0.42,
    )
    return ShrinkResult(
        original_input=original,
        minimized_input=minimized,
        strategy=strategy,
        mode=mode,
        matched_error=matched_error,
        stats=stats,
    )


def test_estimate_tokens_uses_four_chars_per_token() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("a") == 1
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcde") == 2
    assert estimate_tokens("x" * 100) == 25


def test_record_run_is_privacy_safe_and_clamps_savings(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    secret_path = tmp_path / "super_secret_customer_dump.json"

    res_good = _make_result("A" * 400, "B" * 40)
    res_larger = _make_result("A" * 20, "B" * 60, strategy="probdd", mode="lines")

    assert record_run(res_good, input_path=secret_path, source="cli", path=ledger) is True
    assert record_run(res_larger, input_path=secret_path, source="mcp", path=ledger) is True

    raw = ledger.read_text(encoding="utf-8")
    assert "super_secret_customer_dump" not in raw
    assert "AAAA" not in raw
    assert "BBBB" not in raw
    assert "SECRET_ERROR_TEXT" not in raw

    summary = summarize_history(path=ledger)
    assert summary["total_runs"] == 2
    assert summary["total_original_tokens"] == 105
    assert summary["total_minimized_tokens"] == 25
    assert summary["total_tokens_saved"] == 90  # 90 + max(0, -10)
    assert summary["token_estimate_basis"] == ESTIMATE_BASIS
    assert summary["by_strategy"]["hdd_json"]["tokens_saved"] == 90
    assert summary["by_strategy"]["probdd"]["tokens_saved"] == 0
    assert summary["by_source"]["cli"]["runs"] == 1
    assert summary["by_source"]["mcp"]["runs"] == 1
    assert not any("dollar" in k.lower() or "cost" in k.lower() or "usd" in k.lower() for k in summary)


def test_record_run_respects_opt_out_env_var(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ledger = tmp_path / "ledger.jsonl"
    monkeypatch.setenv(ENV_DISABLE_STATS, "1")

    res = _make_result("A" * 100, "B" * 10)
    assert record_run(res, input_path=tmp_path / "sample.log", source="cli", path=ledger) is False
    assert not ledger.exists()

    summary = summarize_history(path=ledger)
    assert summary["total_runs"] == 0
    assert summary["tracking_enabled"] is False


def test_summarize_history_skips_malformed_lines_and_filters_since_days(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger.jsonl"
    now = datetime.now(timezone.utc)
    old_entry = {
        "timestamp": (now - timedelta(days=30)).isoformat(),
        "source": "cli",
        "strategy": "ddmin",
        "original_tokens": 200,
        "minimized_tokens": 20,
        "tokens_saved": 180,
        "original_bytes": 800,
        "minimized_bytes": 80,
        "bytes_saved": 720,
        "original_lines": 20,
        "minimized_lines": 2,
        "lines_saved": 18,
    }
    recent_entry = {
        "timestamp": (now - timedelta(days=1)).isoformat(),
        "source": "mcp",
        "strategy": "hdd_json",
        "original_tokens": 100,
        "minimized_tokens": 10,
        "tokens_saved": 90,
        "original_bytes": 400,
        "minimized_bytes": 40,
        "bytes_saved": 360,
        "original_lines": 10,
        "minimized_lines": 1,
        "lines_saved": 9,
    }
    ledger.write_text(
        "\n".join(["{not json", "", json.dumps(old_entry), json.dumps(recent_entry)]) + "\n",
        encoding="utf-8",
    )

    all_time = summarize_history(path=ledger)
    assert all_time["total_runs"] == 2
    assert all_time["total_tokens_saved"] == 270

    last_week = summarize_history(since_days=7, path=ledger)
    assert last_week["total_runs"] == 1
    assert last_week["total_tokens_saved"] == 90
    assert last_week["by_source"] == {"mcp": {"runs": 1, "tokens_saved": 90}}

    assert reset_history(path=ledger) is True
    assert reset_history(path=ledger) is False


def test_cli_stats_and_reset_and_missing_args(tmp_path: Path) -> None:
    runner = CliRunner()

    # Empty state
    empty = runner.invoke(app, ["--stats", "--json"])
    assert empty.exit_code == 0
    assert json.loads(empty.output)["total_runs"] == 0

    # Missing required argument without --stats
    missing = runner.invoke(app, [str(tmp_path / "only_input.txt")])
    assert missing.exit_code == 2

    # Record via a real CLI shrink run
    log_file = tmp_path / "server.log"
    lines = [f"INFO line {i} ok" for i in range(20)]
    lines[12] = "ERROR: BOOM_CRASH"
    log_file.write_text("\n".join(lines), encoding="utf-8")

    cmd = _py_cmd(
        "import sys; d = sys.stdin.read(); "
        "sys.stderr.write('BOOM_CRASH\\n') if 'BOOM_CRASH' in d else None; "
        "sys.exit(1 if 'BOOM_CRASH' in d else 0)"
    )
    run_res = runner.invoke(app, [str(log_file), cmd, "--signature", "BOOM_CRASH", "--json"])
    assert run_res.exit_code == 0

    stats_json = runner.invoke(app, ["--stats", "--json"])
    assert stats_json.exit_code == 0
    parsed = json.loads(stats_json.output)
    assert parsed["total_runs"] == 1
    assert parsed["total_tokens_saved"] > 0
    assert parsed["by_source"]["cli"]["runs"] == 1

    stats_rich = runner.invoke(app, ["--stats"])
    assert stats_rich.exit_code == 0
    assert "Est. Tokens" in stats_rich.output
    assert "4 chars/token" in stats_rich.output

    reset_res = runner.invoke(app, ["--reset-stats", "--json"])
    assert reset_res.exit_code == 0
    assert json.loads(reset_res.output) == {"reset": True, "removed": True}


def test_mcp_token_savings_tool_tracks_prune_repro(tmp_path: Path) -> None:
    payload = {
        "meta": {"request_id": "req_123", "region": "us-east-1"},
        "orders": [{"id": 1, "tax": 0.08}, {"id": 2, "tax": -0.02, "notes": "promo"}],
    }
    input_file = tmp_path / "webhook.json"
    input_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    cmd = _py_cmd(
        "import json, sys; p = json.load(sys.stdin); "
        "bad = any(o.get('tax', 0) < 0 for o in p.get('orders', [])); "
        "sys.stderr.write('ValueError: negative tax rate\\n') if bad else None; "
        "sys.exit(1 if bad else 0)"
    )

    result = prune_repro(str(input_file), cmd)
    assert result["status"] == "ok"

    savings = token_savings()
    assert savings["total_runs"] == 1
    assert savings["total_tokens_saved"] > 0
    assert savings["by_source"]["mcp"]["runs"] == 1
    assert savings["by_strategy"]["hdd_json"]["runs"] == 1
    assert savings["token_estimate_basis"] == ESTIMATE_BASIS
