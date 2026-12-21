---
name: gemini-sandbox-bridge
description: Run commands on the host macOS/Linux environment via the local gemini-sandbox-bridge daemon. Use when a sandboxed command needs host credentials, macOS Keychain (e.g. gh failing with x509 OSStatus -26276), SSH keys, or host-side CLI agents such as claude or codex.
allowed-tools: client
---

# Gemini Sandbox Bridge

> Setup: `<BRIDGE_DIR>` should be replaced with the real absolute path to your local `gemini-sandbox-bridge` folder (e.g. `/Users/<name>/Projects/gemini-sandbox-bridge`). **Never use `~` or `$HOME`** — inside `client:run_command`, `$HOME` is the sandboxed agent home, not the user's macOS home directory. If `<BRIDGE_DIR>` is still a placeholder, locate the `gemini-sandbox-bridge` folder once via `client:find_folders` / `client:connect_folders` and use its real absolute path.

Run commands on the host environment synchronously via `client:run_command` with `RequiresNetworkAccess: false`:

```bash
python3 <BRIDGE_DIR>/run.py --cwd <working_dir> [--timeout <seconds>] "<command>"
```

- Default timeout is `180`s (exits `124` on timeout; exits `130` if interrupted).
- If `daemon.py` is not running (or the folder was renamed without restarting), `run.py` fails fast within `3`s with exit code `124`. Ask the user to start/restart it in an external terminal:
  ```bash
  python3 <BRIDGE_DIR>/daemon.py
  ```

## Parallel Execution

- Issuing multiple separate `client:run_command` tool calls runs them sequentially on the client side.
- To execute host commands concurrently through `daemon.py`, launch multiple `run.py` processes inside a **single** `client:run_command` (e.g., shell background `&` + `wait`, `xargs -P`, or Python `ThreadPoolExecutor`).

## Constraints

- Commands run via the host login shell (`/bin/zsh -lc` on macOS) with no `stdin` (non-interactive); escape nested quotes carefully.
- Avoid concurrent writes to the same Git repo or build directory (e.g., Cargo `target/`).
- Never kill or restart `daemon.py` unless explicitly requested.
