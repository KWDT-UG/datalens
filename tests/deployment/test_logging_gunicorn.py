"""Opt-in real Gunicorn/Django stdout/stderr verification on loopback."""

import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(
    os.getenv("DATALENS_LOCAL_GUNICORN_TEST") == "1", "opt-in Gunicorn"
)
class GunicornRuntimeTests(unittest.TestCase):
    def test_real_start_requests_errors_and_shutdown_are_safe(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = {
            "PATH": os.environ["PATH"],
            "DJANGO_SETTINGS_MODULE": "config.settings.test",
            "DJANGO_ALLOWED_HOSTS": "127.0.0.1",
            "APP_VERSION": "logging-verification",
            "DATALENS_ENVIRONMENT": "test",
            "DATALENS_TRUST_REQUEST_ID": "false",
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                (root / "stdout").open("w+") as output,
                (root / "stderr").open("w+") as errors,
            ):
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "gunicorn",
                        "--config",
                        "python:config.gunicorn",
                        "tests.logging_wsgi:application",
                        "--bind",
                        f"127.0.0.1:{port}",
                    ],
                    cwd=ROOT / "backend",
                    env=env,
                    stdout=output,
                    stderr=errors,
                )
                try:
                    for _ in range(100):
                        if process.poll() is not None:
                            self.fail("Gunicorn exited before ready")
                        try:
                            connection = http.client.HTTPConnection(
                                "127.0.0.1", port, timeout=2
                            )
                            connection.request("GET", "/health/")
                            response = connection.getresponse()
                            response.read()
                            if response.status == 200:
                                break
                        except OSError:
                            time.sleep(0.03)
                    else:
                        self.fail("Gunicorn did not become ready")
                    for path, status in (
                        ("/items/123/?token=never-log-me", 200),
                        ("/broken/", 500),
                    ):
                        connection.request(
                            "GET", path, headers={"X-Request-ID": "a" * 32}
                        )
                        response = connection.getresponse()
                        response.read()
                        self.assertEqual(response.status, status)
                        self.assertRegex(
                            response.getheader("X-Request-ID"), "^[0-9a-f]{32}$"
                        )
                        self.assertNotEqual(
                            response.getheader("X-Request-ID"), "a" * 32
                        )
                    connection.close()
                finally:
                    process.terminate()
                    process.wait(timeout=8)
                output.seek(0)
                errors.seek(0)
                stdout, stderr = output.read(), errors.read()
                events = [json.loads(line) for line in (stdout + stderr).splitlines()]
                names = [event["event"] for event in events]
                for name in (
                    "server.starting",
                    "server.ready",
                    "worker.started",
                    "worker.stopped",
                    "server.stopped",
                    "request.exception",
                ):
                    self.assertIn(name, names)
                self.assertEqual(names.count("http.request.completed"), 2)
                self.assertEqual(names.count("request.exception"), 1)
                for marker in (
                    "never-log-me",
                    "secret-person",
                    "password=",
                    "/items/123/",
                ):
                    self.assertNotIn(marker, stdout + stderr)
                if os.getenv("DATALENS_LOG_SAMPLE_DIR"):
                    samples = Path(os.environ["DATALENS_LOG_SAMPLE_DIR"])
                    samples.mkdir(parents=True, exist_ok=True)
                    (samples / "django.jsonl").write_text(stdout)
                    (samples / "gunicorn.jsonl").write_text(stderr)

    def test_startup_import_failure_retains_structured_server_diagnostics(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "gunicorn",
                "--config",
                "python:config.gunicorn",
                "config.wsgi:missing_application",
                "--bind",
                f"127.0.0.1:{port}",
            ],
            cwd=ROOT / "backend",
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
            env={
                "PATH": os.environ["PATH"],
                "DJANGO_SETTINGS_MODULE": "config.settings.test",
                "DATALENS_ENVIRONMENT": "test",
            },
        )
        self.assertNotEqual(result.returncode, 0)
        events = []
        native = []
        for line in result.stderr.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                native.append(line)
        self.assertTrue(any(e["event"] == "worker.failed" for e in events))
        # Gunicorn AppImportError bypasses its logger: retain evidence, do not
        # misrepresent this as fully structured or source-sanitized output.
        if os.getenv("DATALENS_LOG_SAMPLE_DIR"):
            samples = Path(os.environ["DATALENS_LOG_SAMPLE_DIR"])
            samples.mkdir(parents=True, exist_ok=True)
            (samples / "gunicorn-startup-failure.txt").write_text(result.stderr)
