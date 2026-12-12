"""Exercise the actual activation entrypoint with private disposable configuration."""

import ast
import contextlib
import fcntl
import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[2] / "deploy/logging/apply_vector_policy.py"
ORIGINAL = """sources:
  journal: {}
transforms:
  datalens_only:
    condition: |
      true
  sanitize:
    type: remap
    inputs: [datalens_only]
    source: |
      . = {}
sinks:
  private: {secret: synthetic-secret}
"""
PAYLOAD = {"filter": "true", "sanitizer": ". = {}", "tests": []}


class ActivationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.active = self.root / "vector-runtime.yaml"
        self.active.write_text(ORIGINAL)
        self.installer = self.root / "installer"
        self.installer.write_text("unchanged")
        self.now = 0

    def run_script(
        self, fail=None, observe_read=None, transient=False, no_delivery=False
    ):
        module = ast.parse(SCRIPT.read_text())
        paths = {
            "/srv/datalens-ops/secrets/vector-runtime.yaml": str(self.active),
            "/usr/local/sbin/datalens-ops": str(self.installer),
        }
        for node in ast.walk(module):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                node.value = paths.get(node.value, node.value)
        output = io.StringIO()
        calls = []
        read = Path.read_text

        def reading(path, *args, **kwargs):
            if path == self.active and observe_read:
                observe_read()
            return read(path, *args, **kwargs)

        def run(command, **kwargs):
            calls.append((command, kwargs))
            self.assertGreater(kwargs.get("timeout", 0), 0, command)
            self.assertTrue(kwargs.get("capture_output"), command)
            if fail and fail(command):
                raise subprocess.TimeoutExpired(command, 1, output="synthetic-secret")
            if command[:2] == ["systemctl", "show"]:
                if transient and self.now >= 1:
                    return SimpleNamespace(
                        returncode=0, stdout="ActiveState=failed\nMainPID=0\n"
                    )
                return SimpleNamespace(
                    returncode=0, stdout="ActiveState=active\nMainPID=12\n"
                )
            return SimpleNamespace(
                returncode=0, stdout=json.dumps({"n": 0 if no_delivery else 1})
            )

        def sleep(delay):
            self.now += delay

        with (
            patch("sys.stdin", io.StringIO(json.dumps(PAYLOAD))),
            contextlib.redirect_stdout(output),
            patch("subprocess.run", side_effect=run),
            patch.object(Path, "read_text", reading),
            patch("time.monotonic", side_effect=lambda: self.now),
            patch("time.time", return_value=1797020000),
            patch("time.sleep", side_effect=sleep),
        ):
            try:
                exec(compile(module, str(SCRIPT), "exec"), {"__name__": "__main__"})
            except SystemExit as error:
                self.assertIn(error.code, (0, 1))
        return json.loads(output.getvalue()), calls

    def test_lock_is_held_before_active_read_and_contention_does_not_read(self):
        def assert_locked():
            with (self.root / "vector-runtime.lock").open("a") as lock:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

        report, _ = self.run_script(observe_read=assert_locked)
        self.assertTrue(report["installed"])
        with (self.root / "vector-runtime.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            report, calls = self.run_script(
                observe_read=lambda: self.fail("read during contention")
            )
        self.assertFalse(report["installed"])
        self.assertEqual(calls, [])

    def test_private_unique_backups_and_no_candidates_left(self):
        before_umask = os.umask(0o022)
        self.addCleanup(os.umask, before_umask)
        first, _ = self.run_script()
        second, _ = self.run_script()
        self.assertNotEqual(first["backup"], second["backup"])
        for name in (first["backup"], second["backup"], self.active):
            self.assertEqual(stat.S_IMODE(Path(name).stat().st_mode), 0o600)
        self.assertEqual(list(self.root.glob("*candidate*")), [])

    def test_post_swap_timeouts_restore_without_exporting_diagnostics(self):
        for stage in ("restart", "show", "logger", "journalctl", "curl"):
            with self.subTest(stage=stage):
                self.active.write_text(ORIGINAL)
                failed = False

                def failure(command, stage=stage):
                    nonlocal failed
                    match = command[0] == stage or command[:2] == ["systemctl", stage]
                    if match and not failed:
                        failed = True
                        return True
                    return False

                report, _ = self.run_script(fail=failure)
                self.assertFalse(report["installed"])
                self.assertTrue(report["configuration_restored"])
                self.assertTrue(report["rollback_service_healthy"])
                self.assertEqual(self.active.read_text(), ORIGINAL)
                self.assertNotIn("synthetic-secret", json.dumps(report))

    def test_transient_health_or_missing_delivery_rolls_back(self):
        for options in ({"transient": True}, {"no_delivery": True}):
            with self.subTest(options=options):
                self.active.write_text(ORIGINAL)
                report, _ = self.run_script(**options)
                self.assertFalse(report["installed"])
                self.assertTrue(report["configuration_restored"])
                self.assertEqual(self.active.read_text(), ORIGINAL)

    def test_rollback_timeout_reports_failed_recovery_and_keeps_original(self):
        report, _ = self.run_script(
            fail=lambda command: command[:2] == ["systemctl", "restart"]
        )
        self.assertFalse(report["installed"])
        self.assertTrue(report["configuration_restored"])
        self.assertFalse(report["rollback_service_healthy"])
        self.assertEqual(self.active.read_text(), ORIGINAL)
        self.assertNotIn("synthetic-secret", json.dumps(report))

    def test_validation_timeout_leaves_original_and_cleans_candidate(self):
        report, _ = self.run_script(fail=lambda command: command[0] == "vector")
        self.assertFalse(report["installed"])
        self.assertEqual(self.active.read_text(), ORIGINAL)
        self.assertEqual(list(self.root.glob("*candidate*")), [])


if __name__ == "__main__":
    unittest.main()
