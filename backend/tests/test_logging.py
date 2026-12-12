"""Operational logs must retain diagnostics without copying application data."""

import io
import json
import logging
from datetime import UTC, datetime

from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.core.exceptions import SuspiciousOperation
from django.http import Http404, JsonResponse
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import path
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework.views import APIView


def ok(request, **kwargs):
    return JsonResponse({"ok": True})


def broken(request):
    raise ValueError("secret-person@example.test password=never-log-me")


def django_denied(request, kind):
    exception = {
        "missing": Http404,
        "forbidden": DjangoPermissionDenied,
        "suspicious": SuspiciousOperation,
    }[kind]
    raise exception("never-log-me")


class DeniedView(APIView):
    authentication_classes = []
    permission_classes = []

    def get(self, request, kind):
        exception = (
            AuthenticationFailed if kind == "authentication" else PermissionDenied
        )
        raise exception("secret-person@example.test never-log-me")


urlpatterns = [
    path("django-denied/<str:kind>/", django_denied),
    path("denied/<str:kind>/", DeniedView.as_view()),
    path("items/<int:item_id>/", ok),
    path("broken/", broken),
    path("health/", ok),
]


class AuthenticationLoggingTests(TestCase):
    def test_admin_rejections_classify_nonstaff_and_inactive_users_privately(self):
        from django.contrib.auth import get_user_model

        from apps.common.logging import JsonFormatter

        logger = logging.getLogger("datalens")
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)
        for active, event in (
            (True, "auth.authorization.denied"),
            (False, "auth.authentication.failed"),
        ):
            with self.subTest(active=active):
                username = f"private-person-{active}@example.test"
                get_user_model().objects.create_user(
                    username=username,
                    password="never-log-me",
                    is_staff=False,
                    is_active=active,
                )
                stream.seek(0)
                stream.truncate()
                response = self.client.post(
                    "/admin/login/", {"username": username, "password": "never-log-me"}
                )
                self.assertEqual(response.status_code, 200)
                self.assertIn("form", response.context)
                self.assertTrue(response.context["form"].errors)
                self.assertNotIn("_auth_user_id", self.client.session)
                events = [json.loads(line) for line in stream.getvalue().splitlines()]
                self.assertEqual(
                    [entry["event"] for entry in events],
                    [event, "http.request.completed"],
                )
                self.assertEqual(events[0]["request_id"], response["X-Request-ID"])
                self.assertNotIn("private-person", stream.getvalue())
                self.assertNotIn("never-log-me", stream.getvalue())

    def test_admin_and_api_bad_credentials_emit_one_private_failure_event(self):
        from django.contrib.auth import get_user_model

        from apps.common.logging import JsonFormatter

        get_user_model().objects.create_user(
            username="private-person@example.test", password="correct-private-password"
        )
        logger = logging.getLogger("datalens")
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)
        for url, expected in (
            ("/admin/login/", 200),
            ("/api/v1/auth/login/", 400),
        ):
            with self.subTest(url=url):
                stream.seek(0)
                stream.truncate()
                response = self.client.post(
                    url,
                    {
                        "username": "private-person@example.test",
                        "password": "never-log-me",
                    },
                )
                self.assertEqual(response.status_code, expected)
                events = [json.loads(line) for line in stream.getvalue().splitlines()]
                self.assertEqual(
                    [e["event"] for e in events],
                    ["auth.authentication.failed", "http.request.completed"],
                )
                self.assertEqual(events[0]["request_id"], response["X-Request-ID"])
                self.assertNotIn("private-person", stream.getvalue())
                self.assertNotIn("never-log-me", stream.getvalue())


class LoggingTests(SimpleTestCase):
    def test_formatter_contract_and_untrusted_text_exclusion(self):
        from apps.common.logging import JsonFormatter

        record = logging.LogRecord(
            "untrusted.library",
            logging.ERROR,
            __file__,
            1,
            "secret-person@example.test %s",
            ("password",),
            None,
        )
        record.authorization = "Bearer never-log-me"
        record.request_id = "spoofed"
        record.event = "secret-person@example.test"
        output = JsonFormatter().format(record)
        payload = json.loads(output)
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["level"], "ERROR")
        self.assertEqual(payload["service"], "backend")
        self.assertEqual(payload["event"], "application.log")
        self.assertEqual(
            datetime.fromisoformat(payload["timestamp"]).utcoffset(),
            UTC.utcoffset(None),
        )
        for secret in ("secret-person", "password", "never-log-me", "spoofed"):
            self.assertNotIn(secret, output)
        self.assertNotIn("request_id", payload)

    @override_settings(ROOT_URLCONF=__name__, DATALENS_TRUST_REQUEST_ID=False)
    def test_requests_are_correlated_normalized_and_private(self):
        from apps.common.logging import JsonFormatter

        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(JsonFormatter())
        logger = logging.getLogger("datalens")
        logger.addHandler(handler)
        try:
            for supplied in ("a" * 32, "bad\nforged", "x" * 200, ""):
                with self.subTest(supplied=supplied):
                    stream.seek(0)
                    stream.truncate()
                    response = self.client.get(
                        "/items/123/?token=never-log-me", HTTP_X_REQUEST_ID=supplied
                    )
                    self.assertRegex(response["X-Request-ID"], r"^[0-9a-f]{32}$")
                    self.assertNotEqual(response["X-Request-ID"], supplied)
                    events = [
                        json.loads(line) for line in stream.getvalue().splitlines()
                    ]
                    self.assertEqual(len(events), 1)
                    event = events[0]
                    self.assertEqual(event["request_id"], response["X-Request-ID"])
                    self.assertEqual(event["route"], "items/<int:item_id>/")
                    self.assertEqual(event["status_code"], 200)
                    self.assertIsInstance(event["duration_ms"], (float, int))
                    self.assertNotIn("never-log-me", stream.getvalue())
                    self.assertNotIn("123", event["route"])
        finally:
            logger.removeHandler(handler)

    @override_settings(ROOT_URLCONF=__name__, DATALENS_TRUST_REQUEST_ID=True)
    def test_trusted_id_validation_exception_and_health_suppression(self):
        from apps.common.logging import JsonFormatter, request_context

        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(JsonFormatter())
        logger = logging.getLogger("datalens")
        logger.addHandler(handler)
        self.client.raise_request_exception = False
        try:
            response = self.client.get("/health/", HTTP_X_REQUEST_ID="a" * 32)
            self.assertEqual(response["X-Request-ID"], "a" * 32)
            self.assertEqual(stream.getvalue(), "")
            response = self.client.get("/broken/", HTTP_X_REQUEST_ID="invalid")
            self.assertEqual(response.status_code, 500)
            self.assertRegex(response["X-Request-ID"], r"^[0-9a-f]{32}$")
            events = [json.loads(line) for line in stream.getvalue().splitlines()]
            self.assertEqual(
                [event["event"] for event in events],
                ["request.exception", "http.request.completed"],
            )
            self.assertTrue(
                all(event["request_id"] == response["X-Request-ID"] for event in events)
            )
            self.assertNotIn("secret-person", stream.getvalue())
            self.assertNotIn("never-log-me", stream.getvalue())
            self.assertIsNone(request_context.get())
        finally:
            logger.removeHandler(handler)

    def test_malformed_record_fields_cannot_break_or_inject_logs(self):
        from apps.common.logging import JsonFormatter

        for value in (
            {"password": "never-log-me"},
            ["never-log-me"],
            None,
            "bad\ntext",
        ):
            with self.subTest(value=value):
                record = logging.LogRecord(
                    "third.party", logging.WARNING, "", 1, "never-log-me", (), None
                )
                record.event = value
                record.error_type = value
                output = JsonFormatter().format(record)
                self.assertEqual(json.loads(output)["event"], "application.log")
                self.assertNotIn("never-log-me", output)
                self.assertEqual(len(output.splitlines()), 1)

    @override_settings(ROOT_URLCONF=__name__, DATALENS_TRUST_REQUEST_ID=True)
    def test_unmatched_paths_and_failed_health_are_not_suppressed(self):
        from django.test import RequestFactory

        from apps.common.logging import JsonFormatter
        from apps.common.middleware import RequestLoggingMiddleware

        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(JsonFormatter())
        logger = logging.getLogger("datalens")
        logger.addHandler(handler)
        try:
            response = self.client.get(
                "/private-person@example.test/?token=never-log-me"
            )
            event = json.loads(stream.getvalue())
            self.assertEqual(response.status_code, 404)
            self.assertEqual(event["route"], "unmatched")
            self.assertNotIn("private-person", stream.getvalue())
            self.assertNotIn("never-log-me", stream.getvalue())
            stream.seek(0)
            stream.truncate()
            response = RequestLoggingMiddleware(lambda r: JsonResponse({}, status=503))(
                RequestFactory().get("/health/")
            )
            self.assertEqual(json.loads(stream.getvalue())["status_code"], 503)
        finally:
            logger.removeHandler(handler)

    @override_settings(ROOT_URLCONF=__name__)
    def test_authentication_authorization_events_exclude_error_details(self):
        from apps.common.logging import JsonFormatter

        for kind, status, event in (
            ("authentication", 403, "auth.authentication.failed"),
            ("authorization", 403, "auth.authorization.denied"),
        ):
            with (
                self.subTest(kind=kind),
                self.assertLogs("datalens", "INFO") as captured,
            ):
                response = self.client.get(f"/denied/{kind}/?token=never-log-me")
                self.assertEqual(response.status_code, status)
            payloads = [json.loads(JsonFormatter().format(r)) for r in captured.records]
            # Format while the request context is active in production, not after reset.
            self.assertEqual(
                [p["event"] for p in payloads], [event, "http.request.completed"]
            )
            for payload in payloads:
                self.assertNotIn("never-log-me", json.dumps(payload))
                self.assertNotIn("secret-person", json.dumps(payload))

    @override_settings(ROOT_URLCONF="config.urls")
    def test_readiness_database_failure_is_visible_without_exception_text(self):
        from unittest.mock import patch

        from django.db import OperationalError

        with patch("config.urls.connection") as database:
            database.cursor.side_effect = OperationalError("never-log-me")
            with self.assertLogs("datalens", "INFO") as captured:
                response = self.client.get("/ready/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            [r.event for r in captured.records],
            ["database.connection.failed", "http.request.completed"],
        )
        self.assertNotIn("never-log-me", str(captured.output))

    @override_settings(ROOT_URLCONF=__name__)
    def test_expected_django_4xx_are_not_unhandled_server_errors(self):
        for kind, status in (("missing", 404), ("forbidden", 403), ("suspicious", 400)):
            with (
                self.subTest(kind=kind),
                self.assertLogs("datalens", "INFO") as captured,
            ):
                response = self.client.get(f"/django-denied/{kind}/")
            self.assertEqual(response.status_code, status)
            self.assertNotIn("request.exception", [r.event for r in captured.records])
            self.assertFalse(any(r.levelno >= logging.ERROR for r in captured.records))
