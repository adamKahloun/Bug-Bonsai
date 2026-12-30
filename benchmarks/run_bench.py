"""Generalized benchmark & inspection runner for bug-bonsai algorithms.

Auto-selects (strategy, mode) from each fixture's file extension by default,
and supports comparing multiple registered algorithms once implemented.

Examples:
    .venv\\Scripts\\python.exe benchmarks/run_bench.py
    .venv\\Scripts\\python.exe benchmarks/run_bench.py --algo ddmin --mode lines
    .venv\\Scripts\\python.exe benchmarks/run_bench.py --algo all
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from bug_bonsai.algorithms import detect_strategy
from bug_bonsai.algorithms.ddmin import shrink_text
from bug_bonsai.algorithms.formats import shrink_csv, shrink_toml, shrink_xml, shrink_yaml
from bug_bonsai.algorithms.hdd_html import shrink_html
from bug_bonsai.algorithms.hdd_json import shrink_json
from bug_bonsai.algorithms.probdd import shrink_text_probdd
from bug_bonsai.algorithms.python_ast import shrink_python
from bug_bonsai.models import ShrinkResult
from bug_bonsai.oracle import Oracle

FIXTURES_DIR = Path(__file__).parent / "fixtures"

Runner = Callable[[str, Oracle, str], ShrinkResult]

# Register new algorithm wrappers here as they are implemented.
RUNNERS: dict[str, Runner] = {
    "ddmin": lambda content, oracle, mode: shrink_text(content, oracle, mode=mode),
    "probdd": lambda content, oracle, mode: shrink_text_probdd(content, oracle, mode=mode),
    "hdd_json": lambda content, oracle, mode: shrink_json(content, oracle, mode=mode),
    "hdd_yaml": lambda content, oracle, mode: shrink_yaml(content, oracle, mode=mode),
    "hdd_toml": lambda content, oracle, mode: shrink_toml(content, oracle, mode=mode),
    "hdd_csv": lambda content, oracle, mode: shrink_csv(content, oracle, mode=mode),
    "hdd_html": lambda content, oracle, mode: shrink_html(content, oracle, mode=mode),
    "hdd_xml": lambda content, oracle, mode: shrink_xml(content, oracle, mode=mode),
    "python_ast": lambda content, oracle, mode: shrink_python(content, oracle, mode=mode),
}

# Restrict format-specific runners when using --algo all.
FORMAT_EXTENSIONS: dict[str, frozenset[str]] = {
    "hdd_json": frozenset({".json", ".ipynb", ".har"}),
    "hdd_yaml": frozenset({".yaml", ".yml"}),
    "hdd_toml": frozenset({".toml"}),
    "hdd_csv": frozenset({".csv", ".tsv"}),
    "hdd_html": frozenset({".html", ".htm"}),
    "hdd_xml": frozenset({".xml", ".svg"}),
    "python_ast": frozenset({".py", ".pyi"}),
}

# Which fallback (strategy, mode) to use in auto mode if a specialized algorithm
# is not registered yet.
FALLBACK_STRATEGY: tuple[str, str] = ("ddmin", "lines")


@dataclass(frozen=True)
class BenchCase:
    """A single benchmark fixture and its target failure oracle."""

    name: str
    description: str
    fixture: str
    command: str
    signature: str | None = None
    use_regex: bool = False
    timeout: float = 5.0
    max_runs: int | None = 200


def _py_cmd(code: str) -> str:
    return subprocess.list2cmdline([sys.executable, "-c", code])


def _build_cases() -> list[BenchCase]:
    return [
        BenchCase(
            name="Single-Line Log Crash",
            description="40-line server log containing one OutOfMemoryError entry.",
            fixture="server_log.txt",
            command=_py_cmd(
                "import sys; data = sys.stdin.read(); "
                "sys.stderr.write('OutOfMemoryError: heap exhausted\\n') "
                "if 'OutOfMemoryError: heap exhausted' in data else None; "
                "sys.exit(1 if 'OutOfMemoryError: heap exhausted' in data else 0)"
            ),
            signature="OutOfMemoryError: heap exhausted",
        ),
        BenchCase(
            name="Two-Step Interacting Workflow",
            description="26-step config where only SET_MODE=batch + FLUSH_BUFFER=false together fail.",
            fixture="workflow.txt",
            command=_py_cmd(
                "import sys; data = sys.stdin.read(); "
                "bad = ('SET_MODE=batch' in data) and ('FLUSH_BUFFER=false' in data); "
                "sys.stderr.write('AssertionError: batch flushed before commit\\n') if bad else None; "
                "sys.exit(1 if bad else 0)"
            ),
            signature="AssertionError: batch flushed before commit",
        ),
        BenchCase(
            name="HTML Crash (with UNRESOLVED guard)",
            description="31-line HTML document; unbalanced tags return UNRESOLVED instead of FAIL/PASS.",
            fixture="page.html",
            command=_py_cmd(
                "import sys; data = sys.stdin.read(); "
                "lines = [l.strip() for l in data.splitlines() if l.strip()]; "
                "valid = bool(lines) and lines[0] == '<html>' and lines[-1] == '</html>'; "
                "sys.stderr.write('SyntaxError: missing html wrapper\\n') if not valid else None; "
                "bad = valid and 'TRIGGER_NULL_DEREF' in data; "
                "sys.stderr.write('TypeError: cannot read properties of null\\n') if bad else None; "
                "sys.exit(1 if (not valid or bad) else 0)"
            ),
            signature="TypeError: cannot read properties of null",
        ),
        BenchCase(
            name="Webhook JSON Negative Tax Rate",
            description="Nested billing webhook JSON failing when any order has tax < 0.",
            fixture="webhook.json",
            command=_py_cmd(
                "import json, sys; "
                "payload = json.load(sys.stdin); "
                "orders = payload.get('orders', []) if isinstance(payload, dict) else []; "
                "bad = any(isinstance(o, dict) and isinstance(o.get('tax'), (int, float)) and o['tax'] < 0 for o in orders); "
                "sys.stderr.write('ValueError: negative tax rate\\n') if bad else None; "
                "sys.exit(1 if bad else 0)"
            ),
            signature="ValueError: negative tax rate",
        ),
        BenchCase(
            name="Python Script ZeroDivisionError",
            description="62-line Python utility with unused imports/helpers and one ZeroDivisionError.",
            fixture="buggy_script.py",
            command=f"{subprocess.list2cmdline([sys.executable])} {{input}}",
            signature="ZeroDivisionError",
        ),
    ]


def _resolve_runs(
    fixture_path: Path,
    algo_arg: str,
    mode_arg: str,
    console: Console,
) -> list[tuple[str, str]]:
    """Return ``(strategy, mode)`` pairs to execute for ``fixture_path``."""
    detected_strategy, detected_mode = detect_strategy(fixture_path)

    if algo_arg == "all":
        suffix = fixture_path.suffix.lower()
        pairs: list[tuple[str, str]] = []
        for strategy in RUNNERS:
            allowed = FORMAT_EXTENSIONS.get(strategy)
            if allowed is not None and suffix not in allowed:
                continue
            mode = mode_arg if mode_arg != "auto" else (detected_mode if strategy == detected_strategy else "lines")
            pairs.append((strategy, mode))
        return pairs

    strategy = detected_strategy if algo_arg == "auto" else algo_arg
    mode = detected_mode if mode_arg == "auto" else mode_arg

    if strategy not in RUNNERS:
        if algo_arg == "auto":
            fb_strategy, fb_mode = FALLBACK_STRATEGY
            console.print(
                f"[yellow]Note:[/yellow] '{strategy}' is not implemented yet for "
                f"'{fixture_path.name}'; falling back to {fb_strategy}/{fb_mode}."
            )
            return [(fb_strategy, fb_mode if mode_arg == "auto" else mode_arg)]
        console.print(f"[red]Skipping '{strategy}':[/red] not registered in RUNNERS.")
        return []

    return [(strategy, mode)]


def _render_result(console: Console, case: BenchCase, result: ShrinkResult, *, show_before: bool) -> None:
    stats = result.stats
    console.print(f"[bold]Strategy:[/bold] {result.strategy}/{result.mode}   [bold]Matched error:[/bold] [red]{result.matched_error}[/red]\n")

    if show_before:
        console.print(
            Panel(
                result.original_input.rstrip("\n") or "<empty>",
                title=f"[yellow]Before[/yellow] ({stats.original_lines} lines, {stats.original_bytes} B, ~{stats.original_tokens} tok)",
                border_style="yellow",
            )
        )
    console.print(
        Panel(
            result.minimized_input.rstrip("\n") or "<empty>",
            title=f"[green]After ({result.strategy}/{result.mode})[/green] ({stats.minimized_lines} lines, {stats.minimized_bytes} B, ~{stats.minimized_tokens} tok)",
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

    exec_info = (
        f"[bold]Oracle runs:[/bold] {stats.test_runs}   "
        f"[bold]Cache hits:[/bold] {stats.cache_hits}   "
        f"[bold]Unresolved:[/bold] {stats.unresolved_runs}   "
        f"[bold]Elapsed:[/bold] {stats.elapsed_sec:.3f}s"
    )
    if result.stopped_early:
        exec_info += f"   [bold red]Stopped early:[/bold red] {result.stop_reason}"
    console.print(exec_info)
    console.print()


def _render_comparison(console: Console, case_name: str, results: list[ShrinkResult]) -> None:
    """Render a side-by-side comparison table when multiple algorithms ran on a fixture."""
    table = Table(show_header=True, header_style="bold cyan", title=f"Comparison: {case_name}")
    table.add_column("Strategy")
    table.add_column("Bytes", justify="right")
    table.add_column("Lines", justify="right")
    table.add_column("Tokens", justify="right")
    table.add_column("Runs", justify="right")
    table.add_column("Cache", justify="right")
    table.add_column("Unresolved", justify="right")
    table.add_column("Elapsed", justify="right")

    for r in results:
        s = r.stats
        table.add_row(
            f"{r.strategy}/{r.mode}",
            f"{s.minimized_bytes} ({s.byte_reduction_pct:.1f}%)",
            f"{s.minimized_lines} ({s.line_reduction_pct:.1f}%)",
            f"{s.minimized_tokens} ({s.token_reduction_pct:.1f}%)",
            str(s.test_runs),
            str(s.cache_hits),
            str(s.unresolved_runs),
            f"{s.elapsed_sec:.3f}s",
        )
    console.print(table)
    console.print()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run bug-bonsai benchmarks and inspect before/after stats.")
    parser.add_argument(
        "--algo",
        default="auto",
        help="Algorithm to run: auto (by extension), all (compare registered), or a name in RUNNERS.",
    )
    parser.add_argument(
        "--mode",
        default="auto",
        help="Chunking mode override (auto, lines, chars, json, ast).",
    )
    parser.add_argument(
        "--case",
        default=None,
        help="Optional substring filter on fixture filename or case name.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    """Run configured benchmark cases and print before/after output and stats."""
    args = _parse_args(argv)
    console = Console()

    cases = _build_cases()
    if args.case:
        needle = args.case.lower()
        cases = [c for c in cases if needle in c.name.lower() or needle in c.fixture.lower()]
        if not cases:
            console.print(f"[red]No cases matched filter:[/red] {args.case!r}")
            return

    for case in cases:
        fixture_path = FIXTURES_DIR / case.fixture
        content = fixture_path.read_text(encoding="utf-8")

        console.rule(f"[bold cyan]{case.name}[/bold cyan]")
        console.print(f"[dim]{case.description} (fixture: {case.fixture})[/dim]")

        run_pairs = _resolve_runs(fixture_path, args.algo, args.mode, console)
        results: list[ShrinkResult] = []

        for idx, (strategy, mode) in enumerate(run_pairs):
            oracle = Oracle(
                case.command,
                signature=case.signature,
                use_regex=case.use_regex,
                timeout=case.timeout,
                max_runs=case.max_runs,
                file_suffix=fixture_path.suffix or ".txt",
            )
            try:
                result = RUNNERS[strategy](content, oracle, mode)
            except ValueError as exc:
                console.print(f"[yellow]Skipping {strategy}/{mode}:[/yellow] {exc}\n")
                continue
            results.append(result)
            _render_result(console, case, result, show_before=(idx == 0))

        if len(results) > 1:
            _render_comparison(console, case.name, results)


if __name__ == "__main__":
    main()
