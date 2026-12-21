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
            **(extra_env or {}),
        }
        self.daemon_proc = subprocess.Popen(
            [sys.executable, str(self.daemon_py), *extra_args],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
        )
        # Wait briefly for READY / dirs creation
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not (self.work / "inbox").is_dir():
            time.sleep(0.05)
        time.sleep(0.15)

    def stop_daemon(self) -> str:
        if self.daemon_proc is None:
            return ""
        if self.daemon_proc.poll() is None:
            self.daemon_proc.send_signal(signal.SIGTERM)
        out, _ = self.daemon_proc.communicate(timeout=5)
        self.daemon_proc = None
        return out

    def run_cmd(
        self, cmd: str, *extra_args: str, timeout: float = 10.0, extra_env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "AGENT_BRIDGE_LANG": "en", **(extra_env or {})}
        return subprocess.run(
            [sys.executable, str(self.run_py), "--cwd", "/tmp", "--timeout", str(timeout), *extra_args, cmd],
            capture_output=True,
            text=True,
            env=env,
        )

    def test_unicode_quotes_and_invalid_utf8(self) -> None:
        self.start_daemon()
        r1 = self.run_cmd("""python3 -c 'print("你好 🚀 \\"quoted\\"")'""")
        self.assertEqual(r1.returncode, 0)
        self.assertEqual(r1.stdout.strip(), '你好 🚀 "quoted"')

        # Non-UTF-8 raw bytes should be safely replaced, never crash JSON serialization
        r2 = self.run_cmd(r"""python3 -c "import sys; sys.stdout.buffer.write(b'\xff\xfeok\n')" """)
        self.assertEqual(r2.returncode, 0)
        self.assertIn("ok", r2.stdout)

    def test_ansi_stripping_and_raw_mode(self) -> None:
        self.start_daemon()
        cmd = r"""python3 -c "print('\x1b[1;31mRED\x1b[0m plain')" """
        r_clean = self.run_cmd(cmd)
        self.assertEqual(r_clean.returncode, 0)
        self.assertEqual(r_clean.stdout.strip(), "RED plain")

        r_raw = self.run_cmd(cmd, "--raw")
        self.assertEqual(r_raw.returncode, 0)
        self.assertIn("\x1b[1;31m", r_raw.stdout)

    def test_max_chars_truncation_edge_cases_and_full_log(self) -> None:
        self.start_daemon()
        # Multibyte CJK + tiny max_chars=1 and normal max_chars=40
        r_tiny = self.run_cmd("python3 -c 'print(\"中文测试\" * 30)'", "--max-chars", "1")
        self.assertEqual(r_tiny.returncode, 0)
        self.assertIn("[omitted ", r_tiny.stdout)

        r_trunc = self.run_cmd("python3 -c 'print(\"A\" * 50 + \"M\" * 200 + \"Z\" * 50)'", "--max-chars", "60")
        self.assertEqual(r_trunc.returncode, 0)
        self.assertTrue(r_trunc.stdout.startswith("A" * 20))
        self.assertIn("[omitted ", r_trunc.stdout)
        self.assertIn("full=", r_trunc.stdout)
        # Extract full log path and confirm complete content was saved
        log_path = Path(r_trunc.stdout.split("full=")[1].split("]")[0])
        self.assertTrue(log_path.exists())
        self.assertEqual(log_path.read_text(encoding="utf-8").strip(), "A" * 50 + "M" * 200 + "Z" * 50)

        # --raw must bypass --max-chars
        r_raw = self.run_cmd("python3 -c 'print(\"X\" * 200)'", "--max-chars", "20", "--raw")
        self.assertEqual(r_raw.returncode, 0)
        self.assertEqual(r_raw.stdout.strip(), "X" * 200)

    def test_concurrent_fault_isolation_and_timeout(self) -> None:
        self.start_daemon()
        with ThreadPoolExecutor(max_workers=3) as ex:
            f_err = ex.submit(self.run_cmd, "echo boom >&2; exit 42", timeout=5)
            f_to = ex.submit(self.run_cmd, "sleep 5", timeout=0.8)
            f_ok = ex.submit(self.run_cmd, "sleep 0.3; echo healthy", timeout=5)
            r_err, r_to, r_ok = f_err.result(), f_to.result(), f_ok.result()

        self.assertEqual(r_err.returncode, 42)
        self.assertEqual(r_err.stderr.strip(), "boom")
        self.assertEqual(r_to.returncode, 124)
        self.assertEqual(r_ok.returncode, 0)
        self.assertEqual(r_ok.stdout.strip(), "healthy")

    def test_fail_fast_when_daemon_absent(self) -> None:
        # Do NOT start daemon; should fail in ~3s instead of waiting 60s
        t0 = time.monotonic()
        r = self.run_cmd("echo hi", timeout=60)
        dt = time.monotonic() - t0
        self.assertEqual(r.returncode, 124)
        self.assertLess(dt, 6.0)
        self.assertIn("unclaimed", r.stderr)
        self.assertEqual(list((self.work / "inbox").glob("*.json")), [])

    def test_client_sigterm_cleans_up_files(self) -> None:
        self.start_daemon()
        proc = subprocess.Popen(
            [sys.executable, str(self.run_py), "--cwd", "/tmp", "--timeout", "10", "sleep 2"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env={**os.environ, "AGENT_BRIDGE_LANG": "en"},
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

        # Save broken syntax -> daemon must skip reload and keep serving
        self.daemon_py.write_text(orig + "\ndef broken(:\n", encoding="utf-8")
        time.sleep(0.25)
        r_mid = self.run_cmd("echo still_alive")
        self.assertEqual(r_mid.returncode, 0)
        self.assertEqual(r_mid.stdout.strip(), "still_alive")

        # Save valid code -> daemon reloads and keeps serving
        self.daemon_py.write_text(orig + "\n# valid update\n", encoding="utf-8")
        time.sleep(0.35)
        r_after = self.run_cmd("echo reloaded_ok")
        self.assertEqual(r_after.returncode, 0)
        self.assertEqual(r_after.stdout.strip(), "reloaded_ok")

        logs = self.stop_daemon()
        self.assertIn("skipping reload", logs)
        self.assertIn("RELOAD", logs)

    def test_stale_log_cleanup_preserves_fresh_files(self) -> None:
        # Import isolated daemon module directly to verify cleanup_stale_files behavior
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
        r = self.run_cmd("python3 -c 'print(\"B\" * 60000)'")
        self.assertEqual(r.returncode, 0)
        self.assertIn("[daemon truncated ", r.stdout)
        self.assertLess(len(r.stdout), 5000)
        self.assertEqual(list((self.work / "tmp").glob("*.out.tmp")), [])
        self.assertEqual(list((self.work / "tmp").glob("*.err.tmp")), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
