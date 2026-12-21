---
name: gemini-sandbox-bridge
description: Run commands on the host environment via the local gemini-sandbox-bridge daemon. Use when a sandboxed command needs host credentials, system Keychain/certificates, SSH keys, or host-side CLI agents such as claude or codex.
allowed-tools: client
---

# Gemini Sandbox Bridge

> Setup: Replace `<BRIDGE_DIR>` with the real absolute path to `gemini-sandbox-bridge` (never `~` or `$HOME`), then **delete this line before saving the Skill**.

Run commands on the host synchronously via `client:run_command` with `RequiresNetworkAccess: false`:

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

- Commands run via the host shell with no `stdin` (non-interactive); escape nested quotes carefully.
- Avoid concurrent writes to the same Git repo or build directory (e.g., Cargo `target/`).
- Never kill or restart `daemon.py` unless explicitly requested.
