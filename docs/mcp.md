# Coding-Agent Board & MCP Server

Lumi integrates both ways with **Codex CLI** and **Claude Code**:

1. **Lumi → coding agents:** When you say *"build me a..."*, Lumi hands the job to Codex or Claude Code inside `%USERPROFILE%\Lumi Projects\<project>` (with workspace-scoped permissions) and opens the finished preview in its browser.
2. **Coding agents → Lumi:** Opt-in lifecycle hooks feed Lumi's live coding-agent board, and Lumi's stdio MCP server lets Codex or Claude Code hand browser tasks, notifications, or day-note searches back to Lumi.

## Local dev bridge (loopback API)

When enabled in Lumi, the local HTTP bridge (`lumi/api.py`) binds strictly to `127.0.0.1` (default port `47390`, stepping up if busy) and writes a random token to `%APPDATA%\Lumi\api.json` and `%APPDATA%\Lumi\api-header.txt`.

Every request must carry the `X-Lumi-Token` header. Treat that token as a local secret — any local process holding it can call the bridge routes and enqueue browser tasks.

## Live coding-agent board (hooks)

Connect Claude Code or Codex hooks from Lumi's tray/settings so Lumi tracks whether sessions are `working`, `blocked` (waiting for your approval), `done`, or `idle`, and optionally speaks alerts when a session finishes or needs you.

Hook installation (`lumi/agents.py`) is **opt-in and reversible**:
- **Claude Code:** Updates `~/.claude/settings.json` with async `curl.exe` hooks pointing at `http://127.0.0.1:<port>/hook/claude` (`--noproxy "*"`), backing up the previous file (`*.lumi-<timestamp>.bak`) before writing.
- **Codex CLI:** Appends a SHA-256-marked `# Lumi notify` block to `~/.codex/config.toml` pointing at `http://127.0.0.1:<port>/hook/codex`. Lumi refuses to overwrite an existing non-Lumi `notify` setting or a hand-edited Lumi block.

## MCP server

Lumi exposes a stdio Model Context Protocol server (`lumi/mcp.py`) that proxies to the running Lumi app over the loopback bridge.

### Starting the MCP server

- **Installed / packaged build:**
  ```powershell
  Lumi.exe --mcp
  ```
- **From source:**
  ```powershell
  .\.venv\Scripts\python.exe start.py --mcp
  # or:
  .\.venv\Scripts\python.exe -m lumi.mcp
  ```

### Registering with Claude Code

```powershell
claude mcp add --scope user lumi -- C:\path\to\Lumi.exe --mcp
```

*(Running from source? Use the tray menu commands instead of writing this by hand. They register an isolated `python -I` command pinned to your checkout, so a stray module in the current folder can't be loaded.)*

### Registering with Codex CLI

Lumi can install or remove the `[mcp_servers.lumi]` block in `~/.codex/config.toml` automatically, or you can add it manually:

```toml
[mcp_servers.lumi]
command = "C:\\path\\to\\Lumi.exe"
args = ["--mcp"]
```

*(From source, use the tray menu's Codex option. It writes the isolated command for you.)*

### Available MCP tools

| Tool | Description |
|---|---|
| `lumi_status` | Get Lumi's current status. |
| `lumi_agents` | List coding sessions from the live board. |
| `lumi_recall` | Search Lumi's past day notes (`query`). |
| `lumi_screen` | Get the foreground app name and window title. |
| `lumi_browser_task` | Start a task in Lumi's own browser (`prompt`, optional `wait_seconds` 0–120, default 30). |
| `lumi_task_status` | Check the status or final result of a browser task by `id`. |
| `lumi_notify` | Show a notification (`message`, optional `speak: true/false`). |

All tool results — including window titles, session text, and browser output — are treated as untrusted data. `lumi_browser_task` runs strictly in Lumi's own isolated browser, never Whole screen mode.
