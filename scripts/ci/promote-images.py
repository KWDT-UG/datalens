"""Promote verified indexes within a registry without rebuilding or stripping attestations."""

import argparse
import json
import os
import re
import subprocess
import sys


DIGEST = re.compile(r"sha256:[a-f0-9]{64}")


def imagetools(*args):
    return subprocess.run(
        ["docker", "buildx", "imagetools", *args],
        capture_output=True,
        text=True,
        timeout=90,
    )


def lookup(ref):
    result = imagetools("inspect", "--format", '{{printf "%s" .Manifest.Digest}}', ref)
    if result.returncode:
        error = result.stderr.strip()
        if "manifest unknown" in error.lower() or (
            error.endswith(f"{ref}: not found")
            and ("failed to resolve reference " in error or error.startswith("ERROR: "))
        ):
            return None
        raise RuntimeError(f"Could not resolve {ref}: {error}")
    digest = result.stdout.strip()
    if not DIGEST.fullmatch(digest):
        raise RuntimeError(f"Invalid registry digest for {ref}: {digest!r}")
    return digest


def read_manifest(ref):
    result = imagetools("inspect", "--raw", ref)
    if result.returncode:
        raise RuntimeError(f"Could not read manifest for {ref}: {result.stderr.strip()}")
    return json.loads(result.stdout)


def verify_index(image, digest):
    if not DIGEST.fullmatch(digest):
        raise RuntimeError(f"Invalid verified digest for {image}: {digest!r}")
    index = read_manifest(f"{image}@{digest}")
    manifests = index.get("manifests", [])
    attestations = [
        item for item in manifests
        if item.get("annotations", {}).get("vnd.docker.reference.type") == "attestation-manifest"
    ]
    runnable = [item for item in manifests if item not in attestations]
    if (
        len(runnable) != 1
        or runnable[0].get("platform", {}).get("os") != "linux"
        or runnable[0].get("platform", {}).get("architecture") != "amd64"
    ):
        raise RuntimeError(f"Expected exactly one linux/amd64 runnable manifest for {image}@{digest}")
    predicates = set()
    for descriptor in attestations:
        if descriptor["annotations"].get("vnd.docker.reference.digest") == runnable[0]["digest"]:
            manifest = read_manifest(f"{image}@{descriptor['digest']}")
            predicates.update(
                layer.get("annotations", {}).get("in-toto.io/predicate-type", "")
                for layer in manifest["layers"]
            )
    if (
        "https://spdx.dev/Document" not in predicates
        or not any(value.startswith("https://slsa.dev/provenance/") for value in predicates)
    ):
        raise RuntimeError(f"Missing SBOM or provenance for {image}@{digest}")


def copy_tag(ref, digest):
    image, _ = ref.rsplit(":", 1)
    result = imagetools("create", "--prefer-index=false", "--tag", ref, f"{image}@{digest}")
    if result.returncode:
        raise RuntimeError(f"Could not promote {ref}: {result.stderr.strip()}")
    require_digest(ref, digest)


def require_digest(ref, expected):
    actual = lookup(ref)
    if actual != expected:
        raise RuntimeError(f"{ref} resolves to {actual}, expected {expected}")


def promote_immutable(tags):
    existing = [(ref, digest, lookup(ref)) for ref, digest in tags]
    conflicts = [ref for ref, digest, current in existing if current and current != digest]
    if conflicts:
        raise RuntimeError(f"Refusing to overwrite immutable tags: {', '.join(conflicts)}")
    for ref, digest, current in existing:
        if current is None:
            copy_tag(ref, digest)
        require_digest(ref, digest)


def promote_staging(tags):
    previous = [(ref, digest, lookup(ref)) for ref, digest in tags]
    attempted = []
    try:
        for ref, digest, current in previous:
            if digest != current:
                attempted.append((ref, digest, current))
                copy_tag(ref, digest)
        for ref, digest in tags:
            require_digest(ref, digest)
    except Exception:
        # A push can reach the registry even when the client reports a failure.
        for ref, digest, current in reversed(attempted):
            try:
                actual = lookup(ref)
                if actual == digest and current:
                    copy_tag(ref, current)
                    print(f"Restored previous staging digest for {ref}", file=sys.stderr)
                elif actual != current:
                    print(f"Review {ref} manually before redeploying", file=sys.stderr)
            except (RuntimeError, subprocess.SubprocessError) as exc:
                print(f"Could not restore {ref}: {exc}", file=sys.stderr)
        raise


def record(tags):
    lines = ["### Verified registry tags"]
    lines.extend(f"- `{ref}@{digest}`" for ref, digest in tags)
    message = "\n".join(lines)
    print(message)
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as stream:
            print(message, file=stream)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["lookup", "verify", "staging", "release"])
    parser.add_argument("image")
    parser.add_argument("values", nargs="*")
    args = parser.parse_args()
    if args.operation == "lookup" and not args.values:
        print(lookup(args.image) or "")
        return
    if args.operation == "verify" and len(args.values) == 1:
        verify_index(args.image, args.values[0])
        return
    if args.operation == "staging" and len(args.values) == 3:
        revision, backend, frontend = args.values
        components = [("backend", backend), ("frontend", frontend)]
        immutable = [(f"{args.image}:{name}-sha-{revision}", digest) for name, digest in components]
        moving = [(f"{args.image}:{name}-staging", digest) for name, digest in components]
        promote_immutable(immutable)
        promote_staging(moving)
        record(immutable + moving)
        return
    if args.operation == "release" and len(args.values) == 4:
        version, backend, frontend, postgres = args.values
        tags = [
            (f"{args.image}-{name}:{version}", digest)
            for name, digest in [("backend", backend), ("frontend", frontend), ("postgres", postgres)]
        ]
        promote_immutable(tags)
        record(tags)
        return
    parser.error("invalid arguments for operation")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, subprocess.SubprocessError, ValueError) as exc:
        sys.exit(str(exc))
