"""Render a fixed catalogue/route allowlist into the Vector policy and test it."""

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent


NATIVE_MESSAGES = {
    "database.starting": "PostgreSQL server starting.",
    "database.ready": "PostgreSQL server ready.",
    "database.stopped": "PostgreSQL server stopped.",
    "nginx.native": "Nginx diagnostic; raw request details withheld.",
    "database.native": "PostgreSQL diagnostic; SQL and values withheld.",
    "database.deadlock": "PostgreSQL deadlock detected.",
    "database.authentication.failed": "PostgreSQL authentication failed.",
    "database.input.rejected": "PostgreSQL rejected an invalid value.",
    "database.constraint.failed": "PostgreSQL constraint rejected a write.",
    "logging.dropped": "Operational log records dropped due to output backpressure.",
}


def render():
    module = ast.parse((ROOT / "backend/apps/common/logging.py").read_text())
    literals = {}
    for node in module.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in {
                    "EVENTS",
                    "ERROR_TYPES",
                }:
                    literals[target.id] = ast.literal_eval(node.value)
    messages = {
        **literals["EVENTS"],
        "http.ingress.completed": "Ingress request completed.",
        **NATIVE_MESSAGES,
    }
    server_events = [e for e in messages if e.startswith(("server.", "worker."))]
    django_events = [e for e in literals["EVENTS"] if e not in server_events]
    routes = json.loads((HERE / "normalized-routes.json").read_text())
    routes += ["api", "frontend", "static", "health", "ready", "matched", "unmatched"]
    substitutions = {
        "__MESSAGES__": messages,
        "__ROUTES__": sorted(set(routes)),
        "__ERROR_TYPES__": sorted(literals["ERROR_TYPES"] | {"Exception"}),
        "__DJANGO_EVENTS__": django_events,
        "__SERVER_EVENTS__": server_events,
        "__POSTGRES_EVENTS__": [
            e for e in NATIVE_MESSAGES if e.startswith("database.")
        ],
    }
    source = (HERE / "structured-sanitize.vrl").read_text()
    for token, value in substitutions.items():
        source = source.replace(token, json.dumps(value))
    return source


if __name__ == "__main__":
    (HERE / "structured-sanitize.rendered.vrl").write_text(render())
