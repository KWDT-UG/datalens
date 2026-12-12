"""Validate image metadata rendering without building or publishing images."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which("node"), "Node is required for image metadata checks")
class LoggingMetadataTests(unittest.TestCase):
    def test_metadata_is_json_safe_and_rejects_injected_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "metadata.conf"
            for version, valid in (
                ("v1.2.3", True),
                ("", True),
                ("bad';} injected", False),
            ):
                with self.subTest(version=version):
                    result = subprocess.run(
                        [
                            "node",
                            str(ROOT / "frontend/scripts/logging-metadata.mjs"),
                            str(output),
                        ],
                        env={
                            **os.environ,
                            "APP_VERSION": version,
                            "DATALENS_ENVIRONMENT": "test",
                        },
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(result.returncode == 0, valid, result.stderr)
                    if valid:
                        self.assertIn(
                            '"v1.2.3"' if version else 'default ""', output.read_text()
                        )
                        self.assertIn("default 'test'", output.read_text())
