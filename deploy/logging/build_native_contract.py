"""Generate the source supervisor's bounded public contract; no runtime secrets."""

import ast
import json
from pathlib import Path

from build_policy import NATIVE_MESSAGES, ROOT

here = Path(__file__).resolve().parent
module = ast.parse((ROOT / "backend/apps/common/logging.py").read_text())
values = {}
for node in module.body:
    if isinstance(node, ast.Assign):
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id in {"EVENTS", "ERROR_TYPES"}:
                values[target.id] = ast.literal_eval(node.value)
messages = {
    **values["EVENTS"],
    "http.ingress.completed": "Ingress request completed.",
    **NATIVE_MESSAGES,
}
components = {
    e: ["gunicorn"] if e.startswith(("server.", "worker.")) else ["django"]
    for e in values["EVENTS"]
}
components["http.ingress.completed"] = ["nginx"]
for event in NATIVE_MESSAGES:
    components[event] = ["nginx"] if event.startswith("nginx.") else ["postgresql"]
components["logging.dropped"] = ["django", "gunicorn", "nginx", "postgresql"]
contract = {
    "messages": messages,
    "components": components,
    "routes": json.loads((here / "normalized-routes.json").read_text())
    + ["matched", "unmatched", "api", "frontend", "health", "ready", "static"],
    "errors": sorted(values["ERROR_TYPES"] | {"Exception"}),
}
(here / "native/contract.json").write_text(
    json.dumps(contract, indent=2, sort_keys=True) + "\n"
)
