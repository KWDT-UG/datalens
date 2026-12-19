"""Deploy the verified staging pair and check application health through Railway ingress."""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


RAILWAY_API = "https://backboard.railway.com/graphql/v2"
SERVICE_QUERY = """
query Service($serviceId: String!, $environmentId: String!) {
  serviceInstance(serviceId: $serviceId, environmentId: $environmentId) {
    serviceName
    source { image }
    latestDeployment { id status }
  }
}
"""
DEPLOY_MUTATION = """
mutation Deploy($serviceId: String!, $environmentId: String!) {
  serviceInstanceDeployV2(serviceId: $serviceId, environmentId: $environmentId)
}
"""


def setting(name):
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Configure {name} in GitHub Actions")
    return value


def graphql(operation, query, **variables):
    request = urllib.request.Request(
        RAILWAY_API,
        method="POST",
        data=json.dumps({"query": query, "variables": variables}).encode(),
        headers={"Project-Access-Token": setting("RAILWAY_TOKEN"), "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            result = json.load(response)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        status = exc.code if isinstance(exc, urllib.error.HTTPError) else type(exc).__name__
        raise RuntimeError(f"Railway {operation} failed ({status})") from None
    if result.get("errors") or not result.get("data"):
        codes = [error.get("extensions", {}).get("code", "unknown") for error in result.get("errors", [])]
        raise RuntimeError(f"Railway rejected {operation} (codes: {', '.join(codes) or 'unknown'})")
    return result["data"]


def service_status(service):
    info = graphql("service lookup", SERVICE_QUERY, **service)["serviceInstance"]
    if not info:
        raise RuntimeError("Railway service was not found in the configured dev environment")
    return info


def preflight():
    project = setting("RAILWAY_PROJECT_ID")
    environment = setting("RAILWAY_ENVIRONMENT_ID")
    scope = graphql("project token validation", "query { projectToken { projectId environmentId } }")
    if scope["projectToken"] != {"projectId": project, "environmentId": environment}:
        raise RuntimeError("RAILWAY_TOKEN must be a project token scoped to skillful-surprise/dev")

    image = setting("IMAGE")
    frontend_url = setting("RAILWAY_FRONTEND_URL").rstrip("/")
    url = urllib.parse.urlsplit(frontend_url)
    if url.scheme != "https" or not url.hostname or url.username or url.path or url.query or url.fragment:
        raise RuntimeError("RAILWAY_FRONTEND_URL must be an HTTPS origin")

    services = {}
    for component, name in [("backend", "datalens"), ("frontend", "agile-bravery")]:
        service = {
            "serviceId": setting(f"RAILWAY_{component.upper()}_SERVICE_ID"),
            "environmentId": environment,
        }
        info = service_status(service)
        source = (info.get("source") or {}).get("image") or ""
        if info["serviceName"] != name or source.removeprefix("docker.io/") != f"{image}:{component}-staging":
            raise RuntimeError(f"Railway {component} must use the matching public Docker Hub staging tag")
        services[component] = service
    return services, frontend_url


def deploy(component, service):
    deployment = graphql(f"{component} deploy", DEPLOY_MUTATION, **service)["serviceInstanceDeployV2"]
    if not deployment:
        raise RuntimeError(f"Railway did not return a {component} deployment ID")
    print(f"Railway {component} deployment {deployment}", flush=True)
    deadline = time.monotonic() + 720
    while time.monotonic() < deadline:
        latest = service_status(service).get("latestDeployment") or {}
        if latest.get("id") == deployment:
            status = latest["status"]
            if status == "SUCCESS":
                return deployment
            if status in {"FAILED", "CRASHED", "REMOVED", "SKIPPED", "NEEDS_APPROVAL", "REMOVING"}:
                raise RuntimeError(f"Railway {component} deployment {deployment} reported {status}")
        time.sleep(10)
    raise RuntimeError(f"Timed out waiting for Railway {component} deployment {deployment}")


def read_endpoint(origin, path, expected, check):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            request = urllib.request.Request(
                f"{origin}{path}?deployment={expected}", headers={"Cache-Control": "no-cache"}
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                if response.status == 200 and check(response, response.read(100_000)):
                    return
        except (urllib.error.URLError, TimeoutError, ValueError):
            pass
        time.sleep(3)
    raise RuntimeError(f"Railway smoke test failed for {path} on {expected}")


def smoke_test(origin, expected):
    read_endpoint(
        origin, "/health/", expected,
        lambda response, body: (
            response.headers.get("X-Data-Lens-Version") == expected
            and json.loads(body).get("status") == "ok"
        ),
    )
    read_endpoint(origin, "/ready/", expected, lambda _, body: json.loads(body).get("status") == "ready")
    read_endpoint(origin, "/", expected, lambda response, body: response.headers.get_content_type() == "text/html")
    read_endpoint(origin, "/version.txt", expected, lambda _, body: body.strip() == expected.encode())
    read_endpoint(
        origin, "/api/v1/auth/csrf/", expected,
        lambda response, _: response.headers.get_content_type() == "application/json",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["preflight", "deploy"])
    args = parser.parse_args()
    services, frontend_url = preflight()
    if args.operation == "preflight":
        print("Railway dev project token and Docker Hub staging sources verified.")
        return

    revision = setting("GITHUB_SHA")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise RuntimeError("GITHUB_SHA must be a full commit SHA")
    backend_deployment = deploy("backend", services["backend"])
    frontend_deployment = deploy("frontend", services["frontend"])
    smoke_test(frontend_url, f"sha-{revision}")
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as stream:
            print("### Railway staging", file=stream)
            print(f"- Backend deployment: `{backend_deployment}`", file=stream)
            print(f"- Frontend deployment: `{frontend_deployment}`", file=stream)
            print(f"- Both services verified at `{revision}` through the frontend ingress.", file=stream)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError) as exc:
        sys.exit(str(exc))
