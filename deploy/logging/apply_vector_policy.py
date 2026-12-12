"""Private, serialized Ubuntu/systemd activation of the separately managed policy.

Input is JSON on stdin. Never export subprocess diagnostics or private config text.
"""

import fcntl
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def run(command, **kwargs):
    """Bound every child, including health checks and rollback commands."""
    kwargs.setdefault("capture_output", True)
    return subprocess.run(command, timeout=30, **kwargs)


def private_file(active, text, prefix):
    """Create exclusively with mode 0600 before writing any credential bytes."""
    with tempfile.NamedTemporaryFile(
        mode="w", dir=active.parent, prefix=prefix, suffix=".yaml", delete=False
    ) as output:
        name = Path(output.name)
        try:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        except BaseException:
            name.unlink(missing_ok=True)
            raise
    return name


def build_config(original, payload):
    config = original
    start = config.index("    condition: |\n", config.index("  datalens_only:"))
    end = config.index("  sanitize:", start)
    config = (
        config[:start]
        + "    condition: |\n"
        + "".join("      " + line + "\n" for line in payload["filter"].splitlines())
        + config[end:]
    )
    start = config.index("    source: |\n", config.index("  sanitize:"))
    end = config.index("\nsinks:", start)
    config = (
        config[:start]
        + "    source: |\n"
        + "".join("      " + line + "\n" for line in payload["sanitizer"].splitlines())
        + config[end:]
    )
    config = re.split(r"\ntests:[^\n]*(?:\n|$)", config, maxsplit=1)[0]
    sanitize_start = config.index("  sanitize:")
    source_start = config.index("    source: |", sanitize_start)
    header = config[sanitize_start:source_start]
    header = "\n".join(
        line
        for line in header.split("\n")
        if not line.startswith(("    drop_on_error:", "    drop_on_abort:"))
    )
    config = (
        config[:sanitize_start]
        + header
        + "    drop_on_error: true\n    drop_on_abort: true\n"
        + config[source_start:]
    )
    config += "\ntests: " + json.dumps(payload["tests"]) + "\n"
    # Assert source/checkpoints/sinks/credentials are byte-for-byte preserved.
    assert original.split("transforms:\n", 1)[0] == config.split("transforms:\n", 1)[0]
    assert (
        original.split("\nsinks:\n", 1)[1].split("\ntests:", 1)[0]
        == config.split("\nsinks:\n", 1)[1].split("\ntests:", 1)[0]
    )
    return config


def stable_health():
    deadline = time.monotonic() + 20
    last_pid = None
    stable_since = None
    while time.monotonic() < deadline:
        state = run(
            [
                "systemctl",
                "show",
                "datalens-vector",
                "-p",
                "ActiveState",
                "-p",
                "MainPID",
            ],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        values = dict(line.split("=", 1) for line in state.splitlines() if "=" in line)
        pid = values.get("MainPID", "0")
        if values.get("ActiveState") == "active" and pid != "0":
            if pid != last_pid:
                last_pid, stable_since = pid, time.monotonic()
            if time.monotonic() - stable_since >= 3:
                return True
        else:
            last_pid, stable_since = None, None
        time.sleep(0.5)
    return False


def pipeline_probe():
    marker = (
        "datalens-probe-"
        + str(int(time.time()))
        + "-"
        + str(secrets.randbelow(1000000))
    )
    run(
        ["logger", "--journald"],
        input="MESSAGE=" + marker + "\nSYSLOG_IDENTIFIER=datalens-probe\nPRIORITY=6\n",
        text=True,
        check=True,
    )
    run(["journalctl", "--sync"], check=True)
    for _ in range(25):
        response = run(
            [
                "curl",
                "--noproxy",
                "127.0.0.1",
                "--silent",
                "--fail",
                "--max-time",
                "5",
                "--netrc-file",
                "/srv/datalens-ops/secrets/victorialogs.netrc",
                "--get",
                "--data-urlencode",
                'query=marker:="' + marker + '" | stats count() as n',
                "http://127.0.0.1:9428/select/logsql/query",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if response.returncode == 0:
            rows = [json.loads(line) for line in response.stdout.splitlines() if line]
            if any(int(row.get("n", 0)) > 0 for row in rows):
                return marker
        time.sleep(1)
    return None


def activate(payload, active, installer):
    original = active.read_text()
    installer_hash = hashlib.sha256(installer.read_bytes()).hexdigest()
    config = build_config(original, payload)
    candidate = None
    swapped = False
    results = []
    try:
        candidate = private_file(active, config, "vector-runtime.candidate-")
        for command in (
            ["vector", "validate", "--no-environment", str(candidate)],
            ["vector", "test", str(candidate)],
        ):
            result = run(command, capture_output=True, text=True, check=False)
            results.append({"check": command[1], "returncode": result.returncode})
            if result.returncode:
                return {"installed": False, "validation": results}
        backup = private_file(active, original, "vector-runtime.before-structured-")
        os.replace(candidate, active)
        swapped = True
        restart = run(
            ["systemctl", "restart", "datalens-vector"],
            capture_output=True,
            check=False,
        )
        healthy = restart.returncode == 0 and stable_health()
        marker = pipeline_probe() if healthy else None
        if not healthy or marker is None:
            raise RuntimeError("Activation did not verify")
        if hashlib.sha256(installer.read_bytes()).hexdigest() != installer_hash:
            raise RuntimeError("Installer changed")
        return {
            "installed": True,
            "active": str(active),
            "backup": str(backup),
            "previous_hash": hashlib.sha256(original.encode()).hexdigest(),
            "active_hash": hashlib.sha256(config.encode()).hexdigest(),
            "installer_unchanged": True,
            "source_and_sink_unchanged": True,
            "fail_closed": True,
            "validation": results,
            "unit_tests": len(payload["tests"]),
            "stable_service_health": True,
            "sink_probe_marker": marker,
        }
    except Exception:
        # TimeoutExpired/output and other exception messages can contain credentials.
        report = {"installed": False, "validation": results}
        if swapped:
            restored = False
            recovered = False
            rollback_code = None
            restore = None
            try:
                restore = private_file(active, original, "vector-runtime.restore-")
                os.replace(restore, active)
                restored = True
                rollback = run(
                    ["systemctl", "restart", "datalens-vector"],
                    check=False,
                    capture_output=True,
                )
                rollback_code = rollback.returncode
                recovered = rollback_code == 0 and stable_health()
            except Exception:
                pass
            finally:
                if restore is not None:
                    restore.unlink(missing_ok=True)
            report.update(
                {
                    "configuration_restored": restored,
                    "rollback_restart_returncode": rollback_code,
                    "rollback_service_healthy": recovered,
                }
            )
        return report
    finally:
        if candidate is not None:
            candidate.unlink(missing_ok=True)


def main():
    active = Path("/srv/datalens-ops/secrets/vector-runtime.yaml")
    installer = Path("/usr/local/sbin/datalens-ops")
    lock_fd = None
    try:
        # Keep this inode: unlinking the lock could allow a third concurrent owner.
        lock_fd = os.open(
            active.with_suffix(".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600
        )
        os.fchmod(lock_fd, 0o600)
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        report = activate(json.load(sys.stdin), active, installer)
    except Exception:
        report = {"installed": False}
    try:
        # Hold the lock through result publication and all configuration access.
        print(json.dumps(report))
    finally:
        if lock_fd is not None:
            os.close(lock_fd)
    return 0 if report["installed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
