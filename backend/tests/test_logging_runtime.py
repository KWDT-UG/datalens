"""Gunicorn logging must work before Django settings can initialize."""

import io
import json
import logging
import os
from contextlib import redirect_stderr
from unittest import TestCase
from unittest.mock import patch


class GunicornLoggingTests(TestCase):
    def test_malformed_request_status_is_dropped_without_raising_or_raw_output(self):
        handler = logging.getLogger("django").handlers[0]
        original_stream = handler.stream
        output, errors = io.StringIO(), io.StringIO()
        handler.setStream(output)
        self.addCleanup(handler.setStream, original_stream)
        for status in ("invalid", [], None):
            with self.subTest(status=status), redirect_stderr(errors):
                record = logging.LogRecord(
                    "django.request",
                    logging.ERROR,
                    "",
                    1,
                    "password=never-log-me %s",
                    ("private-person@example.test",),
                    (RuntimeError, RuntimeError("never-log-me"), None),
                )
                record.status_code = status
                try:
                    logging.getLogger("django.request").handle(record)
                except Exception as error:
                    self.fail(f"Malformed status raised {type(error).__name__}")
                self.assertEqual(output.getvalue(), "")
                self.assertEqual(errors.getvalue(), "")

    def test_console_handlers_block_explicit_library_debug(self):
        from gunicorn.config import Config

        from config.gunicorn import SafeGunicornLogger

        for component in ("django", "gunicorn"):
            with self.subTest(component=component):
                logger = (
                    SafeGunicornLogger(Config()).error_log
                    if component == "gunicorn"
                    else logging.getLogger("thirdparty.logging-test")
                )
                old_level = logger.level
                logger.setLevel(logging.DEBUG)
                handler = (
                    logger.handlers[0]
                    if component == "gunicorn"
                    else logging.getLogger().handlers[0]
                )
                output = io.StringIO()
                original_stream = handler.stream
                handler.setStream(output)
                try:
                    logger.debug("never-log-me")
                    self.assertEqual(output.getvalue(), "")
                    logger.info("visible diagnostic")
                    self.assertEqual(json.loads(output.getvalue())["level"], "INFO")
                finally:
                    logger.setLevel(old_level)
                    handler.setStream(original_stream)

    def test_malformed_records_never_dump_private_message_to_stderr(self):
        from gunicorn.config import Config

        from config.gunicorn import SafeGunicornLogger

        django_handler = logging.getLogger("datalens").handlers[0]
        original_stream = django_handler.stream
        self.addCleanup(django_handler.setStream, original_stream)
        for component in ("django", "gunicorn"):
            for field, value in (
                ("created", float("inf")),
                ("levelname", []),
                ("exc_info", True),
            ):
                with self.subTest(component=component, field=field):
                    output, errors = io.StringIO(), io.StringIO()
                    with redirect_stderr(errors):
                        if component == "gunicorn":
                            handler = SafeGunicornLogger(Config()).error_log.handlers[0]
                            handler.setStream(output)
                        else:
                            handler = django_handler
                            handler.setStream(output)
                        record = logging.LogRecord(
                            f"{component}.error",
                            logging.ERROR,
                            "",
                            1,
                            "password=never-log-me %s",
                            ("private-person@example.test",),
                            None,
                        )
                        setattr(record, field, value)
                        handler.handle(record)
                    captured = output.getvalue() + errors.getvalue()
                    self.assertNotIn("never-log-me", captured)
                    self.assertNotIn("private-person", captured)
                    payload = json.loads(output.getvalue())
                    self.assertEqual(payload["schema_version"], 1)
                    self.assertEqual(payload["level"], "ERROR")
                    self.assertEqual(payload["component"], component)
                    self.assertEqual(
                        payload["event"],
                        "server.error"
                        if component == "gunicorn"
                        else "application.log",
                    )

    def test_failed_output_stream_never_dumps_private_record(self):
        from gunicorn.config import Config

        from config.gunicorn import SafeGunicornLogger

        django_handler = logging.getLogger("datalens").handlers[0]
        for component in ("django", "gunicorn"):
            with self.subTest(component=component):
                errors = io.StringIO()
                with redirect_stderr(errors):
                    handler = (
                        SafeGunicornLogger(Config()).error_log.handlers[0]
                        if component == "gunicorn"
                        else django_handler
                    )
                    original_stream = handler.stream
                    closed = io.StringIO()
                    closed.close()
                    handler.stream = closed
                    try:
                        handler.handle(
                            logging.LogRecord(
                                f"{component}.error",
                                logging.ERROR,
                                "",
                                1,
                                "password=never-log-me %s",
                                ("private-person@example.test",),
                                None,
                            )
                        )
                    finally:
                        handler.stream = original_stream
                self.assertNotIn("never-log-me", errors.getvalue())
                self.assertNotIn("private-person", errors.getvalue())
                self.assertEqual(json.loads(errors.getvalue())["level"], "ERROR")

    def test_lifecycle_and_unsafe_message_are_structured(self):
        from apps.common.logging import JsonFormatter
        from config.gunicorn import SafeGunicornLogger

        logger = object.__new__(SafeGunicornLogger)
        logger.error_log = logging.Logger("gunicorn.error")
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setFormatter(JsonFormatter())
        logger.error_log.addHandler(handler)
        for message, expected in (
            ("Starting gunicorn 23", "server.starting"),
            ("WORKER TIMEOUT (pid:123)", "worker.timeout"),
            ("Worker (pid:123) exited with code 3", "worker.failed"),
            ("secret@example.test token=never-log-me", "server.error"),
        ):
            with self.subTest(message=message):
                stream.seek(0)
                stream.truncate()
                logger.error(message)
                payload = json.loads(stream.getvalue())
                self.assertEqual(payload["event"], expected)
                self.assertEqual(payload["component"], "gunicorn")
                self.assertNotIn("never-log-me", stream.getvalue())

    def test_debug_environment_does_not_enable_debug_output(self):
        from apps.common.logging import logging_config

        with patch.dict(os.environ, {"DATALENS_LOG_LEVEL": "DEBUG"}):
            self.assertEqual(logging_config()["root"]["level"], "INFO")

    def test_context_is_isolated_between_concurrent_threads(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from apps.common.logging import JsonFormatter, request_context

        barrier = Barrier(2)

        def render(identifier):
            token = request_context.set({"request_id": identifier})
            try:
                barrier.wait(timeout=5)
                record = logging.LogRecord(
                    "datalens", logging.INFO, "", 1, "", (), None
                )
                return json.loads(JsonFormatter().format(record))["request_id"]
            finally:
                request_context.reset(token)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(render, identifier) for identifier in ("a" * 32, "b" * 32)
            ]
            self.assertEqual([f.result() for f in futures], ["a" * 32, "b" * 32])
        self.assertIsNone(request_context.get())
