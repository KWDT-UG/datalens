"""Generate Vector-native regression tests; contains synthetic canaries only."""

import json
from pathlib import Path

from build_policy import render

HERE = Path(__file__).resolve().parent
CANARY = "sensitive-canary-person@example.test"
BASE = {
    "schema_version": 1,
    "service": "backend",
    "component": "django",
    "environment": "test",
    "version": "logging-vm-check",
    "event": "http.request.completed",
    "message": CANARY,
    "timestamp": "2026-12-11T20:00:00Z",
    "request_id": "a" * 32,
    "method": "GET",
    "route": "api/v1/communities/$",
    "status_code": 200,
    "duration_ms": 12.5,
    "body": {"name": CANARY},
    "Authorization": CANARY,
    "stack": [{"file": CANARY}],
}


def configuration():
    tests = []

    def add(
        name,
        payload,
        assertions,
        container="datalens-troubleshooting-backend-1",
        ident=None,
    ):
        fields = {
            "CONTAINER_NAME": container,
            "message": payload if isinstance(payload, str) else json.dumps(payload),
            "PRIORITY": "6",
            "timestamp": "2026-12-11T20:00:00Z",
        }
        if ident:
            fields["SYSLOG_IDENTIFIER"] = ident
        source = 'assert!(!contains(encode_json(.), "sensitive-canary"))\n'
        source += (
            "assert!(!exists(.Authorization) && !exists(.body) "
            "&& !exists(.stack) && !exists(.CONTAINER_NAME))\n"
        )
        source += assertions
        tests.append(
            {
                "name": name,
                "inputs": [
                    {"insert_at": "datalens_only", "type": "log", "log_fields": fields}
                ],
                "outputs": [
                    {
                        "extract_from": "sanitize",
                        "conditions": [{"type": "vrl", "source": source}],
                    }
                ],
            }
        )

    add(
        "valid request and fixed message",
        BASE,
        'assert_eq!(.request_id, "' + "a" * 32 + '")\n'
        'assert_eq!(.route, "api/v1/communities/$")\n'
        'assert_eq!(.message, "HTTP request completed.")\n'
        "assert_eq!(.duration_ms, 12.5)",
    )
    for field, value in (
        ("request_id", CANARY),
        ("route", "/members/" + CANARY),
        ("error_type", CANARY),
        ("environment", CANARY),
        ("version", CANARY),
        ("method", CANARY),
        ("status_code", "200"),
    ):
        add(
            "reject invalid " + field,
            {**BASE, field: value},
            "assert!(!exists(." + field + "))",
        )
    for label, values in (
        ("schema", {"schema_version": 99}),
        ("unknown event", {"event": CANARY}),
        ("service spoof", {"service": "frontend"}),
        ("component spoof", {"component": "nginx"}),
    ):
        add(
            "reject " + label,
            {**BASE, **values},
            'assert_eq!(.event, "process.output")\nassert!(!exists(.request_id))',
        )
    for raw in (
        "{malformed " + CANARY,
        "42",
        '["' + CANARY + '"]',
        "first line\n" + CANARY,
    ):
        add(
            "malformed input " + str(len(tests)),
            raw,
            'assert_eq!(.event, "process.output")',
        )
    for version in (
        "v1.2.3-beta.1",
        "v1.2.3-rc.2.1",
        "v2026.12",
        "v" + "x" * 127,
        "sha-" + "a" * 40,
    ):
        add(
            "published version " + version,
            {**BASE, "version": version},
            'assert_eq!(.version, "' + version + '")',
        )
    for version in ("v" + "x" * 128, "vperson@example.test", "vbad\ntext"):
        add(
            "reject version boundary " + str(len(tests)),
            {**BASE, "version": version},
            "assert!(!exists(.version))",
        )
    for field, component, service, event in (
        ("duration_ms", "django", "backend", "auth.authentication.failed"),
        ("duration_seconds", "nginx", "frontend", "http.ingress.completed"),
    ):
        for label, value in (
            ("missing", None),
            ("null", None),
            ("string", "12.5"),
            ("bool", True),
        ):
            payload = {
                **BASE,
                "component": component,
                "service": service,
                "event": event,
            }
            payload.pop("duration_ms", None)
            if label != "missing":
                payload[field] = value
            add(
                component + " unavailable or invalid duration " + label,
                payload,
                "assert!(!exists(.duration_ms))",
                container="datalens-troubleshooting-" + service + "-1",
            )
    nginx = {
        **BASE,
        "service": "frontend",
        "component": "nginx",
        "event": "http.ingress.completed",
        "route": "api",
        "duration_seconds": 0.123,
        "upstream_status": "200, 503",
        "upstream_duration_seconds": "0.100, 0.023",
    }
    add(
        "nginx timing units and retries",
        nginx,
        'assert_eq!(.duration_ms, 123.0)\nassert_eq!(.upstream_status, "200, 503")',
        container="datalens-troubleshooting-frontend-1",
    )
    add(
        "postgres primary message exclusion",
        "2026-12-11 20:00:00.123 UTC [1] 22P02 ERROR: " + CANARY,
        'assert_eq!(.event, "database.input.rejected")\nassert_eq!(.sqlstate, "22P02")',
        container="datalens-production-postgres-1",
    )
    add(
        "nginx native query exclusion",
        "2026/12/11 20:00:00 [error] 1#1: upstream failed request " + CANARY,
        'assert_eq!(.event, "nginx.native")\nassert_eq!(.level, "ERROR")',
        container="datalens-production-frontend-1",
    )
    add(
        "backup outcomes preserved",
        "PASS: " + CANARY,
        'assert_eq!(.outcome, "success")\nassert_eq!(.event, "operations.success")',
        container="",
        ident="datalens-backup",
    )
    add(
        "pipeline marker preserved",
        "datalens-probe-123-456",
        'assert_eq!(.marker, "datalens-probe-123-456")\n'
        'assert_eq!(.event, "operations.probe")',
        container="",
        ident="datalens-probe",
    )
    add(
        "migration container recognized",
        BASE,
        'assert_eq!(.service, "backend")',
        container="datalens-production-migrate-run-abc123",
    )
    add(
        "source sanitized postgres retains classification",
        {
            "schema_version": 1,
            "service": "postgres",
            "component": "postgresql",
            "event": "database.input.rejected",
            "level": "ERROR",
            "sqlstate": "22P02",
            "message": CANARY,
        },
        'assert_eq!(.event, "database.input.rejected")\n'
        'assert_eq!(.sqlstate, "22P02")\n'
        'assert_eq!(.level, "ERROR")',
        container="datalens-production-postgres-1",
    )
    add(
        "source sanitized nginx native",
        {
            "schema_version": 1,
            "service": "frontend",
            "component": "nginx",
            "event": "nginx.native",
            "level": "ERROR",
            "message": CANARY,
        },
        'assert_eq!(.event, "nginx.native")\nassert_eq!(.level, "ERROR")',
        container="datalens-production-frontend-1",
    )

    tests.append(
        {
            "name": "unknown container excluded",
            "inputs": [
                {
                    "insert_at": "datalens_only",
                    "type": "log",
                    "log_fields": {
                        "CONTAINER_NAME": "untrusted-backend-1",
                        "message": json.dumps(BASE),
                    },
                }
            ],
            "no_outputs_from": ["sanitize"],
        }
    )
    return {
        "sources": {"journal": {"type": "stdin"}},
        "transforms": {
            "datalens_only": {
                "type": "filter",
                "inputs": ["journal"],
                "condition": (HERE / "service-filter.vrl").read_text(),
            },
            "sanitize": {
                "type": "remap",
                "drop_on_error": True,
                "drop_on_abort": True,
                "inputs": ["datalens_only"],
                "source": render(),
            },
        },
        "sinks": {"discard": {"type": "blackhole", "inputs": ["sanitize"]}},
        "tests": tests,
    }


if __name__ == "__main__":
    (HERE / "policy-tests.json").write_text(
        json.dumps(configuration(), indent=2) + "\n"
    )
