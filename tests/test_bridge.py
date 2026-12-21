#!/usr/bin/env python3
"""Edge-case and integration test suite for gemini-sandbox-bridge (stdlib unittest)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
IS_WINDOWS = os.name == "nt"
PY = f'"{sys.executable}"' if " " in sys.executable else sys.executable


class BridgeEdgeCaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="gsb-suite-")
        self.work = Path(self._td.name)
        shutil.copy2(REPO_ROOT / "daemon.py", self.work / "daemon.py")
        shutil.copy2(REPO_ROOT / "run.py", self.work / "run.py")
        self.daemon_py = self.work / "daemon.py"
        self.run_py = self.work / "run.py"
        self.daemon_proc: subprocess.Popen[str] | None = None

    def tearDown(self) -> None:
        self.stop_daemon()
        self._td.cleanup()

    def start_daemon(self, *extra_args: str, extra_env: dict[str, str] | None = None) -> None:
        env = {
            **os.environ,
            "AGENT_BRIDGE_UPDATE_CHECK": "0",
            "AGENT_BRIDGE_LANG": "en",
            "PYTHONUTF8": "1",
            **(extra_env or {}),
        }
        self.daemon_proc = subprocess.Popen(
            [sys.executable, str(self.daemon_py), *extra_args],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not (self.work / "inbox").is_dir():
            time.sleep(0.05)
        time.sleep(0.15)

    def stop_daemon(self) -> str:
        if self.daemon_proc is None:
            return ""
        if self.daemon_proc.poll() is None:
            if IS_WINDOWS:
                try:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(self.daemon_proc.pid)],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                    )
                except Exception:
                    self.daemon_proc.terminate()
            else:
                self.daemon_proc.send_signal(signal.SIGTERM)
        out, _ = self.daemon_proc.communicate(timeout=5)
        self.daemon_proc = None
        return out

    def run_cmd(
        self, cmd: str, *extra_args: str, timeout: float = 10.0, extra_env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "AGENT_BRIDGE_LANG": "en", "PYTHONUTF8": "1", **(extra_env or {})}
        return subprocess.run(
            [sys.executable, str(self.run_py), "--cwd", tempfile.gettempdir(), "--timeout", str(timeout), *extra_args, cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )

    def test_unicode_quotes_and_invalid_utf8(self) -> None:
        self.start_daemon()
        shell_name = Path(os.environ.get("AGENT_BRIDGE_SHELL", "")).name.lower()
        if IS_WINDOWS and shell_name in ("powershell.exe", "powershell", "pwsh.exe", "pwsh"):
            q_cmd = f'{PY} -c "print(\'你好 🚀 \' + chr(34) + \'quoted\' + chr(34))"'
        else:
            q_cmd = f'{PY} -c "print(\'你好 🚀 \\"quoted\\"\')"'
        r1 = self.run_cmd(q_cmd)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertEqual(r1.stdout.strip(), '你好 🚀 "quoted"')

        r2 = self.run_cmd(f'{PY} -c "import sys; sys.stdout.buffer.write(b\'\\xff\\xfeok\\n\')"')
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("ok", r2.stdout)

    def test_ansi_stripping_and_raw_mode(self) -> None:
        self.start_daemon()
        cmd = f'{PY} -c "print(\'\\x1b[1;31mRED\\x1b[0m plain\')"'
        r_clean = self.run_cmd(cmd)
        self.assertEqual(r_clean.returncode, 0, r_clean.stderr)
        self.assertEqual(r_clean.stdout.strip(), "RED plain")

        r_raw = self.run_cmd(cmd, "--raw")
        self.assertEqual(r_raw.returncode, 0)
        self.assertIn("\x1b[1;31m", r_raw.stdout)

    def test_max_chars_truncation_edge_cases_and_full_log(self) -> None:
        self.start_daemon()
        r_tiny = self.run_cmd(f'{PY} -c "print(\'中文测试\' * 30)"', "--max-chars", "1")
        self.assertEqual(r_tiny.returncode, 0)
        self.assertIn("[omitted ", r_tiny.stdout)

        r_trunc = self.run_cmd(f'{PY} -c "print(\'A\' * 50 + \'M\' * 200 + \'Z\' * 50)"', "--max-chars", "60")
        self.assertEqual(r_trunc.returncode, 0)
        self.assertTrue(r_trunc.stdout.startswith("A" * 20))
        self.assertIn("[omitted ", r_trunc.stdout)
        self.assertIn("full=", r_trunc.stdout)
        log_path = Path(r_trunc.stdout.split("full=")[1].split("]")[0])
        self.assertTrue(log_path.exists())
        self.assertEqual(log_path.read_text(encoding="utf-8").strip(), "A" * 50 + "M" * 200 + "Z" * 50)

        r_raw = self.run_cmd(f'{PY} -c "print(\'X\' * 200)"', "--max-chars", "20", "--raw")
        self.assertEqual(r_raw.returncode, 0)
        self.assertEqual(r_raw.stdout.strip(), "X" * 200)

    def test_concurrent_fault_isolation_and_timeout(self) -> None:
        self.start_daemon()
        with ThreadPoolExecutor(max_workers=3) as ex:
            f_err = ex.submit(self.run_cmd, f'{PY} -c "import sys; sys.stderr.write(\'boom\\n\'); sys.exit(42)"', timeout=5)
            f_to = ex.submit(self.run_cmd, f'{PY} -c "import time; time.sleep(5)"', timeout=0.8)
            f_ok = ex.submit(self.run_cmd, f'{PY} -c "import time; time.sleep(0.3); print(\'healthy\')"', timeout=5)
            r_err, r_to, r_ok = f_err.result(), f_to.result(), f_ok.result()

        self.assertEqual(r_err.returncode, 42)
        self.assertEqual(r_err.stderr.strip(), "boom")
        self.assertEqual(r_to.returncode, 124)
        self.assertEqual(r_ok.returncode, 0)
        self.assertEqual(r_ok.stdout.strip(), "healthy")

    def test_fail_fast_when_daemon_absent(self) -> None:
        t0 = time.monotonic()
        r = self.run_cmd("echo hi", timeout=60)
        dt = time.monotonic() - t0
        self.assertEqual(r.returncode, 124)
        self.assertLess(dt, 6.0)
        self.assertIn("unclaimed", r.stderr)
        self.assertEqual(list((self.work / "inbox").glob("*.json")), [])

    @unittest.skipIf(IS_WINDOWS, "POSIX SIGTERM graceful cleanup test")
    def test_client_sigterm_cleans_up_files(self) -> None:
        self.start_daemon()
        proc = subprocess.Popen(
            [sys.executable, str(self.run_py), "--cwd", tempfile.gettempdir(), "--timeout", "10", f'{PY} -c "import time; time.sleep(2)"'],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, "AGENT_BRIDGE_LANG": "en", "PYTHONUTF8": "1"},
        )
        time.sleep(0.15)
        proc.send_signal(signal.SIGTERM)
        _, err = proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, 130)
        self.assertIn("interrupted", err)
        self.assertEqual(list((self.work / "tmp").glob("*.req.tmp")), [])

    def test_hot_reload_and_syntax_error_guard(self) -> None:
        self.start_daemon()
        orig = self.daemon_py.read_text(encoding="utf-8")

        self.daemon_py.write_text(orig + "\ndef broken(:\n", encoding="utf-8")
        time.sleep(0.5 if IS_WINDOWS else 0.25)
        r_mid = self.run_cmd("echo still_alive")
        self.assertEqual(r_mid.returncode, 0)
        self.assertEqual(r_mid.stdout.strip(), "still_alive")

        self.daemon_py.write_text(orig + "\n# valid update\n", encoding="utf-8")
        time.sleep(0.8 if IS_WINDOWS else 0.35)
        r_after = self.run_cmd("echo reloaded_ok")
        self.assertEqual(r_after.returncode, 0)
        self.assertEqual(r_after.stdout.strip(), "reloaded_ok")

        logs = self.stop_daemon()
        self.assertIn("skipping reload", logs)
        self.assertIn("RELOAD", logs)

    def test_stale_log_cleanup_preserves_fresh_files(self) -> None:
        sys.path.insert(0, str(self.work))
        try:
            import importlib
            import daemon as dmod  # type: ignore

            importlib.reload(dmod)
            for d in (dmod.INBOX, dmod.OUTBOX, dmod.TMP):
                d.mkdir(parents=True, exist_ok=True)

            old_log = dmod.TMP / "old.stdout.log"
            fresh_log = dmod.TMP / "fresh.stdout.log"
            old_out = dmod.OUTBOX / "old.json"
            old_log.write_text("old", encoding="utf-8")
            fresh_log.write_text("fresh", encoding="utf-8")
            old_out.write_text("{}", encoding="utf-8")

            past = time.time() - (dmod.OUTBOX_TTL_SEC + 60)
            os.utime(old_log, (past, past))
            os.utime(old_out, (past, past))

            dmod.cleanup_stale_files(clean_outbox=True, startup=False)
            self.assertFalse(old_log.exists())
            self.assertFalse(old_out.exists())
            self.assertTrue(fresh_log.exists())
        finally:
            sys.path.remove(str(self.work))

    def test_daemon_output_byte_cap_prevents_oom(self) -> None:
        self.start_daemon(extra_env={"AGENT_BRIDGE_MAX_OUTPUT_BYTES": "4096"})
        r = self.run_cmd(f'{PY} -c "print(\'B\' * 60000)"')
        self.assertEqual(r.returncode, 0)
        self.assertIn("[daemon truncated ", r.stdout)
        self.assertLess(len(r.stdout), 5000)
        self.assertEqual(list((self.work / "tmp").glob("*.out.tmp")), [])
        self.assertEqual(list((self.work / "tmp").glob("*.err.tmp")), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
