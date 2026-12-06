#!/usr/bin/env python3
"""Fail closed on common candidate-bundle omissions without printing secrets."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
command = ["docker", "compose", "--env-file", str(root / ".env"), "-f", str(root / "docker-compose.yml"), "config", "--format", "json"]
try:
    result = subprocess.run(command, cwd=root, capture_output=True, text=True, check=True)
    config = json.loads(result.stdout)
except (subprocess.CalledProcessError, ValueError, FileNotFoundError):
    sys.exit("Compose configuration failed. Check Docker Compose and .env values.")

errors = []
services = config["services"]
for name in ("backend", "frontend", "postgres"):
    image = services[name]["image"]
    if not re.fullmatch(r"[^\s]+@sha256:[a-fA-F0-9]{64}", image):
        errors.append(f"{name}: image needs a full sha256 digest")
for name, service in services.items():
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
print("Compose and mounted files pass static preflight. Runtime TLS, permissions, roles, backup and browser checks remain.")
