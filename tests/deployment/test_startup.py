"""Behavior tests for the operator startup entrypoint; Docker is a controlled boundary."""

import copy
import fcntl
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

BUNDLE = Path(__file__).resolve().parents[2] / "deploy" / "onprem-test"
PASSWORD = "synthetic-test-password-do-not-display"
SECRET = "synthetic-django-test-key-" + "x" * 48


class StartupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="datalens-start-test-")
        self.root = Path(self.temp.name).resolve()
        self.bundle = self.root / "deployment with spaces"
        self.bundle.mkdir()
        if BUNDLE.exists():
            shutil.copytree(BUNDLE, self.bundle, dirs_exist_ok=True)
        self.env_file = self.bundle / ".env"
        self.env_file.write_text("POSTGRES_PASSWORD=" + PASSWORD + "\n")
        self.env_file.chmod(0o600)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.control = self.bin / "control.json"
        self.calls = self.bin / "calls.jsonl"
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self.handler())
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.port = self.server.server_address[1]
        self.health_ok = True
        self.redirect_health = False
        self.slow_health = False
        self.cfg = {
            "name": "datalens-test",
            "x-deployment": {"mode": "http-test", "startup_timeout": "1"},
            "services": {
                "frontend": {
                    "image": "example/frontend@sha256:" + "1" * 64,
                    "ports": [
                        {
                            "target": 80,
                            "published": str(self.port),
                            "host_ip": "127.0.0.1",
                        }
                    ],
                },
                "backend": {
                    "image": "example/backend@sha256:" + "2" * 64,
                    "environment": {
                        "POSTGRES_DB": "datalens",
                        "POSTGRES_USER": "datalens",
                        "POSTGRES_PASSWORD": PASSWORD,
                        "POSTGRES_HOST": "postgres",
                        "POSTGRES_PORT": "5432",
                        "DJANGO_SETTINGS_MODULE": "config.settings.base",
                        "DJANGO_DEBUG": "false",
                        "DJANGO_SECRET_KEY": SECRET,
                        "DJANGO_ALLOWED_HOSTS": "localhost,127.0.0.1",
                        "FRONTEND_APP_URL": f"http://127.0.0.1:{self.port}",
                        "DJANGO_CSRF_TRUSTED_ORIGINS": f"http://127.0.0.1:{self.port}",
                        "DJANGO_SESSION_COOKIE_SECURE": "false",
                        "DJANGO_CSRF_COOKIE_SECURE": "false",
                        "DATALENS_AUTH_COOKIE_SECURE": "false",
                        "DJANGO_SECURE_SSL_REDIRECT": "false",
                        "DJANGO_EMAIL_BACKEND": "django.core.mail.backends.dummy.EmailBackend",
                    },
                },
                "postgres": {
                    "image": "example/postgres@sha256:" + "3" * 64,
                    "environment": {
                        "POSTGRES_DB": "datalens",
                        "POSTGRES_USER": "datalens",
                        "POSTGRES_PASSWORD": PASSWORD,
                    },
                    "volumes": [
                        {
                            "type": "volume",
                            "source": "postgres_data",
                            "target": "/var/lib/postgresql",
                        }
                    ],
                },
            },
            "volumes": {
                "postgres_data": {
                    "name": "datalens-test_postgres_data",
                    "labels": {
                        "io.kwdt.datalens.deployment-directory": str(self.bundle)
                    },
                }
            },
        }
        self.write_control()
        docker = self.bin / "docker"
        docker.write_text(
            "#!"
            + sys.executable
            + "\n"
            + """
import json, os, sys
from pathlib import Path
p=Path(__file__).parent
c=json.loads((p/'control.json').read_text())
a=sys.argv[1:]
with (p/'calls.jsonl').open('a') as f:
 f.write(json.dumps({'args':a,'ambient_override':os.environ.get('POSTGRES_PASSWORD')})+'\\n')
if a[:2]==['image','inspect']:
 if c.get('missing_image'):sys.exit(1)
 print('amd64');sys.exit()
if a[:1]==['inspect']:
 if '.Config.Labels' in ' '.join(a):
  directory=c['directory'] if c.get('legacy_volume') else '/other/deployment'
  print(json.dumps({'labels':{'com.docker.compose.project.working_dir':directory,'com.docker.compose.project.config_files':directory+'/docker-compose.yml','com.docker.compose.service':'postgres'},'mounts':[{'Type':'volume','Name':'datalens-test_postgres_data','Destination':'/var/lib/postgresql'}]}));sys.exit()
 print(json.dumps({'80/tcp':[{'HostIp':'127.0.0.1','HostPort':str(c['port'])}]}));sys.exit()
if a[:2]==['volume','ls']:
 if c.get('volume_collision') or c.get('legacy_volume'):print('datalens-test_postgres_data')
 sys.exit()
if a[:2]==['volume','inspect']:
 labels={'com.docker.compose.project':'datalens-test','com.docker.compose.volume':'postgres_data'}
 if not c.get('legacy_volume'):labels['io.kwdt.datalens.deployment-directory']='/other/deployment'
 print(json.dumps(labels));sys.exit()
if a[:1]==['ps']:
 if any('name=' in x for x in a):
  if c.get('migration_exists'):print('datalens-test-migrate')
 elif c.get('project_collision') or c.get('legacy_volume'):print('foreign-container')
 sys.exit()
if a[:3] == ['compose','up','--help']:
 print('--wait --pull --no-build' if c.get('missing_wait_timeout') else '--wait --wait-timeout --pull --no-build');sys.exit()
if a[:3] == ['compose','run','--help']:
 print('--pull --name --rm --no-deps');sys.exit()
if a[:1]==['info'] or a==['compose','version','--short']:
 print('linux/x86_64' if '{{.OSType}}/{{.Architecture}}' in a else '5.5.1');sys.exit()
if 'config' in a:
 if c.get('bad_config'):
  print('invalid config '+c['secret'],file=sys.stderr);sys.exit(1)
 print(json.dumps(c['config']));sys.exit()
if 'ps' in a:
 print('test-frontend');sys.exit()
if 'migrate' in a and c.get('migration_failure'):
 print('failed with '+c['secret'],file=sys.stderr);sys.exit(1)
if 'migrate' in a and c.get('hang_migration_plugin'):
 import subprocess,time
 child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(6)'])
 (p/'plugin.pid').write_text(str(child.pid))
 time.sleep(6)
if 'up' in a and c.get('up_failure'):
 print(c['secret'],file=sys.stderr);sys.exit(1)
sys.exit(0)
"""
        )
        docker.chmod(0o755)
        flock = self.bin / "flock"
        flock.write_text(
            "#!"
            + sys.executable
            + "\nimport fcntl,sys\nfcntl.flock(int(sys.argv[-1]),fcntl.LOCK_EX|fcntl.LOCK_NB)\n"
        )
        flock.chmod(0o755)

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.temp.cleanup()

    def handler(self):
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path == "/health/" and owner.redirect_health:
                    self.send_response(302)
                    self.send_header(
                        "Location", f"http://127.0.0.1:{owner.port}/good-health"
                    )
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header(
                    "Content-Type",
                    "application/json" if self.path == "/health/" else "text/html",
                )
                self.end_headers()
                if self.path == "/health/" and owner.slow_health:
                    try:
                        for byte in b'{"status":"ok"}':
                            self.wfile.write(bytes([byte]))
                            self.wfile.flush()
                            time.sleep(0.3)
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    return
                self.wfile.write(
                    json.dumps({"status": "ok" if owner.health_ok else "bad"}).encode()
                    if self.path in ("/health/", "/good-health")
                    else b"<!doctype html><html></html>"
                )

            def log_message(self, *_args):
                pass

        return Handler

    def write_control(self, **kw):
        self.control.write_text(
            json.dumps(
                {
                    "config": self.cfg,
                    "secret": PASSWORD,
                    "port": self.port,
                    "directory": str(self.bundle),
                    **kw,
                }
            )
        )

    def run_start(self, *args, **env):
        result = subprocess.run(
            ["bash", str(self.bundle / "start.sh"), *args],
            cwd=self.root,
            env={**os.environ, "PATH": str(self.bin) + ":" + os.environ["PATH"], **env},
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        self.assertNotIn(PASSWORD, result.stdout + result.stderr)
        self.assertNotIn(SECRET, result.stdout + result.stderr)
        return result

    def recorded_calls(self):
        return (
            [json.loads(line) for line in self.calls.read_text().splitlines()]
            if self.calls.exists()
            else []
        )

    def mutations(self):
        return [
            x["args"]
            for x in self.recorded_calls()
            if "--help" not in x["args"]
            and any(a in x["args"] for a in ["up", "run", "exec"])
        ]

    def test_missing_env_fails_before_docker(self):
        self.env_file.unlink()
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(".env", r.stderr)
        self.assertEqual(self.recorded_calls(), [])

    def test_env_permissions_fail_before_docker(self):
        self.env_file.chmod(0o644)
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("permission", r.stderr.lower())
        self.assertEqual(self.recorded_calls(), [])

    def test_missing_deployment_file_fails_before_docker(self):
        (self.bundle / "nginx.conf").unlink(missing_ok=True)
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("nginx.conf", r.stderr)
        self.assertEqual(self.recorded_calls(), [])

    def test_check_has_no_mutations_and_ignores_ambient_env(self):
        r = self.run_start("--check", POSTGRES_PASSWORD="ambient-override")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Preflight passed", r.stdout)
        self.assertEqual(self.mutations(), [])
        self.assertTrue(
            all(x["ambient_override"] is None for x in self.recorded_calls())
        )

    def test_missing_compose_capability_fails_before_mutation(self):
        self.write_control(missing_wait_timeout=True)
        result = self.run_start("--check")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--wait-timeout", result.stderr)
        self.assertEqual(self.mutations(), [])

    def test_env_is_never_executed_as_shell(self):
        marker = self.root / "shell-executed"
        self.env_file.write_text('DANGEROUS=$(touch "' + str(marker) + '")\n')
        r = self.run_start("--check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(marker.exists())

    def test_invalid_compose_hides_stderr_and_does_not_start(self):
        self.write_control(bad_config=True)
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Compose", r.stderr)
        self.assertEqual(self.mutations(), [])

    def test_placeholder_secret_is_rejected_by_name(self):
        self.cfg["services"]["backend"]["environment"]["DJANGO_SECRET_KEY"] = (
            "replace-with-a-random-secret"
        )
        self.write_control()
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("DJANGO_SECRET_KEY", r.stderr)
        self.assertEqual(self.mutations(), [])

    def test_host_origin_and_cookie_errors_fail_before_start(self):
        original = copy.deepcopy(self.cfg)
        cases = [
            ("DJANGO_ALLOWED_HOSTS", "localhost"),
            ("DJANGO_CSRF_TRUSTED_ORIGINS", "http://different.invalid"),
            ("DATALENS_AUTH_COOKIE_SECURE", "true"),
            ("DJANGO_DEBUG", "true"),
            ("FRONTEND_APP_URL", f"http://{PASSWORD}@127.0.0.1:{self.port}"),
        ]
        for key, value in cases:
            with self.subTest(key=key):
                self.cfg = copy.deepcopy(original)
                self.cfg["services"]["backend"]["environment"][key] = value
                self.write_control()
                r = self.run_start()
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(key, r.stderr)
                self.assertEqual(self.mutations(), [])

    def test_database_credential_mismatch_is_rejected(self):
        self.cfg["services"]["postgres"]["environment"]["POSTGRES_PASSWORD"] = (
            "different-synthetic-password"
        )
        self.write_control()
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("POSTGRES_PASSWORD", r.stderr)
        self.assertEqual(self.mutations(), [])

    def test_missing_image_does_not_pull_or_start(self):
        self.write_control(missing_image=True)
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("image", r.stderr.lower())
        self.assertEqual(self.mutations(), [])
        self.assertFalse(any("pull" in x["args"] for x in self.recorded_calls()))

    def test_startup_orders_migrations_reload_and_url(self):
        r = self.run_start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"http://127.0.0.1:{self.port}/login", r.stdout)
        ops = self.mutations()
        db_up = next(i for i, a in enumerate(ops) if "up" in a and a[-1] == "postgres")
        migrate = next(i for i, a in enumerate(ops) if "migrate" in a)
        app_up = next(i for i, a in enumerate(ops) if "up" in a and "frontend" in a)
        reload = next(i for i, a in enumerate(ops) if "reload" in a)
        self.assertLess(db_up, migrate)
        self.assertLess(migrate, app_up)
        self.assertLess(app_up, reload)
        self.assertTrue(any("SELECT 1" in " ".join(a) for a in ops))

    def test_migration_failure_never_starts_apps_or_prints_url(self):
        self.write_control(migration_failure=True)
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("migration", r.stderr.lower())
        self.assertNotIn("/login", r.stdout)
        self.assertFalse(any("up" in a and "frontend" in a for a in self.mutations()))

    def test_readiness_failure_never_prints_url(self):
        self.health_ok = False
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("readiness", r.stderr.lower())
        self.assertNotIn("/login", r.stdout)

    def test_existing_lock_rejects_concurrent_start(self):
        with (self.bundle / ".start.lock").open("w") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("already", r.stderr.lower())
        self.assertEqual(self.mutations(), [])

    def test_rerun_keeps_credentials_and_has_no_destructive_commands(self):
        before = self.env_file.read_bytes()
        for _ in range(2):
            r = self.run_start()
            self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.env_file.read_bytes(), before)
        for call in self.recorded_calls():
            self.assertFalse(
                set(call["args"]) & {"down", "prune", "rm", "--volumes", "-v"}
            )

    def test_foreign_project_container_rejected_before_up(self):
        self.write_control(project_collision=True)
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("project", r.stderr.lower())
        self.assertEqual(self.mutations(), [])

    def test_foreign_volume_only_project_rejected_before_up(self):
        self.write_control(volume_collision=True)
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("volume", r.stderr.lower())
        self.assertEqual(self.mutations(), [])

    def test_legacy_unlabelled_volume_is_never_recreated_or_adopted(self):
        self.write_control(legacy_volume=True)
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("volume", r.stderr.lower())
        self.assertEqual(self.mutations(), [])

    def test_migration_client_and_plugin_timeout_is_bounded(self):
        self.write_control(hang_migration_plugin=True)
        started = time.monotonic()
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertLess(time.monotonic() - started, 5)
        self.assertNotIn("/login", r.stdout)
        pid = int((self.bin / "plugin.pid").read_text())
        status = subprocess.run(
            ["ps", "-p", str(pid), "-o", "stat="],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        alive = bool(status and not status.startswith("Z"))
        try:
            self.assertFalse(
                alive, "Timed-out Docker client left its plugin process running"
            )
        finally:
            if alive:
                import signal

                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass

    def test_custom_external_database_volume_rejected(self):
        self.cfg["volumes"]["postgres_data"] = {
            "external": True,
            "name": "older-live-db",
        }
        self.write_control()
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("volume", r.stderr.lower())
        self.assertEqual(self.mutations(), [])

    def test_existing_migration_blocks_retry_before_up(self):
        self.write_control(migration_exists=True)
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("migration", r.stderr.lower())
        self.assertEqual(self.mutations(), [])

    def test_migration_is_named_and_cannot_pull(self):
        r = self.run_start()
        self.assertEqual(r.returncode, 0, r.stderr)
        args = next(a for a in self.mutations() if "migrate" in a)
        self.assertIn("--name", args)
        self.assertEqual(args[args.index("--name") + 1], "datalens-test-migrate")
        self.assertIn("--pull", args)
        self.assertEqual(args[args.index("--pull") + 1], "never")

    def test_invalid_url_port_hostname_and_bind_rejected_before_up(self):
        original = copy.deepcopy(self.cfg)
        for url, bind in [
            (f"http://192.168.252.2:{self.port}", "127.0.0.1"),
            ("http://127.0.0.1:0", "127.0.0.1"),
            (f"http://bad host:{self.port}", "0.0.0.0"),
        ]:
            with self.subTest(url=url):
                self.cfg = copy.deepcopy(original)
                self.cfg["services"]["backend"]["environment"]["FRONTEND_APP_URL"] = url
                self.cfg["services"]["backend"]["environment"][
                    "DJANGO_ALLOWED_HOSTS"
                ] += ",192.168.252.2,bad host"
                self.cfg["services"]["backend"]["environment"][
                    "DJANGO_CSRF_TRUSTED_ORIGINS"
                ] = url
                self.cfg["services"]["frontend"]["ports"][0]["host_ip"] = bind
                self.write_control()
                r = self.run_start()
                self.assertNotEqual(r.returncode, 0)
                self.assertEqual(self.mutations(), [])

    def test_health_redirect_is_not_accepted_as_readiness(self):
        self.redirect_health = True
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("/login", r.stdout)

    def test_trickling_health_response_obeys_wall_clock_timeout(self):
        self.slow_health = True
        started = time.monotonic()
        r = self.run_start()
        self.assertNotEqual(r.returncode, 0)
        self.assertLess(time.monotonic() - started, 5)
        self.assertNotIn("/login", r.stdout)

    def test_documented_launcher_stops_after_migration_failure(self):
        self.write_control(migration_failure=True)
        readme = (self.bundle / "README.md").read_text()
        self.assertIn("./start.sh", readme)
        result = self.run_start()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(any("up" in command and "frontend" in command for command in self.mutations()))
        self.assertNotIn("/login", result.stdout)


if __name__ == "__main__":
    unittest.main()
