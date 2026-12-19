"""Test promotion recovery using a fake registry state."""

import importlib.util
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[2] / "scripts/ci/promote-images.py"
SPEC = importlib.util.spec_from_file_location("promote_images", SCRIPT)
promotion = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(promotion)

REPO = "dmjx/datalens"
BACKEND = f"{REPO}:backend-staging"
FRONTEND = f"{REPO}:frontend-staging"
OLD_BACKEND = "sha256:" + "a" * 64
OLD_FRONTEND = "sha256:" + "b" * 64
NEW_BACKEND = "sha256:" + "c" * 64
NEW_FRONTEND = "sha256:" + "d" * 64


class RegistryPromotionTests(unittest.TestCase):
    def test_registry_network_failure_is_not_a_missing_tag(self):
        ref = f"{REPO}:missing"
        for stderr, missing in [
            (f"ERROR: docker.io/{ref}: not found", True),
            ("ERROR: manifest unknown", True),
            ("ERROR: 429 Too Many Requests", False),
            ("ERROR: timeout resolving registry host", False),
            ("ERROR: unauthorized", False),
        ]:
            with self.subTest(stderr=stderr):
                result = subprocess.CompletedProcess([], 1, stdout="", stderr=stderr)
                with patch.object(promotion, "imagetools", return_value=result):
                    if missing:
                        self.assertIsNone(promotion.lookup(ref))
                    else:
                        with self.assertRaises(RuntimeError):
                            promotion.lookup(ref)

    def test_version_conflict_prevents_all_writes(self):
        refs = [("ghcr.io/kwdt-ug/datalens-backend:v1", NEW_BACKEND),
                ("ghcr.io/kwdt-ug/datalens-frontend:v1", NEW_FRONTEND)]
        with (
            patch.object(promotion, "lookup", side_effect=[None, OLD_FRONTEND]),
            patch.object(promotion, "copy_tag") as copy,
        ):
            with self.assertRaisesRegex(RuntimeError, "overwrite immutable tags"):
                promotion.promote_immutable(refs)
            copy.assert_not_called()

    def test_promotion_keeps_both_verified_digests(self):
        registry = {BACKEND: OLD_BACKEND, FRONTEND: OLD_FRONTEND}
        with (
            patch.object(promotion, "lookup", side_effect=registry.get),
            patch.object(promotion, "copy_tag", side_effect=registry.__setitem__),
        ):
            promotion.promote_staging([(BACKEND, NEW_BACKEND), (FRONTEND, NEW_FRONTEND)])
        self.assertEqual(registry, {BACKEND: NEW_BACKEND, FRONTEND: NEW_FRONTEND})

    def test_partial_staging_write_restores_previous_pair(self):
        registry = {BACKEND: OLD_BACKEND, FRONTEND: OLD_FRONTEND}

        def write(ref, digest):
            registry[ref] = digest
            if ref == FRONTEND and digest == NEW_FRONTEND:
                raise RuntimeError("client timed out after writing tag")

        with (
            patch.object(promotion, "lookup", side_effect=registry.get),
            patch.object(promotion, "copy_tag", side_effect=write),
        ):
            with self.assertRaisesRegex(RuntimeError, "timed out"):
                promotion.promote_staging([(BACKEND, NEW_BACKEND), (FRONTEND, NEW_FRONTEND)])
        self.assertEqual(registry, {BACKEND: OLD_BACKEND, FRONTEND: OLD_FRONTEND})

    def test_index_requires_attestations_for_the_runnable_manifest(self):
        runnable = {"digest": OLD_BACKEND, "platform": {"os": "linux", "architecture": "amd64"}}
        attestation = {
            "digest": OLD_FRONTEND,
            "annotations": {
                "vnd.docker.reference.type": "attestation-manifest",
                "vnd.docker.reference.digest": OLD_BACKEND,
            },
        }
        index = {"manifests": [runnable, attestation]}
        manifest = {
            "layers": [
                {"annotations": {"in-toto.io/predicate-type": "https://spdx.dev/Document"}},
                {"annotations": {"in-toto.io/predicate-type": "https://slsa.dev/provenance/v0.2"}},
            ]
        }
        with patch.object(promotion, "read_manifest", side_effect=[index, manifest]):
            promotion.verify_index(REPO, NEW_BACKEND)
        attestation["annotations"]["vnd.docker.reference.digest"] = NEW_FRONTEND
        with patch.object(promotion, "read_manifest", return_value=index):
            with self.assertRaisesRegex(RuntimeError, "Missing SBOM or provenance"):
                promotion.verify_index(REPO, NEW_BACKEND)
