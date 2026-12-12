"""Validate effective Compose merges using synthetic, non-secret fixtures."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(
    shutil.which("docker"), "Docker Compose CLI required (no daemon needed)"
)
class ComposeLoggingTests(unittest.TestCase):
    def test_journald_is_durable_with_and_without_installer_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            values = {}
            for line in (
                (ROOT / "deploy/production/.env.example").read_text().splitlines()
            ):
                if line and not line.startswith("#"):
                    key, value = line.split("=", 1)
                    if key.endswith("_IMAGE"):
                        value = "example.test/fixture@sha256:" + "a" * 64
                    if key.endswith("_PATH"):
                        value = str(root / key)
                        Path(value).write_text("synthetic fixture\n")
                    values[key] = value
            env_file = root / "fixture.env"
            env_file.write_text("\n".join(f"{k}={v}" for k, v in values.items()))
            override = root / "logging.override.yml"
            override.write_text(
                "services:\n"
                + "".join(
                    f"  {service}:\n    logging:\n      driver: journald\n"
                    f"      options: !override\n        tag: datalens-{service}\n"
                    for service in ("backend", "frontend", "postgres")
                )
            )
            for with_override in (False, True):
                with self.subTest(installer_override=with_override):
                    command = [
                        "docker",
                        "compose",
                        "--env-file",
                        str(env_file),
                        "-f",
                        str(ROOT / "deploy/production/docker-compose.yml"),
                    ]
                    if with_override:
                        command += ["-f", str(override)]
                    result = subprocess.run(
                        command
                        + ["--profile", "migration", "config", "--format", "json"],
                        check=False,
                        capture_output=True,
                        text=True,
                        timeout=20,
                        env={"PATH": os.environ["PATH"]},
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    services = json.loads(result.stdout)["services"]
                    for name in ("backend", "frontend", "postgres", "migrate"):
                        self.assertEqual(
                            services[name]["logging"],
                            {
                                "driver": "journald",
                                "options": {"tag": "datalens-" + name},
                            },
                        )
                    self.assertNotIn("ports", services["backend"])
                    self.assertNotIn("ports", services["postgres"])
                    self.assertEqual(
                        services["backend"]["environment"]["DATALENS_TRUST_REQUEST_ID"],
                        "true",
                    )
                    command = services["postgres"]["command"]
                    for flag in (
                        "log_statement=none",
                        "log_min_error_statement=panic",
                        "log_parameter_max_length_on_error=0",
                        "logging_collector=off",
                    ):
                        self.assertIn(flag, command)
            bundle = root / "bundle"
            bundle.mkdir()
            for filename in (
                "check.py",
                "docker-compose.yml",
                "pg_hba.conf",
                "nginx-https.conf",
            ):
                shutil.copyfile(
                    ROOT / "deploy/production" / filename, bundle / filename
                )
            shutil.copyfile(env_file, bundle / ".env")
            shutil.copyfile(override, bundle / "docker-compose.override.yml")
            check = subprocess.run(
                [os.sys.executable, str(bundle / "check.py")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(check.returncode, 0, check.stderr)
            (bundle / ".env").write_text(
                env_file.read_text().replace("example.test/fixture@sha256:", "sha256:")
            )
            local_id_check = subprocess.run(
                [os.sys.executable, str(bundle / "check.py")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(local_id_check.returncode, 0, local_id_check.stderr)
            shutil.copyfile(env_file, bundle / ".env")
            for service in ("backend", "frontend", "postgres", "migrate"):
                with self.subTest(entrypoint_bypass=service):
                    (bundle / "docker-compose.override.yml").write_text(
                        f"services:\n  {service}:\n    entrypoint: [python]\n"
                    )
                    result = subprocess.run(
                        [os.sys.executable, str(bundle / "check.py")],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("source-output", result.stderr)
            (bundle / "docker-compose.override.yml").write_text(
                "services:\n  backend:\n"
                "    logging: !override\n      driver: json-file\n"
            )
            check = subprocess.run(
                [os.sys.executable, str(bundle / "check.py")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(check.returncode, 0)
            self.assertIn("expected journald", check.stderr)
            self.assertNotIn("synthetic fixture", check.stderr)
