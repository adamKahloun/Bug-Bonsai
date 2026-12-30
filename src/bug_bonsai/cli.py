"""Typer CLI entry point for `bug-bonsai`."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from bug_bonsai.history import reset_history, summarize_history
from bug_bonsai.models import ShrinkResult
from bug_bonsai.runner import DEFAULT_MAX_RETURN_CHARS, shrink_file

app = typer.Typer(
    name="bug-bonsai",
    help=(
        "Minimize bloated failing inputs using deterministic delta debugging. "
        "The input file is only ever read; candidate tests run via stdin or ephemeral temp files."
    ),
    no_args_is_help=True,
)


def _render_rich(console: Console, result: ShrinkResult, payload: dict[str, object]) -> None:
    stats = result.stats
    console.rule(f"[bold cyan]bug-bonsai ({result.strategy}/{result.mode})[/bold cyan]")
    console.print(f"[bold]Matched error:[/bold] [red]{result.matched_error}[/red]\n")

    minimized_text = str(payload.get("minimized_input", result.minimized_input))
    console.print(
        Panel(
            minimized_text.rstrip("\n") or "<empty>",
            title=(
                f"[green]Minimized[/green] "
                f"({stats.minimized_lines} lines, {stats.minimized_bytes} B, ~{stats.minimized_tokens} tok)"
            ),
            border_style="green",
        )
    )

    table = Table(show_header=True, header_style="bold magenta", title="Shrink Stats")
    table.add_column("Metric")
    table.add_column("Before", justify="right")
    table.add_column("After", justify="right")
    table.add_column("Reduction", justify="right")
    table.add_row("Bytes", str(stats.original_bytes), str(stats.minimized_bytes), f"{stats.byte_reduction_pct:.2f}%")
    table.add_row("Lines", str(stats.original_lines), str(stats.minimized_lines), f"{stats.line_reduction_pct:.2f}%")
    table.add_row("Tokens", str(stats.original_tokens), str(stats.minimized_tokens), f"{stats.token_reduction_pct:.2f}%")
    console.print(table)

    console.print(
        f"[bold]Oracle runs:[/bold] {stats.test_runs}   "
        f"[bold]Cache hits:[/bold] {stats.cache_hits}   "
        f"[bold]Unresolved:[/bold] {stats.unresolved_runs}   "
        f"[bold]Elapsed:[/bold] {stats.elapsed_sec:.3f}s"
    )

    metadata = payload.get("metadata") or {}
    if isinstance(metadata, dict):
        if metadata.get("code_file_warning"):
            console.print(f"[yellow]Warning:[/yellow] {metadata['code_file_warning']}")
        if metadata.get("fallback_reason"):
            console.print(f"[yellow]Fallback:[/yellow] {metadata['fallback_reason']}")
        if metadata.get("minimized_path"):
            console.print(f"[yellow]Full minimized output saved (temp):[/yellow] {metadata['minimized_path']}")
        if metadata.get("error_log_path"):
            console.print(f"[yellow]Full error log saved (temp):[/yellow] {metadata['error_log_path']}")

    if result.stopped_early:
        console.print(f"[bold red]Stopped early:[/bold red] {result.stop_reason}")


def _render_stats_rich(console: Console, summary: dict[str, Any]) -> None:
    window = (
        f"last {summary['since_days']} days"
        if summary.get("since_days") is not None
        else "all time"
    )
    console.rule(f"[bold cyan]bug-bonsai Token Savings ({window})[/bold cyan]")

    if summary["total_runs"] == 0:
        console.print("No shrinking runs recorded yet.")
        console.print(f"[dim]Ledger: {summary['history_path']}[/dim]")
        if not summary.get("tracking_enabled", True):
            console.print("[yellow]Tracking is currently disabled (BUG_BONSAI_NO_STATS).[/yellow]")
        return

    table = Table(show_header=True, header_style="bold magenta", title="Cumulative Savings")
    table.add_column("Metric")
    table.add_column("Original", justify="right")
    table.add_column("Minimized", justify="right")
    table.add_column("Saved", justify="right")
    table.add_row(
        "Est. Tokens",
        f"{summary['total_original_tokens']:,}",
        f"{summary['total_minimized_tokens']:,}",
        f"{summary['total_tokens_saved']:,} ({summary['avg_token_reduction_pct']:.2f}%)",
    )
    table.add_row(
        "Bytes",
        f"{summary['total_original_bytes']:,}",
        f"{summary['total_minimized_bytes']:,}",
        f"{summary['total_bytes_saved']:,}",
    )
    table.add_row(
        "Lines",
        f"{summary['total_original_lines']:,}",
        f"{summary['total_minimized_lines']:,}",
        f"{summary['total_lines_saved']:,}",
    )
    console.print(table)
    console.print(f"[bold]Total runs:[/bold] {summary['total_runs']}")

    by_strategy = summary.get("by_strategy") or {}
    if by_strategy:
        strat_table = Table(show_header=True, header_style="bold cyan", title="By Strategy")
        strat_table.add_column("Strategy")
        strat_table.add_column("Runs", justify="right")
        strat_table.add_column("Est. Tokens Saved", justify="right")
        strat_table.add_column("Bytes Saved", justify="right")
        for strat_name, bucket in by_strategy.items():
            strat_table.add_row(
                strat_name,
                str(bucket["runs"]),
                f"{bucket['tokens_saved']:,}",
                f"{bucket['bytes_saved']:,}",
            )
        console.print(strat_table)

    by_source = summary.get("by_source") or {}
    if by_source:
        src_parts = [f"{k}: {v['runs']} runs ({v['tokens_saved']:,} tok)" for k, v in by_source.items()]
        console.print(f"[bold]By source:[/bold] {'   '.join(src_parts)}")

    console.print(f"[dim]Estimate basis: {summary['token_estimate_basis']}[/dim]")
    console.print(f"[dim]Ledger: {summary['history_path']}[/dim]")
    if not summary.get("tracking_enabled", True):
        console.print("[yellow]Tracking is currently disabled (BUG_BONSAI_NO_STATS).[/yellow]")


@app.command()
def shrink(
    input_path: Optional[Path] = typer.Argument(
        None,
        help="Path to the failing input file (read-only; never modified).",
    ),
    command: Optional[str] = typer.Argument(
        None,
        help="Command that reproduces the failure. Use {input} for a temp file path, or omit for stdin.",
    ),
    signature: Optional[str] = typer.Option(
        None,
        "--signature",
        "-s",
        help="Substring (or regex with --regex) matching the exact failure. Auto-detected if omitted.",
    ),
    use_regex: bool = typer.Option(
        False,
        "--regex",
        help="Treat --signature as a regular expression (MULTILINE | DOTALL).",
    ),
    algorithm: str = typer.Option(
        "auto",
        "--algo",
        "-a",
        help="Shrinking algorithm: auto (by extension), ddmin, probdd, hdd_json, hdd_yaml, hdd_toml, hdd_csv, hdd_html, hdd_xml, python_ast, tree_sitter.",
    ),
    mode: str = typer.Option(
        "auto",
        "--mode",
        "-m",
        help="Chunking mode override (auto, lines, chars, json, yaml, toml, csv, tsv, html, xml, ast).",
    ),
    timeout: float = typer.Option(
        10.0,
        "--timeout",
        "-t",
        help="Per-run subprocess timeout in seconds.",
    ),
    max_runs: int = typer.Option(
        200,
        "--max-runs",
        help="Maximum uncached oracle subprocess executions.",
    ),
    cwd: Optional[Path] = typer.Option(
        None,
        "--cwd",
        help="Working directory for running the command.",
    ),
    output: Optional[Path] = typer.Option(
        None,
        "--output",
        "-o",
        help="Optional path to explicitly write the minimized result (never overwrites input_path automatically).",
    ),
    max_return_chars: int = typer.Option(
        DEFAULT_MAX_RETURN_CHARS,
        "--max-return-chars",
        help="Display/JSON character limit before spilling full output to a temp file.",
    ),
    as_json: bool = typer.Option(
        False,
        "--json",
        help="Emit JSON output instead of Rich panels.",
    ),
    show_stats: bool = typer.Option(
        False,
        "--stats",
        help="Show cumulative estimated tokens saved across runs (4 chars/token) and exit.",
    ),
    since_days: Optional[int] = typer.Option(
        None,
        "--since-days",
        min=0,
        help="Limit --stats output to runs from the last N days.",
    ),
    do_reset_stats: bool = typer.Option(
        False,
        "--reset-stats",
        help="Clear the local token-savings history ledger and exit.",
    ),
    run_mcp: bool = typer.Option(
        False,
        "--mcp",
        help="Start the bug-bonsai MCP server over stdio (handy for `uvx bug-bonsai --mcp`).",
    ),
) -> None:
    """Shrink a failing input file to a minimal reproducer without modifying the original."""
    if run_mcp:
        from bug_bonsai.server import main as run_mcp_server

        run_mcp_server()
        return

    console = Console()

    if do_reset_stats:
        removed = reset_history()
        if as_json:
            typer.echo(json.dumps({"reset": True, "removed": removed}, indent=2))
        elif removed:
            console.print("[green]Cleared bug-bonsai token-savings history.[/green]")
        else:
            console.print("No token-savings history file found; nothing to clear.")
        return

    if show_stats:
        summary = summarize_history(since_days=since_days)
        if as_json:
            typer.echo(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            _render_stats_rich(console, summary)
        return

    if input_path is None or command is None:
        console.print("[red]Missing required arguments:[/red] INPUT_PATH and COMMAND.")
        console.print("Run [bold]bug-bonsai --help[/bold] for usage, or [bold]bug-bonsai --stats[/bold] for token savings.")
        raise typer.Exit(code=2)

    result, payload = shrink_file(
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
        source="cli",
    )

    if output is not None and result is not None:
        if output.resolve() == input_path.resolve():
            console.print("[red]Refusing to overwrite input_path directly; choose a different --output path.[/red]")
            raise typer.Exit(code=2)
        output.write_text(result.minimized_input, encoding="utf-8")
        payload.setdefault("metadata", {})["output_path"] = str(output)

    if as_json:
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
        if result is None:
            raise typer.Exit(code=1)
        return

    if result is None:
        console.print(f"[red]{payload['status']}:[/red] {payload['stop_reason']}")
        metadata = payload.get("metadata") or {}
        if isinstance(metadata, dict) and metadata.get("error_output"):
            console.print(Panel(str(metadata["error_output"]), title="Command Output", border_style="red"))
        raise typer.Exit(code=1)

    _render_rich(console, result, payload)


if __name__ == "__main__":
    app()
