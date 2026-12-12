"""Verify source capture on a built image with synthetic startup faults only."""

import argparse
import json
import subprocess
from pathlib import Path

CANARY = "PRIVATE_CANARY-beneficiary@example.test"
CATALOG = json.loads(
    (
        Path(__file__).resolve().parents[2] / "deploy/logging/native/contract.json"
    ).read_text()
)


def verify(service, image):
    inspected = subprocess.run(
        ["docker", "image", "inspect", image],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    config = json.loads(inspected.stdout)[0]["Config"]
    assert config["Entrypoint"][:3] == ["/usr/local/bin/datalens-log", service, "--"], (
        "Source entrypoint missing"
    )
    assert config["User"] not in {"", "0", "root", "0:0"}, "Privileged runtime"
    command = ["docker", "run", "--rm", "--network", "none"]
    if service == "backend":
        command += ["-e", "GUNICORN_CMD_ARGS=--workers=" + CANARY, image]
    elif service == "frontend":
        command += [image, "-c", "/" + CANARY]
    else:
        command += [
            "-e",
            "POSTGRES_PASSWORD=synthetic-fixture-only",
            image,
            "postgres",
            "-c",
            "log_min_messages=" + CANARY,
        ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=90)
    assert result.returncode != 0, "Fault did not fail"
    raw = result.stdout + result.stderr
    assert CANARY not in raw, "Native source canary escaped"
    records = [json.loads(line) for line in raw.splitlines()]
    assert records, "No failure diagnostic"
    for record in records:
        assert record["schema_version"] == 1 and record["service"] == service
        assert record["message"] == CATALOG["messages"][record["event"]]
    return {
        "service": service,
        "source_entrypoint": True,
        "unprivileged": True,
        "native_fault_exit": result.returncode,
        "source_records": len(records),
        "source_privacy": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("service", choices=["backend", "frontend", "postgres"])
    parser.add_argument("image")
    args = parser.parse_args()
    print(json.dumps(verify(args.service, args.image)))
