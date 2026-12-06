"""Validate resolved Compose data without displaying any secret values."""

import ipaddress
import re
from urllib.parse import urlsplit


class DeploymentError(Exception):
    """Only deliberately safe messages may be raised in this exception."""


def require(condition, message):
    if not condition:
        raise DeploymentError(message)


def validate(config):
    require(isinstance(config, dict), "Compose configuration must be an object.")
    require(
        re.fullmatch(r"[a-z0-9][a-z0-9_-]*", str(config.get("name", ""))),
        "COMPOSE_PROJECT_NAME must be a valid nonempty project name.",
    )
    meta = config.get("x-deployment", {})
    require(
        meta.get("mode") == "http-test",
        "DEPLOYMENT_MODE must be http-test; production HTTPS support is pending.",
    )
    try:
        timeout = int(meta.get("startup_timeout", 120))
    except (TypeError, ValueError):
        raise DeploymentError("STARTUP_TIMEOUT must be an integer.") from None
    require(1 <= timeout <= 600, "STARTUP_TIMEOUT must be between 1 and 600 seconds.")
    services = config.get("services", {})
    require(
        set(services) == {"frontend", "backend", "postgres"},
        "Compose must define only frontend, backend and postgres services.",
    )
    for name, service in services.items():
        require(
            service.get("image") and not service.get("build"),
            name + ": a prebuilt image is required; builds are not allowed.",
        )
        require(
            not service.get("privileged") and not service.get("container_name"),
            name + ": privileged/fixed-name containers are not supported.",
        )
    require(
        not services["backend"].get("ports") and not services["postgres"].get("ports"),
        "Backend and PostgreSQL ports must not be published.",
    )
    volume = config.get("volumes", {}).get("postgres_data", {})
    require(
        not volume.get("external")
        and volume.get("name") == config["name"] + "_postgres_data",
        "The database volume must be the project-owned postgres_data volume; external/custom volumes are not supported.",
    )
    mounts = services["postgres"].get("volumes", [])
    require(
        len(mounts) == 1
        and mounts[0].get("type") == "volume"
        and mounts[0].get("source") == "postgres_data"
        and mounts[0].get("target") == "/var/lib/postgresql",
        "The database volume must mount postgres_data at /var/lib/postgresql.",
    )
    env = services["backend"].get("environment", {})
    db_env = services["postgres"].get("environment", {})
    required = [
        "POSTGRES_DB",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_HOST",
        "POSTGRES_PORT",
        "DJANGO_SECRET_KEY",
        "DJANGO_SETTINGS_MODULE",
        "DJANGO_ALLOWED_HOSTS",
        "DJANGO_CSRF_TRUSTED_ORIGINS",
        "FRONTEND_APP_URL",
    ]
    for key in required:
        require(
            isinstance(env.get(key), str) and bool(env[key].strip()),
            key + " must be set.",
        )
    for key, minimum in [("POSTGRES_PASSWORD", 16), ("DJANGO_SECRET_KEY", 50)]:
        value = env[key]
        require(
            len(value) >= minimum
            and not any(
                marker in value.lower()
                for marker in [
                    "replace-with",
                    "change-me",
                    "changeme",
                    "unsafe-dev",
                    "your-secret",
                ]
            ),
            key
            + " must be a non-placeholder value with at least "
            + str(minimum)
            + " characters.",
        )
    for key in ["POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"]:
        require(
            env.get(key) == db_env.get(key),
            key + " must match between backend and postgres.",
        )
    require(
        env["POSTGRES_HOST"] == "postgres" and env["POSTGRES_PORT"] == "5432",
        "POSTGRES_HOST/POSTGRES_PORT must target the private postgres service.",
    )
    require(
        env["DJANGO_SETTINGS_MODULE"] == "config.settings.base",
        "DJANGO_SETTINGS_MODULE must be config.settings.base for this current-image test bundle.",
    )
    for key in [
        "DJANGO_DEBUG",
        "DJANGO_SESSION_COOKIE_SECURE",
        "DJANGO_CSRF_COOKIE_SECURE",
        "DATALENS_AUTH_COOKIE_SECURE",
        "DJANGO_SECURE_SSL_REDIRECT",
    ]:
        require(
            str(env.get(key, "")).lower() == "false",
            key + " must explicitly be false for this HTTP test bundle.",
        )
    require(
        env.get("DJANGO_EMAIL_BACKEND")
        == "django.core.mail.backends.dummy.EmailBackend",
        "DJANGO_EMAIL_BACKEND must disable email in the test bundle.",
    )
    try:
        url = urlsplit(env["FRONTEND_APP_URL"])
        port = 80 if url.port is None else url.port
        host = url.hostname
    except ValueError:
        raise DeploymentError(
            "FRONTEND_APP_URL / FRONTEND_URL must be a valid HTTP origin."
        ) from None
    require(
        url.scheme == "http"
        and host
        and 1 <= port <= 65535
        and not url.username
        and not url.password
        and url.path in ("", "/")
        and not url.query
        and not url.fragment
        and host not in ("0.0.0.0", "::", "server-ip-or-dns")
        and "replace" not in host,
        "FRONTEND_APP_URL / FRONTEND_URL must be a browser-accessible HTTP origin, without credentials or a path.",
    )
    try:
        ip = ipaddress.ip_address(host)
        valid_host = ip.version == 4
        loopback = ip.is_loopback
    except ValueError:
        valid_host = bool(
            re.fullmatch(
                r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*",
                host,
            )
        )
        loopback = host == "localhost"
    require(
        valid_host,
        "FRONTEND_APP_URL / FRONTEND_URL must use a valid IPv4 address or DNS hostname.",
    )
    hosts = [v.strip() for v in env["DJANGO_ALLOWED_HOSTS"].split(",")]
    require(
        "*" not in hosts and all(h in hosts for h in [host, "localhost", "127.0.0.1"]),
        "DJANGO_ALLOWED_HOSTS must include the frontend hostname, localhost and 127.0.0.1; wildcards are not supported.",
    )
    origin = env["FRONTEND_APP_URL"].rstrip("/")
    require(
        origin in [v.strip() for v in env["DJANGO_CSRF_TRUSTED_ORIGINS"].split(",")],
        "DJANGO_CSRF_TRUSTED_ORIGINS must include the exact FRONTEND_URL origin and port.",
    )
    ports = services["frontend"].get("ports", [])
    require(
        len(ports) == 1 and ports[0].get("target") == 80,
        "FRONTEND_PORT must publish the current frontend container port 80 only.",
    )
    try:
        published = int(ports[0]["published"])
    except (KeyError, TypeError, ValueError):
        raise DeploymentError("FRONTEND_PORT must be a single numeric port.") from None
    require(
        1 <= published <= 65535 and published == port,
        "FRONTEND_PORT must match the port in FRONTEND_URL.",
    )
    bind = ports[0].get("host_ip", "0.0.0.0")
    require(
        bind in ("0.0.0.0", "127.0.0.1") or bind == host,
        "FRONTEND_BIND must be a local IPv4 address or 0.0.0.0.",
    )
    require(
        bind != "127.0.0.1" or loopback,
        "FRONTEND_BIND is loopback-only but FRONTEND_URL is a LAN hostname/address.",
    )
    return {
        "url": origin,
        "timeout": timeout,
        "port": port,
        "bind": bind,
        "project": config["name"],
        "volume": volume["name"],
        "volume_directory": volume.get("labels", {}).get(
            "io.kwdt.datalens.deployment-directory"
        ),
        "images": [services[n]["image"] for n in ["postgres", "backend", "frontend"]],
    }
