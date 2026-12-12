#!/usr/bin/env python3
"""Fail closed on common candidate-bundle omissions without printing secrets."""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "--override",
    action="append",
    type=Path,
    help="Explicit override file, in deployment merge order; repeatable",
)
args = parser.parse_args()
# Match automatic discovery when operators use `docker compose up` in this bundle.
if args.override is None:
    overrides = [
        root / name
        for name in (
            "docker-compose.override.yml",
            "docker-compose.override.yaml",
            "compose.override.yml",
            "compose.override.yaml",
        )
        if (root / name).exists()
    ]
    if len(overrides) > 1:
        sys.exit(
            "Multiple Compose overrides found; pass --override in deployment order."
        )
else:
    overrides = args.override
command = [
    "docker",
    "compose",
    "--env-file",
    str(root / ".env"),
    "-f",
    str(root / "docker-compose.yml"),
]
for override in overrides:
    command.extend(["-f", str(override.resolve())])
command.extend(["--profile", "migration", "config", "--format", "json"])

try:
    result = subprocess.run(
        command, cwd=root, capture_output=True, text=True, check=True
    )
    config = json.loads(result.stdout)
except (subprocess.CalledProcessError, ValueError, FileNotFoundError):
    sys.exit("Compose configuration failed. Check Docker Compose and .env values.")

errors = []
services = config["services"]
for name in ("backend", "frontend", "postgres"):
    image = services[name]["image"]
    if not re.fullmatch(r"(?:[^\s]+@)?sha256:[a-fA-F0-9]{64}", image):
        errors.append(f"{name}: image needs a full sha256 digest")
for name, service in services.items():
    if (
        name in {"backend", "frontend", "postgres"}
        and service.get("entrypoint") is not None
    ):
        errors.append(f"{name}: source-output supervisor must not be bypassed")
    if name == "migrate" and service.get("entrypoint") != [
        "/usr/local/bin/datalens-log",
        "backend",
        "--",
        "python",
        "manage.py",
    ]:
        errors.append("migrate: source-output supervisor is required")
    expected_logging = {"driver": "journald", "options": {"tag": f"datalens-{name}"}}
    if (
        name in {"backend", "frontend", "postgres", "migrate"}
        and service.get("logging") != expected_logging
    ):
        errors.append(f"{name}: expected journald with only tag=datalens-{name}")
    for mount in service.get("volumes", []):
        if mount["type"] != "bind":
            continue
        path = Path(mount["source"])
        if not path.is_file():
            errors.append(f"{name}: missing bind-mounted file: {path}")
        elif not os.access(path, os.R_OK):
            errors.append(f"{name}: unreadable bind-mounted file: {path}")
        elif path.stat().st_size == 0:
            errors.append(f"{name}: empty bind-mounted file: {path}")
if errors:
    sys.exit("Preflight failed:\n" + "\n".join(errors))
print(
    "Compose and mounted files pass static preflight. "
    "Runtime TLS, permissions, roles, backup and browser checks remain."
)
