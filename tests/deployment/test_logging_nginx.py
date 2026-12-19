"""Real local Nginx checks. Opt in with DATALENS_LOCAL_NGINX_TEST=1.

Uses disposable loopback fixtures; does not contact production or Docker.
"""

import http.client
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class Echo(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(503 if self.path.startswith("/health/") else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("X-Request-ID", "upstream-spoof")
        self.end_headers()
        self.wfile.write(
            json.dumps({"request_id": self.headers.get("X-Request-ID")}).encode()
        )

    def log_message(self, *args):
        pass


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@unittest.skipUnless(os.getenv("DATALENS_LOCAL_NGINX_TEST") == "1", "opt-in real Nginx")
class NginxLoggingTests(unittest.TestCase):
    def test_configs_emit_safe_correlated_json_and_redirect_without_internal_port(self):
        binary = shutil.which("nginx")
        self.assertIsNotNone(binary, "nginx is required for this opt-in check")
        upstream = ThreadingHTTPServer(("127.0.0.1", 0), Echo)
        thread = threading.Thread(target=upstream.serve_forever, daemon=True)
        thread.start()
        try:
            for filename in (
                "frontend/nginx/onprem.conf",
                "frontend/nginx/default.conf.template",
                "deploy/production/nginx-https.conf",
                "deploy/onprem-test/nginx.conf",
            ):
                with (
                    self.subTest(config=filename),
                    tempfile.TemporaryDirectory() as tmp,
                ):
                    root = Path(tmp)
                    port = free_port()
                    tls = filename.endswith("nginx-https.conf")
                    config = (ROOT / filename).read_text()
                    config = config.replace("${NGINX_LISTEN_PORT}", "8080")
                    if tls:
                        subprocess.run(
                            [
                                "openssl",
                                "req",
                                "-x509",
                                "-newkey",
                                "rsa:2048",
                                "-nodes",
                                "-keyout",
                                str(root / "key.pem"),
                                "-out",
                                str(root / "cert.pem"),
                                "-days",
                                "1",
                                "-subj",
                                "/CN=localhost",
                            ],
                            check=True,
                            capture_output=True,
                        )
                        config = config.replace(
                            "/run/secrets/https_cert", str(root / "cert.pem")
                        )
                        config = config.replace(
                            "/run/secrets/https_key", str(root / "key.pem")
                        )
                    config = re.sub(
                        r"listen (80|8080);",
                        f"listen 127.0.0.1:{free_port()};"
                        if tls
                        else f"listen 127.0.0.1:{port};",
                        config,
                    )
                    config = config.replace(
                        "listen 8443 ssl;", f"listen 127.0.0.1:{port} ssl;"
                    )
                    config = config.replace("${NGINX_LOCAL_RESOLVERS}", "127.0.0.1")
                    config = config.replace(
                        "${BACKEND_UPSTREAM}",
                        f"http://127.0.0.1:{upstream.server_port}",
                    )
                    config = config.replace(
                        "http://backend:8000",
                        f"http://127.0.0.1:{upstream.server_port}",
                    )
                    config = config.replace("/usr/share/nginx/html", str(root))
                    (root / "index.html").write_text("<html>fixture</html>")
                    metadata = root / "metadata.conf"
                    subprocess.run(
                        [
                            "node",
                            str(ROOT / "frontend/scripts/logging-metadata.mjs"),
                            str(metadata),
                        ],
                        env={
                            **os.environ,
                            "APP_VERSION": "v1.2.3",
                            "DATALENS_ENVIRONMENT": "test",
                        },
                        check=True,
                        capture_output=True,
                    )
                    (root / "nginx.conf").write_text(
                        f"pid {root}/nginx.pid; error_log stderr; events {{}} http {{ "
                        + ("" if "onprem-test" in filename else metadata.read_text())
                        + config
                        + "\n}"
                    )
                    command = [
                        binary,
                        "-p",
                        str(root) + "/",
                        "-c",
                        str(root / "nginx.conf"),
                    ]
                    validation = subprocess.run(
                        command + ["-t"], check=False, capture_output=True, text=True
                    )
                    self.assertEqual(validation.returncode, 0, validation.stderr)
                    with (
                        (root / "stdout").open("w+") as output,
                        (root / "stderr").open("w+") as errors,
                    ):
                        process = subprocess.Popen(
                            command + ["-g", "daemon off;"],
                            stdout=output,
                            stderr=errors,
                            env={**os.environ, "TZ": "UTC"},
                        )
                        try:
                            connection = None
                            for _ in range(100):
                                try:
                                    connection = (
                                        http.client.HTTPSConnection(
                                            "127.0.0.1",
                                            port,
                                            context=ssl._create_unverified_context(),
                                            timeout=2,
                                        )
                                        if tls
                                        else http.client.HTTPConnection(
                                            "127.0.0.1", port, timeout=2
                                        )
                                    )
                                    connection.connect()
                                    break
                                except OSError:
                                    time.sleep(0.03)

                            def request(path, connection=connection):
                                connection.request(
                                    "GET",
                                    path,
                                    headers={
                                        "Host": "localhost:9443",
                                        "X-Forwarded-Proto": "https",
                                        "X-Request-ID": "a" * 32,
                                    },
                                )
                                response = connection.getresponse()
                                body = response.read()
                                return response, body

                            response, body = request(
                                "/api/v1/private-person?token=never-log-me"
                            )
                            self.assertEqual(response.status, 200)
                            identifier = response.getheader("X-Request-ID")
                            self.assertRegex(identifier, "^[0-9a-f]{32}$")
                            self.assertNotEqual(identifier, "a" * 32)
                            self.assertEqual(json.loads(body)["request_id"], identifier)
                            self.assertEqual(
                                len(
                                    [
                                        h
                                        for h in response.getheaders()
                                        if h[0].lower() == "x-request-id"
                                    ]
                                ),
                                1,
                            )
                            response, _ = request("/health")
                            self.assertEqual(response.status, 308)
                            self.assertNotIn(":8443", response.getheader("Location"))
                            self.assertEqual(response.getheader("Location"), "/health/")
                            request("/health/")  # Failure must be retained.
                            request("/assets/missing-secret.css")
                            request("/ready/")  # Success must be suppressed.
                            connection.close()
                        finally:
                            process.terminate()
                            process.wait(timeout=5)
                        output.seek(0)
                        raw = output.read()
                        if (
                            os.getenv("DATALENS_LOG_SAMPLE_DIR")
                            and "production/" in filename
                        ):
                            samples = Path(os.environ["DATALENS_LOG_SAMPLE_DIR"])
                            samples.mkdir(parents=True, exist_ok=True)
                            (samples / "nginx.jsonl").write_text(raw)
                            errors.seek(0)
                            (samples / "nginx-native-stderr.txt").write_text(
                                errors.read()
                            )
                        events = [json.loads(line) for line in raw.splitlines()]
                        self.assertEqual(len(events), 3)
                        self.assertEqual(events[0]["request_id"], identifier)
                        self.assertEqual(events[0]["route"], "api")
                        if "onprem-test" in filename:
                            self.assertNotIn("version", events[0])
                        else:
                            self.assertEqual(events[0]["version"], "v1.2.3")
                        self.assertEqual(events[1]["status_code"], 503)
                        self.assertEqual(events[2]["status_code"], 404)
                        self.assertIsInstance(
                            events[0]["duration_seconds"], (int, float)
                        )
                        for secret in (
                            "private-person",
                            "never-log-me",
                            "missing-secret",
                            "127.0.0.1",
                        ):
                            self.assertNotIn(secret, raw)
        finally:
            upstream.shutdown()
            upstream.server_close()
