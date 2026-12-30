"""FastMCP server exposing the `prune_repro` tool."""

from __future__ import annotations

from typing import Any

from fastmcp import FastMCP

from bug_bonsai.history import summarize_history
from bug_bonsai.runner import DEFAULT_MAX_RETURN_CHARS, shrink_file

mcp = FastMCP("bug-bonsai")


@mcp.tool()
def prune_repro(
    input_path: str,
    command: str,
    signature: str | None = None,
    use_regex: bool = False,
    algorithm: str = "auto",
    mode: str = "auto",
    timeout: float = 10.0,
    max_runs: int = 200,
    cwd: str | None = None,
    max_return_chars: int = DEFAULT_MAX_RETURN_CHARS,
) -> dict[str, Any]:
    """Minimize a bloated failing input file into the smallest reproducer.

    Call this with the file path and reproducing command instead of reading the
    entire large file into context. The original file is never modified — all
    candidate evaluations use stdin or ephemeral temp files.

    If ``signature`` is omitted, the tool runs ``command`` once to capture the
    failure line automatically (for Python tracebacks, pinning both the deepest
    function name and exception line to prevent drifting onto unrelated errors).
    If ``algorithm``/``mode`` are ``"auto"``, the best reducer is selected from
    the file extension (JSON/IPYNB/HAR, YAML, TOML, CSV/TSV, HTML, XML/SVG,
    Python AST, optional Tree-sitter AST for JS/TS/Lua/Luau/Go/Rust/C/C++/SQL,
    or ProbDD/ddmin lines).

    For executable code strategies (e.g. ``python_ast``), ``metadata`` includes
    ``code_file_warning`` reminding callers to verify the root cause against the
    untouched original file. If shrinking stops early, fails to reduce
    significantly, or output exceeds ``max_return_chars``, progressive fallback
    includes the error output or a temp file path so debugging is never blocked.
    """
    _, payload = shrink_file(
        input_path,
        command,
        signature=signature,
        use_regex=use_regex,
        algorithm=algorithm,
        mode=mode,
        timeout=timeout,
        max_runs=max_runs,
        cwd=cwd,
        max_return_chars=max_return_chars,
        source="mcp",
    )
    return payload


@mcp.tool()
def token_savings(since_days: int | None = None) -> dict[str, Any]:
    """Return cumulative estimated tokens, bytes, and lines saved by bug-bonsai.

    Counts use a deterministic 4 chars/token estimate (``ceil(len / 4)``) and
    reflect only local metadata (no file contents, paths, or commands are stored).
    Pass ``since_days`` (e.g., ``7`` or ``30``) to filter to recent runs.
    This tool is read-only.
    """
    return summarize_history(since_days=since_days)


def main() -> None:
    """Run the bug-bonsai MCP server over stdio."""
    mcp.run(show_banner=False)


if __name__ == "__main__":
    main()
