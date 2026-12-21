---
name: gemini-sandbox-bridge
description: Run commands on the host environment via the local gemini-sandbox-bridge daemon. Use when a task needs host-side CLI tools, host configuration files such as ~/.agents/AGENTS.md, host credentials, system Keychain/certificates, SSH keys, or host-side CLI agents such as claude or codex.
allowed-tools: client
---

# Gemini Sandbox Bridge

> Setup: Replace `<BRIDGE_DIR>` with the real absolute path to `gemini-sandbox-bridge` (never `~` or `$HOME`), then **delete this line before saving the Skill**.

Run commands on the host synchronously via `client:run_command` with `RequiresNetworkAccess: false`:

```bash
python3 <BRIDGE_DIR>/run.py --cwd <working_dir> [--timeout <seconds>] "<command>"
```

- Default timeout `180`s (`124`=timeout, `130`=interrupted). If `daemon.py` isn't running, `run.py` fails in `3`s (`124`); ask the user to run `python3 <BRIDGE_DIR>/daemon.py` in an external terminal.
- If accessing `<BRIDGE_DIR>/run.py` fails with a permission error, ask the user to connect `<BRIDGE_DIR>` (or its parent directory) rather than re-cloning.
- If `<BRIDGE_DIR>/run.py` is missing, don't retry the missing path: fall back to normal `client:run_command` if host access isn't needed, else ask the user for this device's path or where to `git clone https://github.com/starmoor/gemini-sandbox-bridge.git` (never use `~` or `$HOME`).

## Parallel Execution

- Issuing multiple separate `client:run_command` tool calls runs them sequentially on the client side.
- To execute host commands concurrently through `daemon.py`, launch multiple `run.py` processes inside a **single** `client:run_command`.

## Constraints

- Commands run via the host shell with no `stdin` (non-interactive); escape nested quotes carefully.
- Avoid concurrent writes to the same Git repo or build directory.
- Never kill or restart `daemon.py` unless explicitly requested.
