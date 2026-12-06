import os
from unittest.mock import patch

from django.db import InterfaceError, OperationalError
from django.test import TestCase, override_settings

from tests.test_production_runtime import production_environment


class ReadinessTests(TestCase):
    def test_readiness_checks_database_without_authentication(self):
        response = self.client.get("/ready/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ready"})
        self.assertEqual(response.headers["Cache-Control"], "no-store")

    def test_database_failure_is_generic_and_does_not_break_liveness(self):
        for error_class in (OperationalError, InterfaceError):
            with self.subTest(error_class=error_class.__name__):
                with patch(
                    "django.db.backends.utils.CursorWrapper.execute",
                    side_effect=error_class("private-host password=synthetic-secret"),
                ):
                    response = self.client.get("/ready/")
                    health = self.client.get("/health/")
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json(), {"status": "unavailable"})
                self.assertNotIn(b"synthetic-secret", response.content)
                self.assertEqual(health.status_code, 200)

    def test_production_probe_exemptions_are_narrow(self):
        with production_environment() as fixture, patch.dict(os.environ, fixture):
            from config.settings import prod

        with override_settings(
            SECURE_SSL_REDIRECT=True, SECURE_REDIRECT_EXEMPT=prod.SECURE_REDIRECT_EXEMPT
        ):
            for path in ("/ready/", "/health/"):
                with self.subTest(path=path):
                    self.assertEqual(self.client.get(path).status_code, 200)
            for path in ("/api/v1/", "/health/private/", "/ready/anything"):
                with self.subTest(path=path):
                    self.assertEqual(self.client.get(path).status_code, 301)
