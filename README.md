# bug-bonsai

[![PyPI version](https://img.shields.io/pypi/v/bug-bonsai)](https://pypi.org/project/bug-bonsai/)
[![CI](https://github.com/adamKahloun/Bug-Bonsai/actions/workflows/ci.yml/badge.svg)](https://github.com/adamKahloun/Bug-Bonsai/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

A standalone deterministic delta-debugging CLI (`bug-bonsai`) and **Model Context Protocol (MCP) server** that minimizes bloated failing inputs (JSON, YAML, TOML, CSV/TSV, HTML, XML/SVG, Python, and 15+ languages via optional Tree-sitter) into the smallest possible input that still triggers the exact same failure signature — with **zero LLM calls during shrinking**.

### What It Looks Like

```text
Input:   webhook.json      92 lines   |  2,281 B  |  ~571 tok
Output:  {"orders": [{"tax": -0.02}]}  1 line  |  28 B  |  ~7 tok
Result:  98.8% smaller · 17 runs · 1.38s · 0 LLM calls
```

| Input | Before → After | Reduction | Time |
| :--- | ---: | ---: | ---: |
| Truncated MCP JSON (`Note:` header) | 22,317 → **30 B** *(5,580 → 8 tok)* | **99.9%** | 2.44s |
| Roblox hierarchy XML (74 scripts) | 15,892 → **67 B** *(3,973 → 17 tok)* | **99.6%** | 2.52s |
| `DefinitionValidator.luau` | 2,329 → **213 B** *(583 → 54 tok)* | **90.8%** | 1.21s |
| Multi-CTE `analytics.sql` | 568 → **53 B** *(142 → 14 tok)* | **90.7%** | — |
| `buggy_script.py` (`python_ast`) | 1,466 → **227 B** *(367 → 57 tok)* | **84.5%** | 10.46s |

## Why It Exists

When an AI coding agent hits a failing test on a large JSON payload, HTML page, or script, reading the entire file burns thousands of context tokens on noise. With `bug-bonsai`, the agent passes only the **file path** and **reproducing command** (~25 tokens). `bug-bonsai` runs locally on disk and returns just the minimal reproducer, matched error, and reduction stats. Letting your agent fix the issue while only reading the important information.

## Setup

### Ask Your Agent to Set It Up

Paste this into Antigravity, Codex, Claude Code, Cursor, or another local agent:

```text
Set up bug-bonsai for this client using
https://github.com/adamKahloun/Bug-Bonsai/blob/main/INSTALL.md
Verify that prune_repro and token_savings are working.
```

### Prerequisites

- **Python 3.10+**
- **Git** *(only needed for Option 2: Clone / From Source)*

### Install

<details open>
<summary><b>Option 1: PyPI / <code>uvx</code> (Recommended)</b></summary>

You only need **either `uvx` or `pip`** — not both.

**A. Zero-install with `uvx`** *(comes with `uv`, runs in an isolated cache — no `pip install` needed)*:

```bash
uvx bug-bonsai --help
uvx bug-bonsai --mcp
```

**B. Permanent install with `pip`**:

```bash
pip install bug-bonsai
# Optional: Tree-sitter multi-language AST shrinking (JS/TS, Lua/Luau, Go, Rust, C/C++, SQL, ...)
pip install "bug-bonsai[treesitter]"
# Optional: exact token counts via tiktoken
pip install "bug-bonsai[tokens]"
```

</details>

<details>
<summary><b>Option 2: Clone / From Source</b></summary>

**Windows (PowerShell):**

```powershell
git clone https://github.com/adamKahloun/Bug-Bonsai.git
cd Bug-Bonsai
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

**macOS / Linux:**

```bash
git clone https://github.com/adamKahloun/Bug-Bonsai.git
cd Bug-Bonsai
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

*(Optional)* Install `tiktoken` for exact token counts, or `treesitter` for syntax-preserving AST shrinking across 15+ additional languages (JS/TS, Lua/Luau, Go, Rust, C/C++, Java, C#, Ruby, PHP, Bash, SQL, Kotlin, Swift):

```bash
pip install -e ".[tokens,dev]"
pip install -e ".[treesitter,dev]"
```

Run tests to verify your source checkout:

```bash
pytest -v
```

You should see all **92 tests** passing.

</details>

> YAML and TOML parsing are included by default via `pyyaml` and `tomli; python_version < '3.11'`.

### Verify Your Install

```bash
bug-bonsai --help
```

To launch the MCP server over stdio directly, run `bug-bonsai-mcp` (or `bug-bonsai --mcp`).

## Usage

### MCP Server (`prune_repro`, `token_savings`)

Add `bug-bonsai` to your MCP client's config file:

- **Antigravity:** `~/.gemini/config/mcp_config.json` (Windows: `C:\Users\<USERNAME>\.gemini\config\mcp_config.json`), or open it via **Settings → MCP Servers → Open MCP Config**
- **Cursor:** `~/.cursor/mcp.json` (or `.cursor/mcp.json` inside a project)
- **Claude Desktop:** `%APPDATA%\Claude\claude_desktop_config.json` (Windows) / `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS)

<details open>
<summary><b>Option 1: PyPI / <code>uvx</code> (Recommended)</b></summary>

```json
{
  "mcpServers": {
    "bug-bonsai": {
      "command": "uvx",
      "args": ["bug-bonsai", "--mcp"]
    }
  }
}
```

With optional Tree-sitter multi-language AST support:

```json
{
  "mcpServers": {
    "bug-bonsai": {
      "command": "uvx",
      "args": ["--from", "bug-bonsai[treesitter]", "bug-bonsai-mcp"]
    }
  }
}
```

*(If installed globally via `pip install bug-bonsai`, you can also use `"command": "bug-bonsai-mcp"` with `"args": []`.)*

</details>

<details>
<summary><b>Option 2: Clone / From Source</b></summary>

Point `command` to the **absolute path** of your virtual environment's Python executable:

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

On macOS / Linux, point `command` to `/path/to/bug-bonsai/.venv/bin/python`.

</details>

Restart or reload your MCP servers after saving, and confirm both **`prune_repro`** and **`token_savings`** appear.

Recommended rule for `AGENTS.md` / `.cursorrules`:
> When a failure involves a large input, fixture, or script file, call `prune_repro` with the file path and reproducing command instead of reading the entire file into context. Always double-check `metadata.code_file_warning` results against the untouched original file.

You can also ask your AI agent *"How many tokens has bug-bonsai saved me?"* — it can call the read-only **`token_savings(since_days=...)`** MCP tool to report cumulative estimated tokens, bytes, and lines saved (4 chars/token) plus a breakdown by strategy.

### CLI (`bug-bonsai`)

```text
bug-bonsai <input_path> <command> [options]
```

- `<input_path>` — Path to the failing input file. **Read-only:** `bug-bonsai` never modifies or deletes this file.
- `<command>` — Shell command that reproduces the failure. Wrap it in quotes so flags and spaces stay together.

#### How Candidates Are Passed: `stdin` vs. `{input}`

`bug-bonsai` tests hundreds of shrunk versions ("candidates") of `<input_path>` against `<command>`. There are two ways `<command>` receives each candidate:

| Mode | When to use | How it works |
| :--- | :--- | :--- |
| **`stdin`** *(default)* | Commands that read from standard input (`jq`, custom stdin scripts, etc.) | Omit `{input}`. Each candidate is piped directly into `<command>`'s `stdin`. |
| **`{input}` placeholder** | Commands that expect a file path argument (`python script.py`, compilers, linters, parsers) | Include `{input}` in `<command>`. For each candidate, `bug-bonsai` writes the text to a fresh temporary file (preserving the original file extension), replaces `{input}` with a shell-quoted path to that temp file, runs `<command>`, and deletes the temp file in a `finally:` block. |

In both modes, your original `<input_path>` is untouched.

A candidate counts as:
- **`FAIL`** (bug still reproduces) if `<command>` exits non-zero **and** its combined `stdout`/`stderr` matches the failure signature.
- **`PASS`** if `<command>` exits with code `0`.
- **`UNRESOLVED`** if it exits non-zero with a *different* error, times out, or fails to launch.

#### Examples

```powershell
# 1. File-path mode ({input}) — auto-detects hdd_json from .json and auto-extracts the error signature
bug-bonsai benchmarks\fixtures\webhook.json "python process_webhook.py {input}"

# 2. Python AST shrinking with {input} and machine-readable JSON output
bug-bonsai benchmarks\fixtures\buggy_script.py "python {input}" --json

# 3. Stdin mode (no {input}) — pipes each candidate line-by-line into check_log.py
bug-bonsai server.log "python check_log.py" --algo probdd --mode lines --signature "OutOfMemoryError"

# 4. Save the minimal repro to a NEW file (refuses to overwrite input_path)
bug-bonsai server.log "python check_log.py" -o repro.log
```

#### Key Options

| Option | Short | Default | Description |
| :--- | :---: | :--- | :--- |
| `--signature` | `-s` | *(auto)* | Substring (or regex with `--regex`) matching the exact failure. Auto-extracted from the initial failure if omitted. |
| `--regex` | | `false` | Interpret `--signature` as a regular expression (`MULTILINE \| DOTALL`). |
| `--algo` | `-a` | `auto` | Algorithm: `auto` (by extension), `ddmin`, `probdd`, `hdd_json`, `hdd_yaml`, `hdd_toml`, `hdd_csv`, `hdd_html`, `hdd_xml`, `python_ast`, `tree_sitter`. Passing `ddmin`/`probdd` with `--mode auto` defaults to `lines`. |
| `--mode` | `-m` | `auto` | Chunking mode override: `auto`, `lines`, `chars`, `json`, `yaml`, `toml`, `csv`, `tsv`, `html`, `xml`, `ast`, or a Tree-sitter language name (e.g., `luau`, `javascript`, `sql`). |
| `--timeout` | `-t` | `10.0` | Per-run subprocess timeout in seconds (kills the full process tree on timeout). |
| `--max-runs` | | `200` | Maximum uncached subprocess oracle calls before stopping early. |
| `--cwd` | | *(current)* | Working directory for running `<command>`. |
| `--output` | `-o` | *(none)* | Explicitly write the minimized output to a new file (refuses to overwrite `input_path`). |
| `--max-return-chars` | | `8000` | Output length limit before spilling the full result to `<OS temp>/bug_bonsai/`. |
| `--json` | | `false` | Emit compact JSON instead of Rich terminal panels. |
| `--stats` | | `false` | Show cumulative estimated tokens, bytes, and lines saved (4 chars/token) and exit. |
| `--since-days` | | *(all)* | Limit `--stats` output to runs from the last `N` days. |
| `--reset-stats` | | `false` | Clear the local token-savings history ledger and exit. |

### Token-Savings Tracking (Local & Privacy-Safe)

Every completed shrink run (from both CLI and MCP) appends a compact metadata entry to a local JSONL ledger in your OS user data/state folder (`%LOCALAPPDATA%\bug-bonsai\history.jsonl` on Windows, `~/Library/Application Support/bug-bonsai/history.jsonl` on macOS, or `~/.local/state/bug-bonsai/history.jsonl` on Linux).

- **Estimated tokens only:** Uses a deterministic **4 chars/token** estimate (`ceil(len / 4)`) — no dollar/cost estimates.
- **Privacy-safe:** Stores only timestamp, source (`cli`/`mcp`), file extension, strategy, byte/line/token counts, oracle runs, and elapsed time. **Never** stores file contents, file paths, commands, or error outputs.
- **Non-intrusive:** Writes are best-effort and never create files inside your repo.

```bash
bug-bonsai --stats                  # Rich summary table (all time)
bug-bonsai --stats --since-days 7   # Filter to the last 7 days
bug-bonsai --stats --json           # Machine-readable JSON output
bug-bonsai --reset-stats            # Clear local history
```

Environment variables:
- `BUG_BONSAI_STATS_PATH` — override the ledger file path
- `BUG_BONSAI_NO_STATS=1` — disable tracking completely

## Supported Extensions (Auto-Selection)

| Extensions | Strategy / Mode | Notes |
| :--- | :--- | :--- |
| `.json`, `.ipynb`, `.har` | `hdd_json` / `json` | Tree HDD with `W_ProbDD` inner minimizer; strips non-JSON preambles (e.g., MCP `Note:` headers) if the JSON alone still fails |
| `.yaml`, `.yml` | `hdd_yaml` / `yaml` | Parses with PyYAML and reuses `hdd_json` |
| `.toml` | `hdd_toml` / `toml` | Parses with `tomllib`/`tomli`, validates serialized TOML |
| `.csv`, `.tsv` | `hdd_csv` / `csv` or `tsv` | Shrinks data rows (preserving header), optional row 0, then columns |
| `.html`, `.htm` | `hdd_html` / `html` | Stdlib `html.parser` DOM HDD (prune → recurse → hoist → attrs; skips raw-text tags) |
| `.xml`, `.svg` | `hdd_xml` / `xml` | Stdlib `ElementTree` HDD (prune → recurse → hoist → attrs), default namespace preservation |
| `.py`, `.pyi` | `python_ast` / `ast` | Stdlib `ast` block/handler shrinking with `W_ProbDD`, syntax-validated every step |
| `.js`, `.jsx`, `.ts`, `.tsx`, `.lua`, `.luau`, `.go`, `.rs`, `.c`, `.cpp`, `.java`, `.cs`, `.rb`, `.php`, `.sh`, `.sql`, `.kt`, `.swift` | `tree_sitter` / `<lang>` | Optional (`pip install -e ".[treesitter]"`). Generic syntax-checked CST HDD + `W_ProbDD` (includes SQL CTE/projection hints); falls back to `probdd/lines` if unavailable |
| Everything else (`.log`, `.txt`, etc.) | `ddmin` / `lines` | Classic flat `ddmin` (or `--algo probdd` for weighted `W_ProbDD`) |

If a specialized parser fails (e.g., malformed JSON or Python `SyntaxError`), `runner.py` automatically falls back to `probdd/lines` and records `metadata.fallback_reason`.

## Safety & Code-File Guarantees

- **Original files are read-only:** `input_path` is never modified or deleted. Candidates run only via `stdin` or ephemeral temp files cleaned up in `finally:`.
- **No stray files in your repo:** Oversized fallback outputs are written only under `<OS temp>/bug_bonsai/`. Explicit writes happen only with `--output`, which refuses to overwrite `input_path`.
- **Progressive fallback (never blocks debugging):** If shrinking stops early (`MaxRunsExceeded`), reduces `<10%` of tokens, or exceeds `max_return_chars`, the response includes the error output/tail (or a temp file path) so work can continue immediately.
- **Traceback pinning for Python:** When `signature` is omitted on a Python traceback, `extract_signature_spec()` pins both the **deepest frame's function name** and the **exception line** (using `(?=\s|$)` so `<module>` works and shifting line numbers don't break matching).
- **Code-file warning (`CODE_STRATEGIES`):** Executable code strategies (`python_ast`, `tree_sitter`, and any future code reducers added to `CODE_STRATEGIES`) emit `metadata.code_file_warning` reminding callers that deleting guards/setup can cause the same error on another path.

## Benchmarks

Run all fixtures with extension-based auto-selection, or compare every applicable algorithm side by side:

```bash
python benchmarks/run_bench.py
python benchmarks/run_bench.py --case webhook --algo all
python benchmarks/run_bench.py --case buggy_script --algo all
```

### At a Glance

Measured on **Windows, Python 3.10.11, `max_runs=200`** using the best strategy per fixture:

| Fixture | Best Strategy | Bytes (Before → After) | Lines | Tokens | Byte Reduction | Runs | Time |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `webhook.json` | `hdd_json/json` | 2,281 → **28** | 92 → **1** | 571 → **7** | **98.8%** | 17 | 1.378s |
| `server_log.txt` | `ddmin/lines` | 2,763 → **95** | 40 → **1** | 691 → **24** | **96.6%** | 10 | 0.628s |
| `workflow.txt` | `probdd/lines` | 546 → **34** | 26 → **2** | 137 → **9** | **93.8%** | 15 | 0.948s |
| `page.html` | `hdd_html/html` | 795 → **79** | 31 → **3** | 199 → **20** | **90.1%** | 17 | 1.087s |
| `buggy_script.py` | `python_ast/ast` | 1,466 → **227** | 62 → **8** | 367 → **57** | **84.5%** | 97 | 10.459s |

> **Column key:** **Runs** = uncached subprocess oracle calls (`*` = stopped early at `max_runs=200`). **Cache** = SHA-256 cache hits skipped. **Unresolved** = candidates that failed to parse or hit a different error.

### Detailed Comparisons

<details>
<summary><b><code>webhook.json</code></b> — 92 lines, 2,281 B, ~571 tok → <code>{"orders": [{"tax": -0.02}]}</code></summary>

| Strategy | Bytes | Lines | Tokens | Runs | Cache | Unresolved | Elapsed |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `ddmin/lines` | 378 (83.4%) | 22 (76.1%) | 95 (83.4%) | 200* | 266 | 173 | 15.729s |
| `probdd/lines` | 380 (83.3%) | 27 (70.7%) | 95 (83.4%) | 131 | 35 | 99 | 10.586s |
| **`hdd_json/json`** | **28 (98.8%)** | **1 (98.9%)** | **7 (98.8%)** | **17** | 14 | **0** | **1.378s** |

</details>

<details>
<summary><b><code>page.html</code></b> — 31 lines, 795 B, ~199 tok → <code>&lt;html&gt;&lt;script&gt;...&lt;/script&gt;&lt;/html&gt;</code></summary>

| Strategy | Bytes | Lines | Tokens | Runs | Cache | Unresolved | Elapsed |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `ddmin/lines` | 85 (89.3%) | 3 (90.3%) | 22 (88.9%) | 52 | 39 | 35 | 3.411s |
| `probdd/lines` | 85 (89.3%) | 3 (90.3%) | 22 (88.9%) | 27 | 8 | 12 | 1.757s |
| **`hdd_html/html`** | **79 (90.1%)** | **3 (90.3%)** | **20 (90.0%)** | **17** | 12 | **3** | **1.087s** |

</details>

<details>
<summary><b><code>buggy_script.py</code></b> — 62 lines, 1,466 B, ~367 tok → 8-line minimal repro</summary>

| Strategy | Bytes | Lines | Tokens | Runs | Cache | Unresolved | Elapsed |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `ddmin/lines` | 577 (60.6%) | 20 (67.7%) | 145 (60.5%) | 200* | 316 | 157 | 19.149s |
| `probdd/lines` | 725 (50.5%) | 23 (62.9%) | 182 (50.4%) | 105 | 60 | 79 | 10.553s |
| **`python_ast/ast`** | **227 (84.5%)** | **8 (87.1%)** | **57 (84.5%)** | **97** | 57 | **64** | **10.459s** |

</details>

<details>
<summary><b><code>server_log.txt</code></b> — 40 lines, 2,763 B, ~691 tok → 1 failing log line</summary>

| Strategy | Bytes | Lines | Tokens | Runs | Cache | Unresolved | Elapsed |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **`ddmin/lines`** | **95 (96.6%)** | **1 (97.5%)** | **24 (96.5%)** | **10** | 0 | **0** | **0.628s** |
| `probdd/lines` | 95 (96.6%) | 1 (97.5%) | 24 (96.5%) | 12 | 1 | 0 | 0.770s |

</details>

<details>
<summary><b><code>workflow.txt</code></b> — 26 lines, 546 B, ~137 tok → 2 interacting lines</summary>

| Strategy | Bytes | Lines | Tokens | Runs | Cache | Unresolved | Elapsed |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `ddmin/lines` | 34 (93.8%) | 2 (92.3%) | 9 (93.4%) | 30 | 19 | 0 | 1.880s |
| **`probdd/lines`** | **34 (93.8%)** | **2 (92.3%)** | **9 (93.4%)** | **15** | 1 | **0** | **0.948s** |

</details>

### Multi-Language & Real-World Validation

Measured on **Windows, Python 3.10.11** (including live Roblox Studio MCP exports and optional `bug-bonsai[treesitter]` grammars, all outputs syntax-valid):

| Input | Strategy / Mode | Bytes (Before → After) | Reduction | Runs | Time |
| :--- | :--- | ---: | ---: | ---: | ---: |
| Truncated MCP JSON (`Note:` header) | `hdd_json/json` | 22,317 → **30** | **99.9%** | 35 | 2.44s |
| Roblox hierarchy XML (74 scripts) | `hdd_xml/xml` | 15,892 → **67** | **99.6%** | 30 | 2.52s |
| Roblox `DefinitionValidator.luau` | `tree_sitter/luau` | 2,329 → **213** | **90.8%** | 17 | 1.21s |
| Multi-CTE `analytics.sql` | `tree_sitter/sql` | 568 → **53** | **90.7%** | 7 | — |
| `damage.rs` (Rust) | `tree_sitter/rust` | 393 → **90** | **77.1%** | 23 | 2.51s |
| `match.go` (Go) | `tree_sitter/go` | 338 → **80** | **76.3%** | 23 | 2.66s |
| `fighters.ts` (TypeScript) | `tree_sitter/typescript` | 709 → **220** | **69.0%** | 21 | 2.85s |
| `billing_bug.js` *(real Node.js)* | `tree_sitter/javascript` | 806 → **392** | **51.4%** | 140 | 9.43s |
| `arena.c` (C) | `tree_sitter/c` | 361 → **189** | **47.6%** | 18 | 2.18s |

## Algorithms & Research

`bug-bonsai` combines classic and modern deterministic delta-debugging algorithms from software engineering research (with zero LLM calls during shrinking):

- **Classic `ddmin`** (`src/bug_bonsai/algorithms/ddmin.py`) — Partitions a sequence into balanced chunks and iteratively tests subsets and complements to isolate a 1-minimal failing input.
  - A. Zeller and R. Hildebrandt, *"Simplifying and Isolating Failure-Inducing Input,"* IEEE Transactions on Software Engineering (TSE), 2002. ([DOI: 10.1109/32.988498](https://doi.org/10.1109/32.988498))
- **ProbDD & Weighted ProbDD (`W_ProbDD`)** (`src/bug_bonsai/algorithms/probdd.py`) — Replaces fixed chunking with a per-element probability model that picks deletion batches maximizing expected reduction. With element weights (`W_ProbDD`), larger nodes/lines are prioritized for greater byte/token reduction per oracle call.
  - G. Wang, R. Shen, J. Chen, Y. Xiong, and L. Zhang, *"Probabilistic Delta Debugging,"* ESEC/FSE 2021. ([DOI: 10.1145/3468264.3468625](https://doi.org/10.1145/3468264.3468625))
  - X. Zhou, Z. Xu, M. Zhang, Y. Tian, and C. Sun, *"WDD: Weighted Delta Debugging,"* ICSE 2025. ([arXiv:2411.19410](https://arxiv.org/abs/2411.19410))
- **Hierarchical Delta Debugging (HDD)** (`hdd_json.py`, `hdd_html.py`, `formats.py`) — Walks structured trees (JSON/YAML/TOML, HTML/DOM, XML/SVG, CSV/TSV) level by level so candidates stay syntactically valid and avoid wasting oracle calls on broken syntax.
  - G. Misherghi and Z. Su, *"HDD: Hierarchical Delta Debugging,"* ICSE 2006. ([DOI: 10.1145/1134285.1134307](https://doi.org/10.1145/1134285.1134307))
- **AST-Level Probabilistic Shrinking (`python_ast.py`)** — Applies hierarchical block and handler reduction over Python's stdlib `ast` using `W_ProbDD` as the inner minimizer, validating syntax at every step. Inspired by tree-based probabilistic delta debugging:
  - G. Wang, Y. Wu, Q. Zhu, Y. Xiong, X. Zhang, and L. Zhang, *"A Probabilistic Delta Debugging Approach for Abstract Syntax Trees,"* ISSRE 2023. ([DOI: 10.1109/ISSRE59848.2023.00060](https://doi.org/10.1109/ISSRE59848.2023.00060))

## Tests

```bash
pytest -v
```

Currently **92 unit tests** covering `ddmin`, `probdd` / `W_ProbDD`, `hdd_json`, `hdd_html`, `python_ast`, `tree_sitter`, format adapters (`yaml`, `toml`, `csv`/`tsv`, `xml`/`svg`), `Oracle`, `history`, `runner`, `cli`, and `server`.

## Repository Layout

```text
├── LICENSE                         # MIT License
├── pyproject.toml
├── README.md
├── src/
│   └── bug_bonsai/
│       ├── __init__.py
│       ├── models.py               # Outcome enum, ShrinkStats, ShrinkResult
│       ├── oracle.py               # Subprocess runner, timeout guard, regex/substring matcher, SHA-256 cache
│       ├── token_stats.py          # Byte, line, and token counting (tiktoken + heuristic fallback)
│       ├── history.py              # Privacy-safe local token-savings ledger (4 chars/token)
│       ├── runner.py               # Safe shared orchestration, traceback pinning, progressive fallback
│       ├── algorithms/
│       │   ├── __init__.py         # EXTENSION_STRATEGIES and detect_strategy()
│       │   ├── ddmin.py            # Classic flat ddmin
│       │   ├── probdd.py           # ProbDD and weighted W_ProbDD (ICSE 2025)
│       │   ├── hdd_json.py         # Hierarchical Delta Debugging for JSON (W_ProbDD inner)
│       │   ├── hdd_html.py         # DOM/HTML HDD with hoisting and attribute pruning
│       │   ├── python_ast.py       # Python AST/block-level reducer (W_ProbDD inner)
│       │   ├── tree_sitter_ast.py  # Optional multi-language Tree-sitter reducer (15+ langs)
│       │   └── formats.py          # YAML, TOML, CSV/TSV, and XML/SVG adapters
│       ├── cli.py                  # Typer CLI entry point (`bug-bonsai`, `--stats`, `--reset-stats`)
│       └── server.py               # FastMCP server exposing `prune_repro` and `token_savings`
├── benchmarks/
│   ├── fixtures/                   # server_log.txt, workflow.txt, page.html, webhook.json, buggy_script.py
│   └── run_bench.py                # Generalized runner & algorithm comparison tool
└── tests/                          # 92 pytest tests
```
