# bug-bonsai

A standalone deterministic delta-debugging CLI (`bug-bonsai`) and **Model Context Protocol (MCP) server** that minimizes bloated failing inputs (JSON, YAML, TOML, CSV/TSV, HTML, XML/SVG, Python files, logs, fixtures) into the smallest possible input that still triggers the exact same failure signature — with **zero LLM calls during shrinking**.

## Why It Exists

When an AI coding agent hits a failing test on a large JSON payload, HTML page, or script, reading the entire file burns thousands of context tokens on noise. With `bug-bonsai`, the agent passes only the **file path** and **reproducing command** (~25 tokens). `bug-bonsai` runs locally on disk and returns just the minimal reproducer, matched error, and reduction stats.

## Setup

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

Optional exact token counting via `tiktoken` (otherwise falls back to a lightweight `ceil(len / 4)` heuristic):

```powershell
pip install -e ".[tokens,dev]"
```

*(YAML and TOML parsing are declared explicitly via `pyyaml` and `tomli; python_version < '3.11'`.)*

## Usage

### CLI (`bug-bonsai`)

Candidates are passed via `stdin` by default, or written to an ephemeral temp file when `{input}` appears in `command`.

```powershell
# Auto-detect strategy from extension and auto-extract error signature
bug-bonsai benchmarks\fixtures\webhook.json "python process_webhook.py {input}"

# Python AST shrinking with JSON output
bug-bonsai benchmarks\fixtures\buggy_script.py "D:\Projects\bug-bonsai\.venv\Scripts\python.exe {input}" --json

# Override algorithm, mode, signature, or write minimized output to a NEW file
bug-bonsai server.log "python check_log.py" --algo probdd --mode lines --signature "OutOfMemoryError" --output repro.log
```

Key options:
- `--signature / -s` — substring (or regex with `--regex`) matching the exact failure (auto-extracted if omitted)
- `--algo / -a` — `auto` (default, by extension), `ddmin`, `probdd`, `hdd_json`, `hdd_yaml`, `hdd_toml`, `hdd_csv`, `hdd_html`, `hdd_xml`, `python_ast`
- `--mode / -m` — `auto` (default), `lines`, `chars`, `json`, `yaml`, `toml`, `csv`, `tsv`, `html`, `xml`, `ast`
- `--timeout / -t` — per-run subprocess timeout in seconds (default: `10.0`)
- `--max-runs` — max uncached subprocess oracle calls (default: `200`)
- `--cwd` — working directory for the reproducing command
- `--output / -o` — explicitly write minimized output (refuses to overwrite `input_path`)
- `--max-return-chars` — limit before spilling oversized outputs to OS temp (default: `8000`)
- `--json` — emit compact JSON instead of Rich panels

### MCP Server (`prune_repro`)

Add to your MCP client configuration:

```json
{
  "mcpServers": {
    "bug-bonsai": {
      "command": "D:\\Projects\\bug-bonsai\\.venv\\Scripts\\python.exe",
      "args": ["-m", "bug_bonsai.server"]
    }
  }
}
```

Recommended rule for `AGENTS.md` / `.cursorrules`:
> When a failure involves a large input, fixture, or script file, call `prune_repro` with the file path and reproducing command instead of reading the entire file into context. Always double-check `metadata.code_file_warning` results against the untouched original file.

## Supported Extensions (Auto-Selection)

| Extensions | Strategy / Mode | Notes |
| :--- | :--- | :--- |
| `.json`, `.ipynb`, `.har` | `hdd_json` / `json` | Tree HDD with `W_ProbDD` inner minimizer |
| `.yaml`, `.yml` | `hdd_yaml` / `yaml` | Parses with PyYAML and reuses `hdd_json` |
| `.toml` | `hdd_toml` / `toml` | Parses with `tomllib`/`tomli`, validates serialized TOML |
| `.csv`, `.tsv` | `hdd_csv` / `csv` or `tsv` | Shrinks data rows (preserving header), optional row 0, then columns |
| `.html`, `.htm` | `hdd_html` / `html` | Stdlib `html.parser` DOM HDD, hoisting (skips raw-text tags), attr pruning |
| `.xml`, `.svg` | `hdd_xml` / `xml` | Stdlib `ElementTree` HDD, hoisting, attr pruning, default namespace preservation |
| `.py`, `.pyi` | `python_ast` / `ast` | Stdlib `ast` block/handler shrinking with `W_ProbDD`, syntax-validated every step |
| Everything else (`.log`, `.txt`, `.sql`, etc.) | `ddmin` / `lines` | Classic flat ddmin (or `--algo probdd` for weighted `W_ProbDD`) |

If a specialized parser fails (e.g., malformed JSON or Python `SyntaxError`), `runner.py` automatically falls back to `probdd/lines` and records `metadata.fallback_reason`.

## Safety & Code-File Guarantees

- **Original files are read-only:** `input_path` is never modified or deleted. Candidates run only via `stdin` or ephemeral temp files cleaned up in `finally:`.
- **No stray files in your repo:** Oversized fallback outputs are written only under `<OS temp>/bug_bonsai/`. Explicit writes happen only with `--output`, which refuses to overwrite `input_path`.
- **Progressive fallback (never blocks debugging):** If shrinking stops early (`MaxRunsExceeded`), reduces `<10%` of tokens, or exceeds `max_return_chars`, the response includes the error output/tail (or a temp file path) so work can continue immediately.
- **Traceback pinning for Python:** When `signature` is omitted on a Python traceback, `extract_signature_spec()` pins both the **deepest frame's function name** and the **exception line** (using `(?=\s|$)` so `<module>` works and shifting line numbers don't break matching).
- **Code-file warning (`CODE_STRATEGIES`):** Executable code strategies (`python_ast`, and any future code reducers added to `CODE_STRATEGIES`) emit `metadata.code_file_warning` reminding callers that deleting guards/setup can cause the same error on another path.

## Benchmarks

Run all fixtures with extension-based auto-selection, or compare registered algorithms side by side:

```powershell
.venv\Scripts\python.exe benchmarks/run_bench.py
.venv\Scripts\python.exe benchmarks/run_bench.py --case webhook --algo all
.venv\Scripts\python.exe benchmarks/run_bench.py --case page.html --algo all
```

### Measured Results (Windows, Python 3.10.11, `max_runs=200`)

**`webhook.json` (92 lines, 2,281 B, ~571 tok → `{"orders": [{"tax": -0.02}]}`):**

| Strategy | Bytes | Lines | Tokens | Runs | Cache | Unresolved | Elapsed |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `ddmin/lines` | 378 (`83.4%`) | 22 (`76.1%`) | 95 (`83.4%`) | 200 *(stopped early)* | 266 | 173 | 15.891s |
| **`hdd_json/json`** (`W_ProbDD`) | **28 (`98.8%`)** | **1 (`98.9%`)** | **7 (`98.8%`)** | **17** | 14 | **0** | **1.432s** |

**`page.html` (31 lines, 795 B, ~199 tok → `<html><script>...</script></html>`):**

| Strategy | Bytes | Lines | Tokens | Runs | Cache | Unresolved | Elapsed |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `ddmin/lines` | 85 (`89.3%`) | 3 (`90.3%`) | 22 (`88.9%`) | 52 | 39 | 35 | 10.655s |
| `probdd/lines` (`W_ProbDD`) | 85 (`89.3%`) | 3 (`90.3%`) | 22 (`88.9%`) | 27 | 8 | 12 | 3.554s |
| **`hdd_html/html`** | **79 (`90.1%`)** | **3 (`90.3%`)** | **20 (`90.0%`)** | 35 | 16 | **5** | **2.295s** |

**`buggy_script.py` (`python_ast`, 62 lines / 1,466 B / ~367 tok → 8 lines / 227 B / ~57 tok, `84.5%` byte reduction):**
- With `ddmin` inner minimizer: 130 runs, 74 unresolved, 40.835s
- With **`W_ProbDD` inner minimizer (T-PDD style)**: **97 runs**, 64 unresolved, **11.324s** (**3.6× faster**)

**Other fixtures:**
- `server_log.txt` (`ddmin/lines`): 40 lines → 1 line (`2,763 B → 95 B`, `96.56%`), 10 runs, 1.907s
- `workflow.txt` (interacting pair): `ddmin/lines` 30 runs (1.977s) vs. **`probdd/lines` 18 runs (1.120s)**

## Tests

```powershell
.venv\Scripts\pytest.exe -v
```

Currently **75 unit tests** covering `ddmin`, `probdd` / `W_ProbDD`, `hdd_json`, `hdd_html`, `python_ast`, format adapters (`yaml`, `toml`, `csv`/`tsv`, `xml`/`svg`), `Oracle`, `runner`, `cli`, and `server`.

## Repository Layout

```text
├── pyproject.toml
├── README.md
├── src/
│   └── bug_bonsai/
│       ├── __init__.py
│       ├── models.py               # Outcome enum, ShrinkStats, ShrinkResult
│       ├── oracle.py               # Subprocess runner, timeout guard, regex/substring matcher, SHA-256 cache
│       ├── token_stats.py          # Byte, line, and token counting (tiktoken + heuristic fallback)
│       ├── runner.py               # Safe shared orchestration, traceback pinning, progressive fallback
│       ├── algorithms/
│       │   ├── __init__.py         # EXTENSION_STRATEGIES and detect_strategy()
│       │   ├── ddmin.py            # Classic flat ddmin
│       │   ├── probdd.py           # ProbDD and weighted W_ProbDD (ICSE 2025)
│       │   ├── hdd_json.py         # Hierarchical Delta Debugging for JSON (W_ProbDD inner)
│       │   ├── hdd_html.py         # DOM/HTML HDD with hoisting and attribute pruning
│       │   ├── python_ast.py       # Python AST/block-level reducer (W_ProbDD inner)
│       │   └── formats.py          # YAML, TOML, CSV/TSV, and XML/SVG adapters
│       ├── cli.py                  # Typer CLI entry point (`bug-bonsai`)
│       └── server.py               # FastMCP server exposing `prune_repro`
├── benchmarks/
│   ├── fixtures/                   # server_log.txt, workflow.txt, page.html, webhook.json, buggy_script.py
│   └── run_bench.py                # Generalized runner & algorithm comparison tool
└── tests/                          # 75 pytest tests
```
