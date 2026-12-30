"""Core data models for delta-debugging outcomes, stats, and shrink results."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Outcome(str, Enum):
    """Three-state verdict returned by the failure oracle for a candidate input."""

    FAIL = "FAIL"             # Reproduced the exact target error signature
    PASS = "PASS"             # Exited cleanly (bug disappeared)
    UNRESOLVED = "UNRESOLVED" # Wrong error, syntax error, timeout, or invalid state


@dataclass(slots=True)
class ShrinkStats:
    """Size and execution metrics captured during a minimization run."""

    original_bytes: int
    minimized_bytes: int
    original_lines: int
    minimized_lines: int
    original_tokens: int
    minimized_tokens: int
    test_runs: int = 0
    cache_hits: int = 0
    unresolved_runs: int = 0
    elapsed_sec: float = 0.0

    @property
    def byte_reduction_pct(self) -> float:
        if self.original_bytes == 0:
            return 0.0
        return round((1.0 - self.minimized_bytes / self.original_bytes) * 100.0, 2)

    @property
    def line_reduction_pct(self) -> float:
        if self.original_lines == 0:
            return 0.0
        return round((1.0 - self.minimized_lines / self.original_lines) * 100.0, 2)

    @property
    def token_reduction_pct(self) -> float:
        if self.original_tokens == 0:
            return 0.0
        return round((1.0 - self.minimized_tokens / self.original_tokens) * 100.0, 2)

    def to_dict(self) -> dict[str, Any]:
        return {
            "original_bytes": self.original_bytes,
            "minimized_bytes": self.minimized_bytes,
            "byte_reduction_pct": self.byte_reduction_pct,
            "original_lines": self.original_lines,
            "minimized_lines": self.minimized_lines,
            "line_reduction_pct": self.line_reduction_pct,
            "original_tokens": self.original_tokens,
            "minimized_tokens": self.minimized_tokens,
            "token_reduction_pct": self.token_reduction_pct,
            "test_runs": self.test_runs,
            "cache_hits": self.cache_hits,
            "unresolved_runs": self.unresolved_runs,
            "elapsed_sec": round(self.elapsed_sec, 4),
        }


@dataclass(slots=True)
class ShrinkResult:
    """Final payload returned by all minimizers (consumed by cli.py and server.py)."""

    original_input: str
    minimized_input: str
    strategy: str
    mode: str
    matched_error: str
    stats: ShrinkStats
    stopped_early: bool = False
    stop_reason: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "mode": self.mode,
            "matched_error": self.matched_error,
            "minimized_input": self.minimized_input,
            "stats": self.stats.to_dict(),
            "stopped_early": self.stopped_early,
            "stop_reason": self.stop_reason,
            "metadata": self.metadata,
        }
