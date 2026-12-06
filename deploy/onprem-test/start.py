"""Operator-driven startup for the existing image-only Ubuntu rehearsal stack."""

import argparse
import fcntl
import json
import os
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

from validate import DeploymentError, require, validate

ROOT = Path(__file__).resolve().parent


def run(args, env, message, timeout=30):
    try:
        with subprocess.Popen(
            args,
            env=env,
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        ) as process:
            try:
                output, _errors = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                # Docker launches Compose as a plugin child. Stop both clients;
                # daemon-owned containers remain intact and the migration name guards retries.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.communicate()
                raise
            returncode = process.returncode
    except subprocess.TimeoutExpired:
        raise DeploymentError(
            message + " Timed out; existing containers/data were left in place."
        ) from None
    except OSError:
        raise DeploymentError(
            message + " Check executable availability and permissions."
        ) from None
    require(
        returncode == 0,
        message + " Command output is suppressed to protect credentials.",
    )
    return output


def safe_json(output, message):
    try:
        return json.loads(output)
    except (ValueError, TypeError):
        raise DeploymentError(message) from None


def docker_environment():
    # Compose's explicit .env is authoritative, not inherited application variables.
    allowed = [
        "PATH",
        "HOME",
        "USER",
        "TMPDIR",
        "LANG",
        "LC_ALL",
        "DOCKER_HOST",
        "DOCKER_CONTEXT",
        "DOCKER_CONFIG",
        "DOCKER_TLS_VERIFY",
        "DOCKER_CERT_PATH",
        "XDG_RUNTIME_DIR",
        "SSH_AUTH_SOCK",
    ]
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env["DATALENS_DEPLOYMENT_DIRECTORY"] = str(ROOT)
    return env


def check_ownership(details, env):
    require(
        details["volume_directory"] == str(ROOT),
        "The database volume deployment-directory label must match this bundle.",
    )
    ids = run(
        [
            "docker",
            "ps",
            "-a",
            "--filter",
            "label=com.docker.compose.project=" + details["project"],
            "--format",
            "{{.ID}}",
        ],
        env,
        "Cannot inspect existing project containers.",
    ).splitlines()
    for cid in ids:
        info = safe_json(
            run(
                [
                    "docker",
                    "inspect",
                    "--format",
                    '{"labels":{{json .Config.Labels}},"mounts":{{json .Mounts}}}',
                    cid,
                ],
                env,
                "Cannot inspect project ownership.",
            ),
            "Cannot decode project ownership.",
        )
        labels = info.get("labels") or {}
        require(
            labels.get("com.docker.compose.project.working_dir") == str(ROOT)
            and labels.get("com.docker.compose.project.config_files")
            == str(ROOT / "docker-compose.yml"),
            "COMPOSE_PROJECT_NAME belongs to another deployment folder. Choose a new project name; no services were changed.",
        )
        if labels.get("com.docker.compose.service") == "postgres":
            require(
                any(
                    m.get("Type") == "volume"
                    and m.get("Name") == details["volume"]
                    and m.get("Destination") == "/var/lib/postgresql"
                    for m in info.get("mounts", [])
                ),
                "Existing PostgreSQL volume does not match this deployment; no services were changed.",
            )
    names = run(
        ["docker", "volume", "ls", "--format", "{{.Name}}"],
        env,
        "Cannot inspect existing database volumes.",
    ).splitlines()
    if details["volume"] in names:
        labels = (
            safe_json(
                run(
                    [
                        "docker",
                        "volume",
                        "inspect",
                        "--format",
                        "{{json .Labels}}",
                        details["volume"],
                    ],
                    env,
                    "Cannot inspect database volume ownership.",
                ),
                "Cannot decode database volume ownership.",
            )
            or {}
        )
        require(
            labels.get("com.docker.compose.project") == details["project"]
            and labels.get("com.docker.compose.volume") == "postgres_data",
            "Existing database volume belongs to another project; no services were changed.",
        )
        directory = labels.get("io.kwdt.datalens.deployment-directory")
        require(
            directory == str(ROOT),
            "Existing database volume has different or unproven deployment-folder ownership. Do not adopt it automatically.",
        )
    migration_name = details["project"] + "-migrate"
    existing = run(
        [
            "docker",
            "ps",
            "-a",
            "--filter",
            "name=^/" + migration_name + "$",
            "--format",
            "{{.Names}}",
        ],
        env,
        "Cannot inspect existing migration containers.",
    ).strip()
    require(
        not existing,
        "A migration container already exists for this project. Inspect its state before retrying; no new migration or service startup was attempted.",
    )


def check_port(details, compose, env):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind((details["bind"], details["port"]))
        return
    except OSError:
        pass
    cid = run(
        compose + ["ps", "-q", "frontend"], env, "Cannot inspect the existing frontend."
    ).strip()
    if cid:
        require(
            len(cid.splitlines()) == 1,
            "Multiple frontend containers are not supported by this startup script.",
        )
        ports = safe_json(
            run(
                [
                    "docker",
                    "inspect",
                    "--format",
                    "{{json .NetworkSettings.Ports}}",
                    cid,
                ],
                env,
                "Cannot check the existing frontend port.",
            ),
            "Cannot decode frontend port information.",
        )
        if any(
            v.get("HostPort") == str(details["port"])
            and v.get("HostIp") == details["bind"]
            for v in ports.get("80/tcp", []) or []
        ):
            return
    raise DeploymentError(
        "FRONTEND_PORT/FRONTEND_BIND is unavailable; choose a free port/address or stop its owning service."
    )


def ready(url, timeout, bind):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = subprocess.run(
                [sys.executable, "-B", str(ROOT / "probe.py"), url, bind],
                capture_output=True,
                timeout=max(0.1, deadline - time.monotonic()),
                check=False,
            )
            if result.returncode == 0:
                return
        except (OSError, subprocess.TimeoutExpired):
            pass
        time.sleep(min(1, max(0, deadline - time.monotonic())))
    raise DeploymentError(
        "Frontend/API readiness failed. Check service status, host firewall, FRONTEND_URL and Django host settings."
    )


def start(check=False):
    for name in ["docker-compose.yml", "nginx.conf", "probe.py", ".env"]:
        require(
            (ROOT / name).is_file(),
            name
            + " is missing; copy the complete deployment bundle and configure .env.",
        )
    env_path = ROOT / ".env"
    require(
        stat.S_IMODE(env_path.stat().st_mode) & 0o077 == 0,
        ".env permissions are too open; run chmod 600 .env.",
    )
    require(
        env_path.stat().st_size > 0 and os.access(env_path, os.R_OK),
        ".env must be readable and nonempty.",
    )
    require(
        shutil.which("docker"),
        "Docker CLI is missing. Install Docker Engine and the Compose plugin.",
    )
    with (ROOT / ".start.lock").open("a") as lock:
        os.chmod(ROOT / ".start.lock", 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise DeploymentError(
                "Another startup/check is already running for this deployment folder."
            ) from None
        env = docker_environment()
        require(
            not env.get("DOCKER_HOST") and not env.get("DOCKER_CONTEXT"),
            "This launcher requires the local Docker daemon; unset DOCKER_HOST and DOCKER_CONTEXT.",
        )
        run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            env,
            "Docker daemon is unavailable or access is denied.",
        )
        platform = run(
            ["docker", "info", "--format", "{{.OSType}}/{{.Architecture}}"],
            env,
            "Cannot inspect Docker daemon platform.",
        ).strip()
        require(
            platform in {"linux/x86_64", "linux/amd64"},
            "The local Docker daemon must be Linux AMD64.",
        )
        run(
            ["docker", "compose", "version", "--short"],
            env,
            "Docker Compose v2 or newer is required.",
        )
        up_help = run(
            ["docker", "compose", "up", "--help"],
            env,
            "Cannot inspect Docker Compose up capabilities.",
        )
        run_help = run(
            ["docker", "compose", "run", "--help"],
            env,
            "Cannot inspect Docker Compose run capabilities.",
        )
        up_options = set(re.findall(r"--[a-z][a-z-]*", up_help))
        run_options = set(re.findall(r"--[a-z][a-z-]*", run_help))
        for option in ("--wait", "--wait-timeout", "--pull", "--no-build"):
            require(option in up_options, "Docker Compose up lacks " + option + ".")
        for option in ("--pull", "--name", "--rm", "--no-deps"):
            require(option in run_options, "Docker Compose run lacks " + option + ".")
        compose = [
            "docker",
            "compose",
            "--project-directory",
            str(ROOT),
            "--env-file",
            str(env_path),
            "-f",
            str(ROOT / "docker-compose.yml"),
        ]
        config = safe_json(
            run(
                compose + ["config", "--format", "json"],
                env,
                "Compose configuration is invalid. Check required .env keys against .env.example.",
            ),
            "Compose did not produce valid configuration JSON.",
        )
        details = validate(config)
        check_ownership(details, env)
        for image in details["images"]:
            arch = run(
                ["docker", "image", "inspect", "--format", "{{.Architecture}}", image],
                env,
                "A required image is missing. Explicitly pull/import the configured images before startup.",
            ).strip()
            require(
                arch == "amd64",
                "The configured images must be AMD64 images for this Ubuntu deployment.",
            )
        check_port(details, compose, env)
        print(
            "Preflight passed: files, protected .env, Docker/Compose, image availability and browser settings.",
            flush=True,
        )
        print("Mode: HTTP TEST ONLY; production hardening remains pending.", flush=True)
        if check:
            return
        timeout = details["timeout"]
        up = [
            "up",
            "-d",
            "--no-build",
            "--pull",
            "never",
            "--wait",
            "--wait-timeout",
            str(timeout),
        ]
        print("Starting PostgreSQL and waiting for its health check...", flush=True)
        run(
            compose + up + ["postgres"], env, "PostgreSQL startup failed.", timeout + 30
        )
        print("Running database migrations once...", flush=True)
        run(
            compose
            + [
                "run",
                "--pull",
                "never",
                "--name",
                details["project"] + "-migrate",
                "--rm",
                "--no-deps",
                "-T",
                "backend",
                "python",
                "manage.py",
                "migrate",
                "--noinput",
            ],
            env,
            "Database migrations failed. Application startup was stopped; the database volume is preserved.",
            timeout,
        )
        print(
            "Starting backend and frontend; waiting for container health...", flush=True
        )
        run(
            compose + up + ["backend", "frontend"],
            env,
            "Application service startup/health check failed.",
            timeout + 30,
        )
        # Validate/reload configuration after startup; dynamic DNS handles independent backend replacements.
        run(
            compose + ["exec", "-T", "frontend", "nginx", "-t"],
            env,
            "Frontend Nginx configuration validation failed.",
        )
        run(
            compose + ["exec", "-T", "frontend", "nginx", "-s", "reload"],
            env,
            "Frontend Nginx reload failed.",
        )
        query = 'from django.db import connection; c=connection.cursor(); c.execute("SELECT 1"); assert c.fetchone()==(1,)'
        run(
            compose
            + ["exec", "-T", "backend", "python", "manage.py", "shell", "-c", query],
            env,
            "Authenticated backend database query failed.",
            timeout,
        )
        ready(details["url"], timeout, details["bind"])
        print(
            "All services are ready; authenticated database access and frontend/API probes passed.",
            flush=True,
        )
        print("Frontend URL: " + details["url"] + "/login", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="validate prerequisites/configuration/images without starting services",
    )
    args = parser.parse_args()
    try:
        start(args.check)
    except DeploymentError as error:
        print("ERROR: " + str(error), file=sys.stderr)
        return 1
    except (OSError, TypeError, KeyError, AttributeError, ValueError):
        # No tracebacks containing resolved config/credentials on unexpected input.
        print(
            "ERROR: Cannot read or validate the deployment. Check file permissions and configuration types.",
            file=sys.stderr,
        )
        return 1
    except KeyboardInterrupt:
        print(
            "Startup interrupted. Existing containers and data were left in place.",
            file=sys.stderr,
        )
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
