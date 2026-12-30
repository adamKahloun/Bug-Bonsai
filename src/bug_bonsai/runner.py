"""Safe shared orchestration for CLI and MCP shrinking runs.

Safety guarantees:
- Never modifies or deletes ``input_path`` (read-only access only).
- All candidate evaluations run via ``Oracle`` using ``stdin`` or ephemeral temp files.
- Oversized fallback outputs are written only to the OS temp directory (never the user's repo).
- Progressive fallback ensures callers are never blocked when shrinking fails or stops early.
"""

from __future__ import annotations

import re
import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from bug_bonsai.algorithms import detect_strategy
from bug_bonsai.algorithms.ddmin import shrink_text
from bug_bonsai.algorithms.formats import shrink_csv, shrink_toml, shrink_xml, shrink_yaml
from bug_bonsai.algorithms.hdd_html import shrink_html
from bug_bonsai.algorithms.hdd_json import shrink_json
from bug_bonsai.algorithms.probdd import shrink_text_probdd
from bug_bonsai.algorithms.python_ast import shrink_python
from bug_bonsai.algorithms.tree_sitter_ast import shrink_tree_sitter
from bug_bonsai.history import record_run
from bug_bonsai.models import Outcome, ShrinkResult
from bug_bonsai.oracle import Oracle

DEFAULT_MAX_RETURN_CHARS = 8_000
DEFAULT_FALLBACK_STRATEGY: tuple[str, str] = ("probdd", "lines")

# Code-level shrinking strategies whose output is executable source code.
# Add any future code reducers (e.g. tree-sitter JS/TS/Go/Rust) here so they
# automatically inherit traceback pinning and the semantic-drift warning.
CODE_STRATEGIES: frozenset[str] = frozenset({"python_ast", "tree_sitter"})

CODE_FILE_WARNING = (
    "Code-level shrinking may delete guards, validation, or setup that previously "
    "prevented the same error signature from firing on another path. Treat "
    "minimized_input as a reproduction candidate and verify the root cause against "
    "the untouched original file."
)

RunnerFn = Callable[[str, Oracle, str], ShrinkResult]

STRATEGIES: dict[str, RunnerFn] = {
    "ddmin": lambda content, oracle, mode: shrink_text(content, oracle, mode=mode),
    "probdd": lambda content, oracle, mode: shrink_text_probdd(content, oracle, mode=mode),
    "hdd_json": lambda content, oracle, mode: shrink_json(content, oracle, mode=mode),
    "hdd_yaml": lambda content, oracle, mode: shrink_yaml(content, oracle, mode=mode),
    "hdd_toml": lambda content, oracle, mode: shrink_toml(content, oracle, mode=mode),
    "hdd_csv": lambda content, oracle, mode: shrink_csv(content, oracle, mode=mode),
    "hdd_html": lambda content, oracle, mode: shrink_html(content, oracle, mode=mode),
    "hdd_xml": lambda content, oracle, mode: shrink_xml(content, oracle, mode=mode),
    "python_ast": lambda content, oracle, mode: shrink_python(content, oracle, mode=mode),
    "tree_sitter": lambda content, oracle, mode: shrink_tree_sitter(content, oracle, mode=mode),
}

_ERROR_LINE_RE = re.compile(
    r"(?:Error|Exception|FATAL|PANIC|AssertionError|Traceback|FAILED|SyntaxError|TypeError|"
    r"ValueError|KeyError|ZeroDivisionError|IndexError|AttributeError|RuntimeError|"
    r"OutOfMemoryError)\b"
)

_PY_FRAME_RE = re.compile(r'^\s*File\s+"[^"]+",\s+line\s+\d+,\s+in\s+(.+?)\s*$')


def extract_signature(output: str) -> str | None:
    """Extract the most informative error line from combined stdout/stderr."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines:
        return None
    for line in reversed(lines):
        if _ERROR_LINE_RE.search(line):
            return line[:300]
    return lines[-1][:300]


def extract_signature_spec(output: str) -> tuple[str | None, bool, str | None]:
    """Extract ``(pattern, use_regex, deepest_frame)`` from combined stdout/stderr.

    For Python tracebacks containing frame headers, pins the match to both the
    deepest function name and the exception line (ignoring shifting line numbers)
    so shrinking does not drift onto a different crash with the same error text.
    """
    exc_line = extract_signature(output)
    if exc_line is None:
        return None, False, None

    frames: list[str] = []
    for raw_line in output.splitlines():
        match = _PY_FRAME_RE.match(raw_line)
        if match:
            frames.append(match.group(1))

    if frames:
        deepest = frames[-1]
        # Use whitespace/end lookahead instead of \b so names like <module> match.
        pattern = rf"in {re.escape(deepest)}(?=\s|$).*{re.escape(exc_line)}"
        return pattern, True, deepest

    return exc_line, False, None


def _write_temp_artifact(text: str, *, suffix: str = ".txt", prefix: str = "shrink_") -> str:
    """Write ``text`` to an isolated file in the OS temp directory (never the user's repo)."""
    temp_dir = Path(tempfile.gettempdir()) / "bug_bonsai"
    temp_dir.mkdir(parents=True, exist_ok=True)
    path = temp_dir / f"{prefix}{uuid.uuid4().hex[:12]}{suffix}"
    path.write_text(text, encoding="utf-8")
    return str(path)


def _apply_progressive_fallback(
    payload: dict[str, Any],
    *,
    full_error_output: str,
    suffix: str,
    max_return_chars: int,
) -> dict[str, Any]:
    """Ensure responses stay within token budget while never blocking the caller."""
    metadata = dict(payload.get("metadata") or {})
    minimized = str(payload.get("minimized_input", ""))

    if len(minimized) > max_return_chars:
        min_path = _write_temp_artifact(minimized, suffix=suffix or ".txt", prefix="minimized_")
        metadata["minimized_path"] = min_path
        metadata["minimized_truncated"] = True
        metadata["note"] = (
            "Minimized output exceeded max_return_chars; full text was written to a temp file "
            "at minimized_path."
        )
        payload["minimized_input"] = minimized[:max_return_chars] + "\n... [truncated]"

    stats = payload.get("stats") or {}
    low_reduction = float(stats.get("token_reduction_pct", 0.0)) < 10.0
    stopped_early = bool(payload.get("stopped_early"))

    if (stopped_early or low_reduction) and full_error_output:
        if len(full_error_output) <= max_return_chars:
            metadata["error_output"] = full_error_output
        else:
            err_path = _write_temp_artifact(full_error_output, suffix=".log", prefix="error_")
            metadata["error_log_path"] = err_path
            metadata["error_output_truncated"] = True
            # Include tail where tracebacks and root exceptions normally appear.
            metadata["error_output_tail"] = full_error_output[-max_return_chars:]

    payload["metadata"] = metadata
    return payload


def _error_payload(
    status: str,
    message: str,
    *,
    strategy: str = "",
    mode: str = "",
    error_output: str = "",
    max_return_chars: int = DEFAULT_MAX_RETURN_CHARS,
) -> dict[str, Any]:
    metadata: dict[str, Any] = {"reason": message}
    if error_output:
        if len(error_output) <= max_return_chars:
            metadata["error_output"] = error_output
        else:
            metadata["error_log_path"] = _write_temp_artifact(
                error_output, suffix=".log", prefix="error_"
            )
            metadata["error_output_tail"] = error_output[-max_return_chars:]
            metadata["error_output_truncated"] = True
    return {
        "status": status,
        "strategy": strategy,
        "mode": mode,
        "matched_error": extract_signature(error_output) or "",
        "minimized_input": "",
        "stats": None,
        "stopped_early": False,
        "stop_reason": message,
        "metadata": metadata,
    }


def _resolve_strategy(
    input_path: Path,
    algorithm: str,
    mode: str,
) -> tuple[str, str]:
    detected_strategy, detected_mode = detect_strategy(input_path)
    chosen_strategy = detected_strategy if algorithm == "auto" else algorithm
    if mode != "auto":
        chosen_mode = mode
    elif algorithm in {"ddmin", "probdd"} and detected_mode not in {"lines", "chars"}:
        chosen_mode = "lines"
    else:
        chosen_mode = detected_mode
    if chosen_strategy not in STRATEGIES:
        raise ValueError(
            f"Unknown algorithm {chosen_strategy!r}. Available: {', '.join(sorted(STRATEGIES))}."
        )
    return chosen_strategy, chosen_mode


def shrink_file(
    input_path: str | Path,
    command: str,
    *,
    signature: str | None = None,
    use_regex: bool = False,
    algorithm: str = "auto",
    mode: str = "auto",
    timeout: float = 10.0,
    max_runs: int | None = 200,
    cwd: str | Path | None = None,
    max_return_chars: int = DEFAULT_MAX_RETURN_CHARS,
    source: str = "cli",
) -> tuple[ShrinkResult | None, dict[str, Any]]:
    """Run shrinking safely on ``input_path`` and return ``(result_or_none, payload)``.

    The original file is only ever read; candidate inputs are passed via ``stdin``
    or ephemeral temp files managed by ``Oracle``.
    """
    path = Path(input_path)
    if not command or not command.strip():
        return None, _error_payload(
            "invalid_command",
            "Delta debugging requires a non-empty re-runnable command.",
        )

    if not path.exists() or not path.is_file():
        return None, _error_payload(
            "file_not_found",
            f"Input file does not exist or is not a file: {path}",
        )

    try:
        strategy, chosen_mode = _resolve_strategy(path, algorithm, mode)
    except ValueError as exc:
        return None, _error_payload("invalid_algorithm", str(exc))

    try:
        original_content = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return None, _error_payload("read_error", f"Failed to read {path}: {exc}")

    oracle = Oracle(
        command,
        signature=signature,
        use_regex=use_regex,
        timeout=timeout,
        max_runs=max_runs,
        cwd=cwd,
        file_suffix=path.suffix or ".txt",
    )

    # Probe original input once to confirm reproducibility and auto-extract signature.
    initial_outcome = oracle.test(original_content)
    initial_output = oracle.last_output

    if initial_outcome is Outcome.PASS:
        return None, _error_payload(
            "no_failure",
            "Initial input exited with code 0; nothing to shrink.",
            strategy=strategy,
            mode=chosen_mode,
            error_output=initial_output,
            max_return_chars=max_return_chars,
        )

    if initial_outcome is Outcome.UNRESOLVED:
        reason = (
            "Initial input did not match the requested error signature or timed out."
            if signature
            else "Initial input timed out or failed to execute."
        )
        return None, _error_payload(
            "unresolved",
            reason,
            strategy=strategy,
            mode=chosen_mode,
            error_output=initial_output,
            max_return_chars=max_return_chars,
        )

    deepest_frame: str | None = None
    if oracle.signature is None:
        extracted, extracted_is_regex, deepest_frame = extract_signature_spec(initial_output)
        if extracted:
            oracle.signature = extracted
            oracle.use_regex = extracted_is_regex
            oracle._pattern = (
                re.compile(extracted, re.MULTILINE | re.DOTALL)
                if extracted_is_regex
                else None
            )

    metadata: dict[str, Any] = {
        "input_path": str(path),
        "auto_signature": signature is None and bool(oracle.signature),
    }
    if deepest_frame is not None:
        metadata["signature_frame"] = deepest_frame
        metadata["signature_exception"] = extract_signature(initial_output)

    try:
        result = STRATEGIES[strategy](original_content, oracle, chosen_mode)
    except ValueError as exc:
        # Format/parser mismatch — fall back cleanly to probdd/lines so user is never blocked.
        fb_strategy, fb_mode = DEFAULT_FALLBACK_STRATEGY
        if (strategy, chosen_mode) == (fb_strategy, fb_mode):
            return None, _error_payload(
                "shrink_error",
                str(exc),
                strategy=strategy,
                mode=chosen_mode,
                error_output=initial_output,
                max_return_chars=max_return_chars,
            )
        metadata["fallback_reason"] = f"{strategy}/{chosen_mode} failed ({exc}); fell back to {fb_strategy}/{fb_mode}."
        try:
            result = STRATEGIES[fb_strategy](original_content, oracle, fb_mode)
        except ValueError as fb_exc:
            return None, _error_payload(
                "shrink_error",
                str(fb_exc),
                strategy=fb_strategy,
                mode=fb_mode,
                error_output=initial_output,
                max_return_chars=max_return_chars,
            )

    if result.strategy in CODE_STRATEGIES:
        metadata["code_file_warning"] = CODE_FILE_WARNING

    result.metadata.update(metadata)
    record_run(result, input_path=path, source=source)
    payload = result.to_dict()
    payload["status"] = "stopped_early" if result.stopped_early else "ok"
    payload = _apply_progressive_fallback(
        payload,
        full_error_output=initial_output,
        suffix=path.suffix or ".txt",
        max_return_chars=max_return_chars,
    )
    return result, payload
