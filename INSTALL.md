# Installing `bug-bonsai` (Agent Setup Guide)

Follow these steps to install and register the `bug-bonsai` MCP server (`prune_repro` and `token_savings`) for the user's current MCP client.

## Safety Rules

- **Never delete or overwrite** existing entries in the user's MCP config file — merge `"bug-bonsai"` into `"mcpServers"`.
- **Ask before editing** if the config file already contains a `"bug-bonsai"` entry or unusual formatting.
- **Do not run** destructive git commands or modify files outside the MCP config and optional `AGENTS.md` / `.cursorrules`.

## 1. Choose an Installation Method

### Option A — `uvx` (Preferred, no clone or venv needed)

Check if `uvx` is available (`uvx --version`).

Standard install:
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

With optional Tree-sitter multi-language AST support (JS/TS, Lua/Luau, Go, Rust, C/C++, Java, C#, Ruby, PHP, Bash, SQL, Kotlin, Swift):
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

### Option B — `pip` (if `uvx` is not installed)

Requires **Python 3.10+**.

```bash
pip install bug-bonsai
# Optional extras:
# pip install "bug-bonsai[treesitter]"
# pip install "bug-bonsai[tokens]"
```

Register using:
```json
{
  "mcpServers": {
    "bug-bonsai": {
      "command": "bug-bonsai-mcp",
      "args": []
    }
  }
}
```

### Option C — Clone from Source

```bash
git clone https://github.com/adamKahloun/Bug-Bonsai.git
cd Bug-Bonsai
python -m venv .venv
```

Activate and install:
- **Windows (PowerShell):** `.venv\Scripts\Activate.ps1 && pip install -e .`
- **macOS / Linux:** `source .venv/bin/activate && pip install -e .`

Register using the **absolute path** to the venv's Python executable:
- **Windows:**
  ```json
  {
    "mcpServers": {
      "bug-bonsai": {
        "command": "C:\\path\\to\\Bug-Bonsai\\.venv\\Scripts\\python.exe",
        "args": ["-m", "bug_bonsai.server"]
      }
    }
  }
  ```
- **macOS / Linux:**
  ```json
  {
    "mcpServers": {
      "bug-bonsai": {
        "command": "/path/to/Bug-Bonsai/.venv/bin/python",
        "args": ["-m", "bug_bonsai.server"]
      }
    }
  }
  ```

## 2. MCP Config File Locations

- **Antigravity:** `~/.gemini/config/mcp_config.json` (Windows: `C:\Users\<USERNAME>\.gemini\config\mcp_config.json`) — or open via **Settings → MCP Servers → Open MCP Config**.
- **Cursor:** `~/.cursor/mcp.json` (or `.cursor/mcp.json` in a project).
- **Claude Desktop:** `%APPDATA%\Claude\claude_desktop_config.json` (Windows) / `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS).
- **Codex / Claude Code:** use the client's MCP add command or config file.

## 3. Reload & Verify

1. Tell the user to **Refresh / Restart** MCP servers in their client if needed.
2. Confirm both tools are available:
   - **`prune_repro`** — minimizes a bloated failing file without modifying it.
   - **`token_savings`** — reports cumulative estimated tokens saved (4 chars/token, read-only).
3. Run `token_savings` once as a quick smoke test (it should return a JSON object with `total_runs` and `history_path`).

## 4. Optional Agent Rule

Offer to add this rule to the user's `AGENTS.md` or `.cursorrules`:

> When a failure involves a large input, fixture, or script file, call `prune_repro` with the file path and reproducing command instead of reading the entire file into context. Always double-check `metadata.code_file_warning` results against the untouched original file.
