"""Privacy-safe local ledger for tracking estimated tokens saved across runs.

Only compact aggregate metadata is written (timestamp, strategy, extension,
source, byte/line/token counts, runs, elapsed time). File contents, file paths,
commands, and error outputs are never persisted.
"""

from __future__ import annotations

import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from bug_bonsai.models import ShrinkResult

ENV_STATS_PATH = "BUG_BONSAI_STATS_PATH"
ENV_DISABLE_STATS = "BUG_BONSAI_NO_STATS"
CHARS_PER_TOKEN = 4
ESTIMATE_BASIS = "4 chars/token (ceil(len / 4))"

_TRUTHY = frozenset({"1", "true", "yes", "on"})


def get_history_path() -> Path:
    """Return the path to the local JSONL token-savings ledger."""
    override = os.environ.get(ENV_STATS_PATH, "").strip()
    if override:
        return Path(override)

    if os.name == "nt":
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        return base / "bug-bonsai" / "history.jsonl"

    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "bug-bonsai" / "history.jsonl"

    xdg_state = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg_state) if xdg_state else Path.home() / ".local" / "state"
    return base / "bug-bonsai" / "history.jsonl"


def is_tracking_enabled() -> bool:
    """Return ``False`` when token-savings tracking is opted out via env var."""
    return os.environ.get(ENV_DISABLE_STATS, "").strip().lower() not in _TRUTHY


def estimate_tokens(text: str) -> int:
    """Estimate token count using ``ceil(len(text) / 4)`` (4 chars/token)."""
    if not text:
        return 0
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def record_run(
    result: ShrinkResult,
    *,
    input_path: Path,
    source: str = "cli",
    path: Path | None = None,
) -> bool:
    """Append a single privacy-safe run entry to the ledger.

    Best-effort: returns ``False`` without raising if tracking is disabled or
    the ledger cannot be written.
    """
    if not is_tracking_enabled():
        return False

    target = path if path is not None else get_history_path()
    original_tokens = estimate_tokens(result.original_input)
    minimized_tokens = estimate_tokens(result.minimized_input)
    stats = result.stats

    entry: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": source,
        "extension": input_path.suffix.lower(),
        "strategy": result.strategy,
        "mode": result.mode,
        "stopped_early": bool(result.stopped_early),
        "original_bytes": stats.original_bytes,
        "minimized_bytes": stats.minimized_bytes,
        "bytes_saved": max(0, stats.original_bytes - stats.minimized_bytes),
        "original_lines": stats.original_lines,
        "minimized_lines": stats.minimized_lines,
        "lines_saved": max(0, stats.original_lines - stats.minimized_lines),
        "original_tokens": original_tokens,
        "minimized_tokens": minimized_tokens,
        "tokens_saved": max(0, original_tokens - minimized_tokens),
        "test_runs": stats.test_runs,
        "elapsed_sec": round(stats.elapsed_sec, 4),
    }

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        return False

    return True


def _parse_timestamp(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _as_non_negative_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return max(0, int(value))
    return 0


def summarize_history(
    *,
    since_days: int | None = None,
    path: Path | None = None,
) -> dict[str, Any]:
    """Aggregate cumulative estimated token, byte, and line savings."""
    if since_days is not None and since_days < 0:
        raise ValueError("since_days must be >= 0.")

    target = path if path is not None else get_history_path()
    cutoff = (
        datetime.now(timezone.utc) - timedelta(days=since_days)
        if since_days is not None
        else None
    )

    total_runs = 0
    total_orig_bytes = 0
    total_min_bytes = 0
    total_saved_bytes = 0
    total_orig_lines = 0
    total_min_lines = 0
    total_saved_lines = 0
    total_orig_tokens = 0
    total_min_tokens = 0
    total_saved_tokens = 0
    by_strategy: dict[str, dict[str, int]] = {}
    by_source: dict[str, dict[str, int]] = {}

    if target.exists():
        try:
            raw_lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            raw_lines = []

        for line in raw_lines:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(record, dict):
                continue

            if cutoff is not None:
                ts = _parse_timestamp(record.get("timestamp"))
                if ts is None or ts < cutoff:
                    continue

            total_runs += 1
            orig_bytes = _as_non_negative_int(record.get("original_bytes"))
            min_bytes = _as_non_negative_int(record.get("minimized_bytes"))
            saved_bytes = _as_non_negative_int(record.get("bytes_saved"))
            orig_lines = _as_non_negative_int(record.get("original_lines"))
            min_lines = _as_non_negative_int(record.get("minimized_lines"))
            saved_lines = _as_non_negative_int(record.get("lines_saved"))
            orig_tokens = _as_non_negative_int(record.get("original_tokens"))
            min_tokens = _as_non_negative_int(record.get("minimized_tokens"))
            saved_tokens = _as_non_negative_int(record.get("tokens_saved"))

            total_orig_bytes += orig_bytes
            total_min_bytes += min_bytes
            total_saved_bytes += saved_bytes
            total_orig_lines += orig_lines
            total_min_lines += min_lines
            total_saved_lines += saved_lines
            total_orig_tokens += orig_tokens
            total_min_tokens += min_tokens
            total_saved_tokens += saved_tokens

            strategy = str(record.get("strategy") or "unknown")
            strat_bucket = by_strategy.setdefault(
                strategy, {"runs": 0, "tokens_saved": 0, "bytes_saved": 0}
            )
            strat_bucket["runs"] += 1
            strat_bucket["tokens_saved"] += saved_tokens
            strat_bucket["bytes_saved"] += saved_bytes

            source = str(record.get("source") or "unknown")
            src_bucket = by_source.setdefault(source, {"runs": 0, "tokens_saved": 0})
            src_bucket["runs"] += 1
            src_bucket["tokens_saved"] += saved_tokens

    avg_token_reduction_pct = (
        round((total_saved_tokens / total_orig_tokens) * 100.0, 2)
        if total_orig_tokens > 0
        else 0.0
    )

    return {
        "total_runs": total_runs,
        "total_original_tokens": total_orig_tokens,
        "total_minimized_tokens": total_min_tokens,
        "total_tokens_saved": total_saved_tokens,
        "total_original_bytes": total_orig_bytes,
        "total_minimized_bytes": total_min_bytes,
        "total_bytes_saved": total_saved_bytes,
        "total_original_lines": total_orig_lines,
        "total_minimized_lines": total_min_lines,
        "total_lines_saved": total_saved_lines,
        "avg_token_reduction_pct": avg_token_reduction_pct,
        "token_estimate_basis": ESTIMATE_BASIS,
        "by_strategy": dict(sorted(by_strategy.items())),
        "by_source": dict(sorted(by_source.items())),
        "since_days": since_days,
        "history_path": str(target),
        "tracking_enabled": is_tracking_enabled(),
    }


def reset_history(*, path: Path | None = None) -> bool:
    """Delete the token-savings ledger if it exists. Returns ``True`` if removed."""
    target = path if path is not None else get_history_path()
    try:
        if target.exists():
            target.unlink()
            return True
        return False
    except OSError:
        return False
