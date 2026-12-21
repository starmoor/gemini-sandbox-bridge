#!/usr/bin/env python3
"""Synchronous event-driven client for submitting a command to gemini-sandbox-bridge."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parent
INBOX = ROOT / "inbox"
OUTBOX = ROOT / "outbox"
TMP = ROOT / "tmp"
IS_WINDOWS = os.name == "nt"
DAEMON_CLAIM_TIMEOUT = 3.0
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def detect_zh() -> bool:
    override = os.environ.get("AGENT_BRIDGE_LANG", "").strip().lower()
    if override.startswith("zh"):
        return True
    if override.startswith("en"):
        return False
    for key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = os.environ.get(key, "").strip().lower()
        if val.startswith("zh"):
            return True
        if val.startswith("en"):
            return False
    if sys.platform == "darwin":
        try:
            r = subprocess.run(
                ["defaults", "read", "-g", "AppleLanguages"],
                capture_output=True,
                text=True,
                timeout=1.0,
            )
            if r.returncode == 0:
                for line in r.stdout.splitlines():
                    s = line.strip().strip('",')
                    if s and s not in ("(", ")"):
                        return s.lower().startswith("zh")
        except Exception:
            pass
    elif IS_WINDOWS:
        try:
            import ctypes

            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()  # type: ignore[attr-defined]
            return (lang_id & 0xFF) == 0x04
        except Exception:
            pass
    return False


def msg(zh: str, en: str) -> str:
    return zh if detect_zh() else en


def clean_output(text: str, max_chars: int, task_id: str, stream_name: str) -> str:
    cleaned = _ANSI_RE.sub("", text)
    if max_chars > 0 and len(cleaned) > max_chars:
        full_log = TMP / f"{task_id}.{stream_name}.log"
        try:
            full_log.write_text(cleaned, encoding="utf-8")
            log_ref = f" full={full_log}"
        except OSError:
            log_ref = ""
        head = max_chars // 3
        tail = max_chars - head
        omitted = len(cleaned) - head - tail
        cleaned = f"{cleaned[:head]}\n...[omitted {omitted} chars;{log_ref}]...\n{cleaned[-tail:]}"
    return cleaned


def read_result(out_path: Path) -> dict | None:
    if not out_path.exists():
        return None
    try:
        return json.loads(out_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, FileNotFoundError, OSError, UnicodeDecodeError):
        return None


def wait_for_result(
    req_path: Path, out_path: Path, claim_deadline: float, deadline: float
) -> tuple[dict | None, str]:
    """Wait for OUTBOX result. Returns (result, failure_reason)."""
    if not hasattr(select, "kqueue"):
        while True:
            res = read_result(out_path)
            if res is not None:
                return res, ""
            now = time.monotonic()
            if now >= claim_deadline and req_path.exists():
                return None, "unclaimed"
            if now >= deadline:
                return None, "timeout"
            time.sleep(0.05)

    kq = select.kqueue()
    dir_fd = os.open(OUTBOX, os.O_RDONLY)
    try:
        ev = select.kevent(
            dir_fd,
            filter=select.KQ_FILTER_VNODE,
            flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
            fflags=select.KQ_NOTE_WRITE | select.KQ_NOTE_RENAME,
        )
        kq.control([ev], 0, 0)
        while True:
            res = read_result(out_path)
            if res is not None:
                return res, ""
            now = time.monotonic()
            if now >= claim_deadline and req_path.exists():
                return None, "unclaimed"
            remaining = deadline - now
            if remaining <= 0:
                return None, "timeout"
            wait_sec = min(remaining, 1.0)
            if req_path.exists():
                wait_sec = min(wait_sec, max(0.05, claim_deadline - now))
            try:
                kq.control(None, 1, wait_sec)
            except InterruptedError:
                continue
    finally:
        os.close(dir_fd)
        kq.close()


def _handle_sigterm(signum: int, _frame: object) -> None:
    raise KeyboardInterrupt(f"terminated by signal {signum}")


def main() -> int:
    if IS_WINDOWS:
        for stream in (sys.stdout, sys.stderr):
            reconf = getattr(stream, "reconfigure", None)
            if reconf:
                try:
                    reconf(encoding="utf-8", errors="replace")
                except Exception:
                    pass

    parser = argparse.ArgumentParser(description="Run a command via gemini-sandbox-bridge daemon.")
    parser.add_argument("--cwd", default=os.getcwd(), help="Working directory on host")
    parser.add_argument("--timeout", type=float, default=180.0, help="Command timeout in seconds")
    parser.add_argument(
        "--max-chars",
        type=int,
        default=int(os.environ.get("AGENT_BRIDGE_MAX_CHARS", "0")),
        help="Truncate stdout/stderr beyond N chars (saving full log to tmp/; 0=unlimited)",
    )
    parser.add_argument("--raw", action="store_true", help="Keep raw stdout/stderr without ANSI stripping or truncation")
    parser.add_argument("cmd", help="Shell command to execute on host")
    args = parser.parse_args()

    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_sigterm)

    for d in (INBOX, OUTBOX, TMP):
        d.mkdir(parents=True, exist_ok=True)

    task_id = f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}"
    payload = {
        "id": task_id,
        "cmd": args.cmd,
        "cwd": args.cwd,
        "timeout": args.timeout,
    }
    tmp_path = TMP / f"{task_id}.req.tmp"
    req_path = INBOX / f"{task_id}.json"
    out_path = OUTBOX / f"{task_id}.json"

    res: dict | None = None
    reason = ""
    try:
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_path, req_path)

        now = time.monotonic()
        res, reason = wait_for_result(
            req_path,
            out_path,
            claim_deadline=now + DAEMON_CLAIM_TIMEOUT,
            deadline=now + args.timeout + 10.0,
        )
    except KeyboardInterrupt:
        tmp_path.unlink(missing_ok=True)
        req_path.unlink(missing_ok=True)
        out_path.unlink(missing_ok=True)
        sys.stderr.write(msg("gemini-sandbox-bridge: 已中断\n", "gemini-sandbox-bridge: interrupted\n"))
        return 130

    if res is not None:
        out_path.unlink(missing_ok=True)
        out_text = res.get("stdout") or ""
        err_text = res.get("stderr") or ""
        if not args.raw:
            out_text = clean_output(out_text, args.max_chars, task_id, "stdout")
            err_text = clean_output(err_text, args.max_chars, task_id, "stderr")
        if out_text:
            sys.stdout.write(out_text)
            sys.stdout.flush()
        if err_text:
            sys.stderr.write(err_text)
            sys.stderr.flush()
        return int(res.get("exit_code", 1))

    req_path.unlink(missing_ok=True)
    py_cmd = "python" if IS_WINDOWS else "python3"
    if reason == "unclaimed":
        sys.stderr.write(
            msg(
                f"gemini-sandbox-bridge: 守护进程 {DAEMON_CLAIM_TIMEOUT:g}s 未接单，请启动/重启：{py_cmd} {ROOT / 'daemon.py'}\n",
                f"gemini-sandbox-bridge: daemon unclaimed ({DAEMON_CLAIM_TIMEOUT:g}s); start/restart: {py_cmd} {ROOT / 'daemon.py'}\n",
            )
        )
    else:
        sys.stderr.write(
            msg(
                f"gemini-sandbox-bridge: 超时（>{args.timeout:g}s）\n",
                f"gemini-sandbox-bridge: timeout (>{args.timeout:g}s)\n",
            )
        )
    return 124


if __name__ == "__main__":
    raise SystemExit(main())
