"""Source-level runtime contracts; these do not validate a rebuilt image."""

import json
import os
import select
import signal
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest import TestCase

BACKEND = Path(__file__).resolve().parents[1]
VALID_ENV = {
    "DJANGO_SECRET_KEY": "synthetic-settings-test-key-with-over-fifty-characters-12345",
    "POSTGRES_PASSWORD": "synthetic-database-password",
    "POSTGRES_DB": "datalens",
    "POSTGRES_USER": "datalens",
    "POSTGRES_HOST": "db",
    "DJANGO_ALLOWED_HOSTS": "lens.example.test",
    "DJANGO_CSRF_TRUSTED_ORIGINS": "https://lens.example.test",
    "FRONTEND_APP_URL": "https://lens.example.test",
    "DJANGO_EMAIL_BACKEND": "django.core.mail.backends.smtp.EmailBackend",
    "DJANGO_EMAIL_USE_TLS": "true",
}


@contextmanager
def production_environment():
    # A readable placeholder tests settings wiring only, never a TLS handshake.
    with tempfile.TemporaryDirectory() as directory:
        ca_path = Path(directory) / "synthetic-root-ca.pem"
        ca_path.write_text("synthetic CA fixture; not a usable certificate\n")
        yield {**VALID_ENV, "POSTGRES_SSLROOTCERT": str(ca_path)}


class ProductionSettingsTests(TestCase):
    def load_settings(self, overrides=None, removed=(), module="prod"):
        code = f"""
import json
import os
from config.settings import {module} as settings
for name, attr in (
    ('DJANGO_SECRET_KEY', 'SECRET_KEY'),
    ('POSTGRES_PASSWORD', None),
    ('DJANGO_EMAIL_HOST_PASSWORD', 'EMAIL_HOST_PASSWORD'),
    ('MAILTRAP_API_KEY', 'MAILTRAP_API_KEY'),
):
    if name + '_FILE' in os.environ:
        actual = (getattr(settings, attr) if attr
                  else settings.DATABASES['default']['PASSWORD'])
        assert actual == 'synthetic-settings-test-key-with-over-fifty-characters-12345'

options = settings.DATABASES['default'].get('OPTIONS', {{}})
print(json.dumps({{
    'debug': settings.DEBUG,
    'redirect': settings.SECURE_SSL_REDIRECT,
    'session_secure': settings.SESSION_COOKIE_SECURE,
    'csrf_secure': settings.CSRF_COOKIE_SECURE,
    'auth_secure': settings.DATALENS_AUTH_COOKIE_SECURE,
    'proxy': getattr(settings, 'SECURE_PROXY_SSL_HEADER', None),
    'db_host': settings.DATABASES['default'].get('HOST'),
    'email_tls': settings.EMAIL_USE_TLS,
    'email_ssl': settings.EMAIL_USE_SSL,
    'db_sslmode': options.get('sslmode'),
    'db_gssencmode': options.get('gssencmode'),
    'db_timeout': options.get('connect_timeout'),
    'db_ca_matches': (options.get('sslrootcert')
                      == os.environ.get('POSTGRES_SSLROOTCERT')),
}}))
"""
        with production_environment() as fixture:
            env = {"PATH": os.environ["PATH"], **fixture, **(overrides or {})}
            for name in removed:
                env.pop(name, None)
            return subprocess.run(
                [sys.executable, "-c", code],
                cwd=BACKEND,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )

    def test_production_defaults_enforce_https(self):
        result = self.load_settings()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {
                "debug": False,
                "redirect": True,
                "session_secure": True,
                "csrf_secure": True,
                "auth_secure": True,
                "proxy": None,
                "db_sslmode": "verify-full",
                "db_gssencmode": "disable",
                "db_host": "db",
                "email_tls": True,
                "email_ssl": False,
                "db_timeout": 5,
                "db_ca_matches": True,
            },
        )

    def test_required_configuration_cannot_fall_back_to_development(self):
        for name in (*VALID_ENV, "POSTGRES_SSLROOTCERT"):
            with self.subTest(name=name):
                result = self.load_settings(removed=(name,))
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(name, result.stderr)

    def test_postgres_host_rejects_sockets_and_multiple_targets(self):
        for host in (
            "/var/run/postgresql",
            "@abstract",
            "db,/var/run/postgresql",
            "db,other.test",
            "127.0.0.1,::1",
            "db other.test",
            "https://db.test",
            "db:5432",
            "-bad.test",
            "db..test",
        ):
            with self.subTest(host=host):
                result = self.load_settings({"POSTGRES_HOST": host})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("POSTGRES_HOST", result.stderr)

    def test_postgres_host_accepts_single_dns_ipv4_or_ipv6_target(self):
        for host in ("database.example.test", "127.0.0.1", "::1", "2001:db8::1"):
            with self.subTest(host=host):
                result = self.load_settings({"POSTGRES_HOST": host})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["db_host"], host)

    def test_email_backend_rejects_unimportable_or_non_backend_classes(self):
        for backend in (
            "does.not.exist",
            "pathlib.Path",
            "django.core.mail.send_mail",
            "django.core.mail.backends.base.BaseEmailBackend",
        ):
            with self.subTest(backend=backend):
                result = self.load_settings({"DJANGO_EMAIL_BACKEND": backend})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("DJANGO_EMAIL_BACKEND", result.stderr)
                self.assertNotIn("ModuleNotFoundError", result.stderr)
                self.assertNotIn("AttributeError", result.stderr)
                self.assertNotIn(backend, result.stderr)

    def test_custom_delivery_backend_is_validated_without_instantiation(self):
        result = self.load_settings(
            {
                "DJANGO_EMAIL_BACKEND": "tests.email_backend_fixtures.CustomBackend",
                "DJANGO_EMAIL_USE_TLS": "false",
            }
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_smtp_requires_one_valid_transport_security_mode(self):
        for tls, ssl in (
            ("false", "false"),
            ("true", "true"),
            ("typo", "false"),
            ("false", "typo"),
        ):
            with self.subTest(tls=tls, ssl=ssl):
                result = self.load_settings(
                    {
                        "DJANGO_EMAIL_HOST": "smtp.remote.example.test",
                        "DJANGO_EMAIL_USE_TLS": tls,
                        "DJANGO_EMAIL_USE_SSL": ssl,
                    }
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("DJANGO_EMAIL_USE_", result.stderr)

    def test_smtp_accepts_starttls_or_implicit_tls(self):
        for tls, ssl in (("true", "false"), ("false", "true")):
            with self.subTest(tls=tls, ssl=ssl):
                result = self.load_settings(
                    {
                        "DJANGO_EMAIL_HOST": "smtp.remote.example.test",
                        "DJANGO_EMAIL_USE_TLS": tls,
                        "DJANGO_EMAIL_USE_SSL": ssl,
                    }
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["email_tls"], tls == "true")
                self.assertEqual(json.loads(result.stdout)["email_ssl"], ssl == "true")

    def test_postgres_tls_rejects_weak_modes_and_invalid_timeouts(self):
        for name, values in {
            "POSTGRES_SSLMODE": ("disable", "require", "verify-ca", "", "typo"),
            "POSTGRES_CONNECT_TIMEOUT": ("0", "61", "5.5", "", "typo"),
        }.items():
            for value in values:
                with self.subTest(name=name, value=value):
                    result = self.load_settings({name: value})
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(name, result.stderr)

    def test_postgres_tls_accepts_explicit_verified_mode_and_timeout_bounds(self):
        for timeout in ("1", "60"):
            with self.subTest(timeout=timeout):
                result = self.load_settings(
                    {
                        "POSTGRES_SSLMODE": "verify-full",
                        "POSTGRES_CONNECT_TIMEOUT": timeout,
                    }
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["db_timeout"], int(timeout))

    def test_postgres_ca_requires_absolute_readable_nonempty_file(self):
        with tempfile.TemporaryDirectory() as directory:
            empty = Path(directory) / "empty.pem"
            empty.write_text("")
            unreadable = Path(directory) / "unreadable.pem"
            unreadable.write_text("synthetic CA fixture")
            unreadable.chmod(0o000)
            invalid_paths = [
                "relative-ca.pem",
                str(empty),
                str(Path(directory) / "missing.pem"),
                directory,
            ]
            # A root test runner can still read mode-000 files.
            if not os.access(unreadable, os.R_OK):
                invalid_paths.append(str(unreadable))
            inaccessible = Path(directory) / "inaccessible"
            inaccessible.mkdir()
            hidden_ca = inaccessible / "ca.pem"
            hidden_ca.write_text("synthetic CA fixture")
            inaccessible.chmod(0o000)
            if not os.access(inaccessible, os.X_OK):
                invalid_paths.append(str(hidden_ca))
            for path in invalid_paths:
                with self.subTest(path=path):
                    result = self.load_settings({"POSTGRES_SSLROOTCERT": path})
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("POSTGRES_SSLROOTCERT", result.stderr)

    def test_insecure_or_malformed_configuration_is_rejected(self):
        cases = {
            "DJANGO_DEBUG": ("true", "typo"),
            "DJANGO_SECRET_KEY": ("unsafe-dev-only-secret-key", "a" * 60),
            "DJANGO_ALLOWED_HOSTS": ("*", "lens.example.test,*", "https://bad.test"),
            "DJANGO_CSRF_TRUSTED_ORIGINS": (
                "http://lens.example.test",
                "https://*.test",
            ),
            "FRONTEND_APP_URL": (
                "http://lens.example.test",
                "https://user:pass@host.test",
            ),
            "DJANGO_SECURE_SSL_REDIRECT": ("false", "typo"),
            "DJANGO_SESSION_COOKIE_SECURE": ("false",),
            "DJANGO_CSRF_COOKIE_SECURE": ("false",),
            "DATALENS_AUTH_COOKIE_SECURE": ("false",),
            "DATALENS_AUTH_COOKIE_SAMESITE": ("None", "typo"),
            "DJANGO_TRUST_X_FORWARDED_PROTO": ("typo",),
            "DJANGO_EMAIL_BACKEND": (
                "django.core.mail.backends.console.EmailBackend",
                "django.core.mail.backends.filebased.EmailBackend",
                "django.core.mail.backends.locmem.EmailBackend",
                "django.core.mail.backends.dummy.EmailBackend",
            ),
        }
        for name, values in cases.items():
            for value in values:
                with self.subTest(name=name, value=value):
                    result = self.load_settings({name: value})
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(name, result.stderr)

    def test_mailtrap_does_not_require_a_django_delivery_backend(self):
        result = self.load_settings(
            {"MAILTRAP_API_KEY": "synthetic-api-key", "MAILTRAP_USE_SANDBOX": "false"},
            removed=("DJANGO_EMAIL_BACKEND",),
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_mailtrap_requires_explicit_live_delivery_mode(self):
        for mode in (None, "true", "typo"):
            with self.subTest(mode=mode):
                overrides = {"MAILTRAP_API_KEY": "synthetic-api-key"}
                if mode is not None:
                    overrides["MAILTRAP_USE_SANDBOX"] = mode
                result = self.load_settings(overrides)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("MAILTRAP_USE_SANDBOX", result.stderr)

    def test_forwarded_proto_trust_is_explicit(self):
        result = self.load_settings({"DJANGO_TRUST_X_FORWARDED_PROTO": "true"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout)["proxy"], ["HTTP_X_FORWARDED_PROTO", "https"]
        )

    def test_secret_files_and_safe_errors(self):
        names = (
            "DJANGO_SECRET_KEY",
            "POSTGRES_PASSWORD",
            "DJANGO_EMAIL_HOST_PASSWORD",
            "MAILTRAP_API_KEY",
        )
        with tempfile.TemporaryDirectory() as directory:
            secret_path = Path(directory) / "secret"
            for name in names:
                with self.subTest(name=name):
                    secret_path.write_text(VALID_ENV["DJANGO_SECRET_KEY"] + "\n")
                    overrides = {
                        name + "_FILE": str(secret_path),
                        "MAILTRAP_USE_SANDBOX": "false",
                    }
                    result = self.load_settings(overrides, removed=(name,))
                    self.assertEqual(result.returncode, 0, result.stderr)
                    ambiguous = self.load_settings(
                        {**overrides, name: "sensitive-test-value"}
                    )
                    self.assertNotEqual(ambiguous.returncode, 0)
                    self.assertNotIn("sensitive-test-value", ambiguous.stderr)
                    secret_path.write_text("\n")
                    empty = self.load_settings(overrides, removed=(name,))
                    self.assertNotEqual(empty.returncode, 0)
                    secret_path.unlink()
                    missing = self.load_settings(overrides, removed=(name,))
                    self.assertNotEqual(missing.returncode, 0)
                    self.assertNotIn(str(secret_path), missing.stderr)

    def test_dev_and_test_keep_local_defaults(self):
        for module in ("dev", "test"):
            with self.subTest(module=module):
                result = self.load_settings(removed=tuple(VALID_ENV), module=module)
                self.assertEqual(result.returncode, 0, result.stderr)


class BackendProcessTests(TestCase):
    def test_default_command_replaces_shell_and_receives_sigterm(self):
        dockerfile = (BACKEND / "Dockerfile").read_text()
        command = json.loads(
            next(
                line[4:] for line in dockerfile.splitlines() if line.startswith("CMD ")
            )
        )
        command = [arg.replace("/app/", str(BACKEND) + "/") for arg in command]
        with tempfile.TemporaryDirectory() as directory:
            gunicorn = Path(directory) / "gunicorn"
            gunicorn.write_text(
                f"#!{sys.executable}\n"
                "import json, os, signal, sys, time\n"
                "signal.signal(signal.SIGTERM, lambda *_: sys.exit(42))\n"
                "data = {'pid': os.getpid(), 'args': sys.argv[1:]}\n"
                "print(json.dumps(data), flush=True)\n"
                "while True: time.sleep(0.1)\n"
            )
            gunicorn.chmod(0o755)
            for port in (None, "8123"):
                with self.subTest(port=port):
                    env = {"PATH": directory + ":" + os.environ["PATH"]}
                    if port:
                        env["PORT"] = port
                    process = subprocess.Popen(
                        command,
                        cwd=BACKEND,
                        env=env,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        start_new_session=True,
                    )
                    try:
                        self.assertTrue(select.select([process.stdout], [], [], 5)[0])
                        ready = json.loads(process.stdout.readline())
                        self.assertEqual(
                            ready["pid"],
                            process.pid,
                            "Gunicorn must replace the shell to receive Docker SIGTERM",
                        )
                        self.assertEqual(
                            ready["args"],
                            [
                                "--config",
                                "python:config.gunicorn",
                                "config.wsgi:application",
                                "--bind",
                                "[::]:" + (port or "8000"),
                            ],
                        )
                        process.send_signal(signal.SIGTERM)
                        self.assertEqual(process.wait(timeout=5), 42)
                    finally:
                        if process.poll() is None:
                            os.killpg(process.pid, signal.SIGKILL)
                        process.communicate(timeout=5)
