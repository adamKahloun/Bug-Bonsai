"""Before/after byte, line, and token counting utilities."""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

from bug_bonsai.models import ShrinkStats

DEFAULT_ENCODING = "cl100k_base"


@lru_cache(maxsize=4)
def _load_tiktoken_encoding(encoding: str) -> Any | None:
    """Return a cached tiktoken encoding, or ``None`` if unavailable."""
    try:
        import tiktoken  # type: ignore[import-not-found]

        return tiktoken.get_encoding(encoding)
    except Exception:
        return None


def count_bytes(text: str) -> int:
    """Return the UTF-8 byte length of ``text``."""
    return len(text.encode("utf-8"))


def count_lines(text: str) -> int:
    """Return the number of lines in ``text`` (0 for an empty string)."""
    if not text:
        return 0
    return len(text.splitlines())


def count_tokens(text: str, *, encoding: str = DEFAULT_ENCODING) -> int:
    """Count tokens in ``text`` using ``tiktoken`` when available, else a heuristic."""
    if not text:
        return 0

    enc = _load_tiktoken_encoding(encoding)
    if enc is not None:
        return len(enc.encode(text))

    # Lightweight ~4 chars/token fallback when tiktoken is not installed or offline.
    return math.ceil(len(text) / 4)


def compute_stats(
    original: str,
    minimized: str,
    *,
    test_runs: int = 0,
    cache_hits: int = 0,
    unresolved_runs: int = 0,
    elapsed_sec: float = 0.0,
    encoding: str = DEFAULT_ENCODING,
) -> ShrinkStats:
    """Build a ``ShrinkStats`` summary comparing ``original`` and ``minimized``."""
    return ShrinkStats(
        original_bytes=count_bytes(original),
        minimized_bytes=count_bytes(minimized),
        original_lines=count_lines(original),
        minimized_lines=count_lines(minimized),
        original_tokens=count_tokens(original, encoding=encoding),
        minimized_tokens=count_tokens(minimized, encoding=encoding),
        test_runs=test_runs,
        cache_hits=cache_hits,
        unresolved_runs=unresolved_runs,
        elapsed_sec=elapsed_sec,
    )
