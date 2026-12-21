#!/usr/bin/env python3
"""High-speed, event-driven file-queue executor daemon running outside the sandbox."""

from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import py_compile
import select
import signal
import subprocess
import sys
import threading
import time

SCRIPT_PATH = Path(__file__).resolve()
ROOT = SCRIPT_PATH.parent
INBOX = ROOT / "inbox"
OUTBOX = ROOT / "outbox"
TMP = ROOT / "tmp"
IS_WINDOWS = os.name == "nt"
WAIT_TIMEOUT_SEC = 30.0
FALLBACK_POLL_SEC = 0.05
DEFAULT_TIMEOUT = 180
OUTBOX_TTL_SEC = 3600.0
CLEANUP_INTERVAL_SEC = 300.0
MAX_WORKERS = max(
    1,
    int(os.environ.get("AGENT_BRIDGE_MAX_WORKERS", min(16, max(4, os.cpu_count() or 4)))),
)
DEFAULT_SHELL = os.environ.get("AGENT_BRIDGE_SHELL") or (
    os.environ.get("COMSPEC", "cmd.exe")
    if IS_WINDOWS
    else ("/bin/zsh" if Path("/bin/zsh").exists() else os.environ.get("SHELL", "/bin/sh"))
)
MAX_OUTPUT_BYTES = max(
    1024,
    int(os.environ.get("AGENT_BRIDGE_MAX_OUTPUT_BYTES", str(10 * 1024 * 1024))),
)
CMD_PREVIEW_LEN = 120

_log_lock = threading.Lock()
_in_flight_lock = threading.Lock()
_stop_event = threading.Event()
_wake_w_fd: int | None = None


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
                timeout=1.5,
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


IS_ZH = detect_zh()


def _enable_windows_ansi() -> bool:
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        pass
    return False


def _use_color(stream: object) -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR") in ("1", "true", "yes"):
        return True
    if os.environ.get("TERM") == "dumb":
        return False
    isatty = getattr(stream, "isatty", None)
    if not (isatty and isatty()):
        return False
    if IS_WINDOWS:
        return _enable_windows_ansi()
    return True


USE_COLOR = _use_color(sys.stdout)
_RESET = "\033[0m"
_DIM = "\033[90m"
_LEVEL_COLORS = {
    "ready": "\033[1;32m",
    "start": "\033[36m",
    "ok": "\033[32m",
    "fail": "\033[31m",
    "warn": "\033[1;33m",
    "error": "\033[1;31m",
    "update": "\033[1;36m",
    "reload": "\033[1;35m",
    "info": "\033[90m",
}


def paint(text: str, code: str) -> str:
    return f"{code}{text}{_RESET}" if USE_COLOR and code else text


def msg(zh: str, en: str) -> str:
    return zh if IS_ZH else en


def log(tag_zh: str, tag_en: str, body: str, level: str = "info") -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    tag = f"{tag_zh} " if IS_ZH else f"{tag_en:<6}"
    ts_part = paint(f"[{ts}]", _DIM)
    tag_part = paint(tag, _LEVEL_COLORS.get(level, ""))
    with _log_lock:
        print(f"{ts_part} {tag_part} {body}", flush=True)


def preview_cmd(cmd: object) -> str:
    text = " ".join(str(x) for x in cmd) if isinstance(cmd, list) else str(cmd)
    text = " ".join(text.split())
    if len(text) > CMD_PREVIEW_LEN:
        return text[:CMD_PREVIEW_LEN] + "..."
    return text


def build_host_env() -> dict[str, str]:
    env = os.environ.copy()
    env.pop("FORCE_COLOR", None)
    env.setdefault("NO_COLOR", "1")
    env.setdefault("CLICOLOR", "0")
    if IS_WINDOWS:
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
    home = Path.home()
    extra_dirs = [
        str(home / ".cargo" / "bin"),
        str(home / ".local" / "bin"),
    ]
    if not IS_WINDOWS:
        extra_dirs = ["/opt/homebrew/bin", "/usr/local/bin", *extra_dirs]
    default_path = "" if IS_WINDOWS else "/usr/bin:/bin:/usr/sbin:/sbin"
    current_parts = [p for p in env.get("PATH", default_path).split(os.pathsep) if p]
    prefix = [d for d in extra_dirs if d not in current_parts and Path(d).is_dir()]
    if prefix:
        env["PATH"] = os.pathsep.join(prefix + current_parts)
    return env


def write_json_atomic(target: Path, payload: dict) -> None:
    tmp_path = TMP / f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def read_capped_file(path: Path, max_bytes: int) -> str:
    """Read a temp output file with bounded memory (head + tail if larger than max_bytes)."""
    try:
        size = path.stat().st_size
    except OSError:
        return ""
    if size <= max_bytes:
        try:
            return path.read_bytes().decode("utf-8", errors="replace")
        except OSError:
            return ""
    head_bytes = max_bytes // 3
    tail_bytes = max_bytes - head_bytes
    omitted = size - head_bytes - tail_bytes
    try:
        with path.open("rb") as f:
            head = f.read(head_bytes).decode("utf-8", errors="replace")
            f.seek(size - tail_bytes)
            tail = f.read(tail_bytes).decode("utf-8", errors="replace")
        return f"{head}\n...[daemon truncated {omitted} bytes; limit={max_bytes}B]...\n{tail}"
    except OSError:
        return ""


def build_shell_argv(cmd: object) -> str | list[str]:
    if isinstance(cmd, list):
        return [str(x) for x in cmd]
    cmd_str = str(cmd)
    if IS_WINDOWS:
        shell_name = Path(DEFAULT_SHELL).name.lower()
        if shell_name in ("powershell.exe", "powershell", "pwsh.exe", "pwsh"):
            # Use UTF-16LE EncodedCommand with UTF-8 console output and exact native exit codes.
            ps_script = (
                "[Console]::OutputEncoding = [Text.Encoding]::UTF8\n"
                f"{cmd_str}\n"
                "if ($null -ne $LASTEXITCODE) { exit $LASTEXITCODE }"
            )
            encoded = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
            return [DEFAULT_SHELL, "-NoProfile", "-EncodedCommand", encoded]
        # Pass a raw command string to CreateProcess so subprocess.list2cmdline
        # does not escape double quotes into \" which cmd.exe does not understand.
        return f'"{DEFAULT_SHELL}" /d /s /c "{cmd_str}"'
    return [DEFAULT_SHELL, "-lc", cmd_str]


def _terminate_process_tree(proc: subprocess.Popen[bytes]) -> None:
    if IS_WINDOWS:
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3.0,
            )
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            proc.wait(timeout=1.0)
        except Exception:
            pass
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=2.0)
    except Exception:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            pass
        try:
            proc.wait(timeout=1.0)
        except Exception:
            pass


def run_subprocess(
    cmd: object, cwd: str, env: dict[str, str], timeout: float, task_id: str
) -> tuple[int, str, str]:
    argv = build_shell_argv(cmd)
    out_file = TMP / f"{task_id}.{threading.get_ident()}.out.tmp"
    err_file = TMP / f"{task_id}.{threading.get_ident()}.err.tmp"
    popen_kwargs: dict[str, object] = {
        "cwd": cwd,
        "env": env,
        "stdin": subprocess.DEVNULL,
    }
    if IS_WINDOWS:
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kwargs["start_new_session"] = True
    try:
        with out_file.open("wb") as out_f, err_file.open("wb") as err_f:
            proc = subprocess.Popen(argv, stdout=out_f, stderr=err_f, **popen_kwargs)  # type: ignore[arg-type]
            try:
                rc = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                _terminate_process_tree(proc)
                return 124, "", msg(
                    f"命令超时（超过 {timeout:g} 秒，已终止子进程组）",
                    f"timeout after {timeout:g}s (process group terminated)",
                )
        return rc, read_capped_file(out_file, MAX_OUTPUT_BYTES), read_capped_file(err_file, MAX_OUTPUT_BYTES)
    finally:
        out_file.unlink(missing_ok=True)
        err_file.unlink(missing_ok=True)


def run_task(task_file: Path) -> None:
    task_id = task_file.stem
    t0 = time.monotonic()
    try:
        req = json.loads(task_file.read_text(encoding="utf-8"))
        task_id = str(req.get("id") or task_id)
        cmd = req["cmd"]
        cwd = req.get("cwd") or str(Path.home())
        timeout = float(req.get("timeout") or DEFAULT_TIMEOUT)
    except Exception as exc:
        dt_ms = int((time.monotonic() - t0) * 1000)
        log("错误", "ERROR", msg(f"{task_id} 任务格式无效：{exc}", f"{task_id} invalid payload: {exc}"), "error")
        try:
            write_json_atomic(
                OUTBOX / f"{task_id}.json",
                {
                    "id": task_id,
                    "exit_code": 2,
                    "stdout": "",
                    "stderr": msg(f"任务格式无效：{exc}", f"invalid task payload: {exc}"),
                    "duration_ms": dt_ms,
                },
            )
        except Exception as write_exc:
            log(
                "错误",
                "ERROR",
                msg(f"{task_id} 写入错误结果失败：{write_exc}", f"{task_id} failed to write error payload: {write_exc}"),
                "error",
            )
        return
    finally:
        task_file.unlink(missing_ok=True)

    short_id = task_id[-8:]
    log(
        "开始",
        "START",
        msg(f"{short_id} 目录={cwd} 命令={preview_cmd(cmd)}", f"{short_id} cwd={cwd} cmd={preview_cmd(cmd)}"),
        "start",
    )

    env = build_host_env()

    try:
        rc, stdout, stderr = run_subprocess(cmd, cwd, env, timeout, task_id)
    except Exception as exc:
        rc, stdout, stderr = 1, "", str(exc)

    dt_ms = int((time.monotonic() - t0) * 1000)
    log(
        "完成",
        "DONE",
        msg(f"{short_id} 退出码={rc} 耗时={dt_ms}ms", f"{short_id} rc={rc} {dt_ms}ms"),
        "ok" if rc == 0 else "fail",
    )
    try:
        write_json_atomic(
            OUTBOX / f"{task_id}.json",
            {
                "id": task_id,
                "exit_code": rc,
                "stdout": stdout,
                "stderr": stderr,
                "duration_ms": dt_ms,
            },
        )
    except Exception as exc:
        log(
            "错误",
            "ERROR",
            msg(f"{short_id} 写入输出队列失败：{exc}", f"{short_id} failed to write outbox result: {exc}"),
            "error",
        )


def cleanup_stale_files(clean_outbox: bool = True, startup: bool = False) -> None:
    now = time.time()
    removed_tmp = 0
    try:
        with os.scandir(TMP) as entries:
            for entry in entries:
                if not entry.is_file():
                    continue
                is_temp = entry.name.endswith(".tmp") or entry.name.startswith("run-")
                is_log = entry.name.endswith(".log")
                if not (is_temp or is_log):
                    continue
                try:
                    expired = (now - entry.stat().st_mtime) > OUTBOX_TTL_SEC
                    if (startup and is_temp) or expired:
                        Path(entry.path).unlink(missing_ok=True)
                        removed_tmp += 1
                except OSError:
                    pass
    except OSError:
        pass
    if removed_tmp:
        log("清理", "CLEAN", msg(f"已移除 {removed_tmp} 个残留临时文件", f"removed {removed_tmp} stale temp file(s)"), "info")

    if not clean_outbox:
        return
    removed_out = 0
    try:
        with os.scandir(OUTBOX) as entries:
            for entry in entries:
                if not entry.is_file() or not entry.name.endswith(".json"):
                    continue
                try:
                    if now - entry.stat().st_mtime > OUTBOX_TTL_SEC:
                        Path(entry.path).unlink(missing_ok=True)
                        removed_out += 1
                except OSError:
                    pass
    except OSError:
        pass
    if removed_out:
        log("清理", "CLEAN", msg(f"已移除 {removed_out} 个过期输出文件", f"removed {removed_out} stale outbox file(s)"), "info")


def check_git_updates(auto_reload: bool) -> None:
    """Non-blocking background check for upstream Git commits (notify only, never auto-pull)."""
    if not (ROOT / ".git").exists():
        return
    git_env = build_host_env()
    git_env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        up = subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"],
            env=git_env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=3.0,
        )
        upstream = up.stdout.strip()
        if up.returncode != 0 or not upstream:
            return
        fetch = subprocess.run(
            ["git", "-C", str(ROOT), "fetch", "--quiet"],
            env=git_env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5.0,
        )
        if fetch.returncode != 0:
            return
        cnt = subprocess.run(
            ["git", "-C", str(ROOT), "rev-list", "--count", "HEAD..@{u}"],
            env=git_env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=3.0,
        )
        behind = int(cnt.stdout.strip() or "0") if cnt.returncode == 0 else 0
        if behind > 0:
            tail_zh = "（已开启自动热重载）" if auto_reload else "并重启生效"
            tail_en = "(auto-reload is enabled)" if auto_reload else "and restart daemon.py"
            log(
                "更新",
                "UPDATE",
                msg(
                    f"远端 {upstream} 有 {behind} 个新提交，执行 `git pull` 即可更新{tail_zh}",
                    f"{behind} new commit(s) available on {upstream} — run `git pull` to update {tail_en}",
                ),
                "update",
            )
    except Exception:
        pass


def check_script_changed(last_mtime: float, auto_reload: bool) -> tuple[float, bool]:
    """Check if daemon.py changed on disk. Returns (updated_mtime, should_reload)."""
    try:
        current_mtime = SCRIPT_PATH.stat().st_mtime
    except OSError:
        log(
            "错误",
            "FATAL",
            msg(
                f"脚本路径已失效（{SCRIPT_PATH}），如已重命名或移动目录请重启 daemon.py",
                f"script file disappeared ({SCRIPT_PATH}). If you renamed or moved this folder, restart daemon.py.",
            ),
            "error",
        )
        _stop_event.set()
        return last_mtime, False

    if current_mtime == last_mtime:
        return last_mtime, False

    if not auto_reload:
        log(
            "提示",
            "WARN",
            msg(
                f"{SCRIPT_PATH.name} 已在磁盘上修改，请重启 daemon.py 以生效",
                f"{SCRIPT_PATH.name} changed on disk — restart daemon.py to apply changes",
            ),
            "warn",
        )
        return current_mtime, False

    try:
        py_compile.compile(str(SCRIPT_PATH), doraise=True)
    except Exception as exc:
        log(
            "提示",
            "WARN",
            msg(
                f"{SCRIPT_PATH.name} 存在语法错误（{exc}），已跳过热重载",
                f"{SCRIPT_PATH.name} changed but failed syntax check ({exc}); skipping reload",
            ),
            "warn",
        )
        return current_mtime, False

    log(
        "重载",
        "RELOAD",
        msg(
            f"检测到 {SCRIPT_PATH.name} 变更，等待在途任务完成后自动重启...",
            f"{SCRIPT_PATH.name} changed on disk; draining in-flight tasks and restarting...",
        ),
        "reload",
    )
    return current_mtime, True


def drain_inbox(pool: ThreadPoolExecutor, in_flight: set[str]) -> bool:
    """Drain queued JSON tasks from INBOX. Returns False if INBOX path disappeared."""
    if not INBOX.exists():
        log(
            "错误",
            "FATAL",
            msg(
                f"任务队列目录已失效（{INBOX}），如已重命名或移动目录请重启 daemon.py",
                f"inbox directory disappeared ({INBOX}). If you renamed or moved this folder, restart daemon.py.",
            ),
            "error",
        )
        _stop_event.set()
        return False
    try:
        with os.scandir(INBOX) as entries:
            for entry in entries:
                if not entry.is_file() or not entry.name.endswith(".json"):
                    continue
                with _in_flight_lock:
                    if entry.name in in_flight:
                        continue
                    in_flight.add(entry.name)
                # Claim atomically into tmp/ so each task runs once.
                claimed = TMP / f"run-{entry.name}"
                try:
                    os.replace(entry.path, claimed)
                except (FileNotFoundError, PermissionError):
                    with _in_flight_lock:
                        in_flight.discard(entry.name)
                    continue

                def _done(_fut: object, name: str = entry.name) -> None:
                    with _in_flight_lock:
                        in_flight.discard(name)

                fut = pool.submit(run_task, claimed)
                fut.add_done_callback(_done)
    except OSError as exc:
        log("错误", "ERROR", msg(f"扫描任务目录失败（{INBOX}）：{exc}", f"failed to scan inbox ({INBOX}): {exc}"), "error")
    return True


def handle_stop(signum: int, _frame: object) -> None:
    _stop_event.set()
    if _wake_w_fd is not None:
        try:
            os.write(_wake_w_fd, b"x")
        except OSError:
            pass
    log("停止", "STOP", msg(f"收到信号 {signum}，正在退出...", f"received signal {signum}, shutting down..."), "warn")


def main() -> None:
    global _wake_w_fd

    if IS_WINDOWS:
        for stream in (sys.stdout, sys.stderr):
            reconf = getattr(stream, "reconfigure", None)
            if reconf:
                try:
                    reconf(encoding="utf-8", errors="replace")
                except Exception:
                    pass

    parser = argparse.ArgumentParser(
        description=msg("gemini-sandbox-bridge 宿主机守护进程", "gemini-sandbox-bridge host daemon.")
    )
    env_reload = os.environ.get("AGENT_BRIDGE_AUTO_RELOAD", "").lower()
    default_reload = env_reload not in ("0", "false", "no")
    env_update = os.environ.get("AGENT_BRIDGE_UPDATE_CHECK", "").lower()
    default_update = env_update not in ("0", "false", "no")
    parser.add_argument(
        "--no-reload",
        dest="reload",
        action="store_false",
        default=default_reload,
        help=msg("关闭脚本变更自动热重载（改为仅提醒）", "Disable automatic reload when daemon.py changes on disk (warn only)"),
    )
    parser.add_argument(
        "--no-update-check",
        dest="update_check",
        action="store_false",
        default=default_update,
        help=msg("启动时不检查 GitHub 远端更新", "Skip checking upstream Git repository for updates on startup"),
    )
    args = parser.parse_args()

    for d in (INBOX, OUTBOX, TMP):
        d.mkdir(parents=True, exist_ok=True)
    if not IS_WINDOWS:
        os.chmod(ROOT, 0o700)

    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handle_stop)
    signal.signal(signal.SIGINT, handle_stop)

    use_kqueue = hasattr(select, "kqueue")
    mode = "kqueue" if use_kqueue else f"poll({FALLBACK_POLL_SEC}s)"
    reload_zh = "开启" if args.reload else "仅提醒"
    reload_en = "on" if args.reload else "warn"
    log(
        "就绪",
        "READY",
        msg(
            f"目录={ROOT} 模式={mode} 并发={MAX_WORKERS} Shell={DEFAULT_SHELL} 热重载={reload_zh}",
            f"root={ROOT} mode={mode} workers={MAX_WORKERS} shell={DEFAULT_SHELL} reload={reload_en}",
        ),
        "ready",
    )
    log(
        "提示",
        "INFO",
        msg(
            "使用期间请保持此窗口运行（可最小化），按 Ctrl+C 停止",
            "Keep this window open while using the bridge (minimizing is fine); press Ctrl+C to stop",
        ),
        "info",
    )
    cleanup_stale_files(clean_outbox=True, startup=True)
    if args.update_check:
        threading.Thread(target=check_git_updates, args=(args.reload,), daemon=True).start()

    last_cleanup = time.monotonic()
    last_mtime = SCRIPT_PATH.stat().st_mtime
    should_reload = False

    in_flight: set[str] = set()
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        if not use_kqueue:
            while not _stop_event.is_set():
                last_mtime, should_reload = check_script_changed(last_mtime, args.reload)
                if should_reload or _stop_event.is_set():
                    break
                if not drain_inbox(pool, in_flight):
                    break
                now = time.monotonic()
                if now - last_cleanup >= CLEANUP_INTERVAL_SEC:
                    cleanup_stale_files(clean_outbox=True)
                    last_cleanup = now
                _stop_event.wait(FALLBACK_POLL_SEC)
        else:
            kq = select.kqueue()
            wake_r, wake_w = os.pipe()
            os.set_blocking(wake_r, False)
            os.set_blocking(wake_w, False)
            _wake_w_fd = wake_w
            inbox_fd = os.open(INBOX, os.O_RDONLY)
            root_fd = os.open(ROOT, os.O_RDONLY)
            script_fd = os.open(SCRIPT_PATH, os.O_RDONLY)
            try:
                events = [
                    select.kevent(
                        wake_r,
                        filter=select.KQ_FILTER_READ,
                        flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                    ),
                    select.kevent(
                        inbox_fd,
                        filter=select.KQ_FILTER_VNODE,
                        flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                        fflags=select.KQ_NOTE_WRITE | select.KQ_NOTE_RENAME,
                    ),
                    select.kevent(
                        root_fd,
                        filter=select.KQ_FILTER_VNODE,
                        flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                        fflags=select.KQ_NOTE_WRITE | select.KQ_NOTE_RENAME,
                    ),
                    select.kevent(
                        script_fd,
                        filter=select.KQ_FILTER_VNODE,
                        flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                        fflags=select.KQ_NOTE_WRITE | select.KQ_NOTE_RENAME | select.KQ_NOTE_DELETE,
                    ),
                ]
                kq.control(events, 0, 0)
                while not _stop_event.is_set():
                    last_mtime, should_reload = check_script_changed(last_mtime, args.reload)
                    if should_reload or _stop_event.is_set():
                        break
                    if not drain_inbox(pool, in_flight):
                        break
                    now = time.monotonic()
                    if now - last_cleanup >= CLEANUP_INTERVAL_SEC:
                        cleanup_stale_files(clean_outbox=True)
                        last_cleanup = now
                    try:
                        kq.control(None, 1, WAIT_TIMEOUT_SEC)
                    except InterruptedError:
                        continue
            finally:
                _wake_w_fd = None
                os.close(script_fd)
                os.close(root_fd)
                os.close(inbox_fd)
                os.close(wake_r)
                os.close(wake_w)
                kq.close()

    if should_reload and not _stop_event.is_set():
        cmd = [sys.executable, str(SCRIPT_PATH), *sys.argv[1:]]
        if IS_WINDOWS:
            raise SystemExit(subprocess.call(cmd))
        os.execv(sys.executable, cmd)

    log("退出", "EXIT", msg("gemini-sandbox-bridge 守护进程已停止", "gemini-sandbox-bridge daemon stopped"), "info")


if __name__ == "__main__":
    main()
