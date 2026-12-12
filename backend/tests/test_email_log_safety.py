"""Provider failures must not expose credentials, email addresses or reset URLs."""

import traceback
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from apps.common.email import EmailDeliveryError, send_transactional_email

SENSITIVE_MARKERS = (
    "synthetic-api-key-123456",
    "private-recipient@example.test",
    "https://example.test/reset-password?token=synthetic-reset-token",
)


@override_settings(
    DEFAULT_FROM_EMAIL="Data Lens <sender@example.test>",
    MAILTRAP_USE_SANDBOX=False,
)
class EmailLogSafetyTests(TestCase):
    def test_provider_failures_hide_sensitive_details_in_logs_and_tracebacks(self):
        # Patch only the outbound provider operation; parsing and error handling run.
        for provider, api_key, target in (
            ("smtp", "", "apps.common.email.send_mail"),
            ("mailtrap", "synthetic-api-key-123456", "mailtrap.MailtrapClient.send"),
        ):
            with self.subTest(provider=provider):
                failure = RuntimeError(" ".join(SENSITIVE_MARKERS))
                with (
                    override_settings(MAILTRAP_API_KEY=api_key),
                    patch(target, side_effect=failure),
                    self.assertLogs("apps.common.email", level="WARNING") as captured,
                ):
                    try:
                        send_transactional_email(
                            subject="Reset password",
                            message="Use " + SENSITIVE_MARKERS[2],
                            recipient_list=[SENSITIVE_MARKERS[1]],
                        )
                    except EmailDeliveryError as error:
                        rendered_error = "".join(traceback.format_exception(error))
                    else:
                        self.fail("A provider failure must become EmailDeliveryError")
                output = " ".join(captured.output) + rendered_error
                for marker in SENSITIVE_MARKERS:
                    self.assertNotIn(marker, output)
                for record in captured.records:
                    self.assertIsNone(record.exc_info)

    @override_settings(MAILTRAP_API_KEY="")
    def test_reset_delivery_failure_stays_generic_without_sensitive_logs(self):
        get_user_model().objects.create_user(
            username="reset-logging",
            password="synthetic-password-123",
            email=SENSITIVE_MARKERS[1],
        )
        with (
            patch(
                "apps.common.email.send_mail",
                side_effect=RuntimeError(" ".join(SENSITIVE_MARKERS)),
            ),
            self.assertLogs("apps.common", level="WARNING") as captured,
        ):
            response = self.client.post(
                "/api/v1/auth/password-reset/request/",
                {"identifier": SENSITIVE_MARKERS[1]},
                content_type="application/json",
            )
        self.assertEqual(response.status_code, 200)
        output = " ".join(captured.output) + response.content.decode()
        for marker in SENSITIVE_MARKERS:
            self.assertNotIn(marker, output)
        for record in captured.records:
            self.assertIsNone(record.exc_info)

    @override_settings(
        MAILTRAP_API_KEY="synthetic-key",
        MAILTRAP_USE_SANDBOX=True,
        MAILTRAP_INBOX_ID="",
    )
    def test_early_configuration_failure_is_logged_once(self):
        with self.assertLogs("apps.common.email", level="WARNING") as captured:
            with self.assertRaises(EmailDeliveryError):
                send_transactional_email(
                    subject="fixture",
                    message="never-log-me",
                    recipient_list=[SENSITIVE_MARKERS[1]],
                )
        self.assertEqual(len(captured.records), 1)
        self.assertEqual(captured.records[0].event, "email.delivery.failed")
        self.assertNotIn("never-log-me", str(captured.output))
