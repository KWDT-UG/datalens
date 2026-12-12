"""Source-sanitized operational logging. Never serialize a LogRecord wholesale."""

import contextvars
import json
import logging
import os
import re
import sys
import traceback
from datetime import UTC, datetime

request_context = contextvars.ContextVar("datalens_log_context", default=None)
EVENTS = {
    "application.log": "Application diagnostic event.",
    "http.request.completed": "HTTP request completed.",
    "request.exception": "Unhandled request exception.",
    "auth.authentication.failed": "Authentication failed.",
    "auth.authorization.denied": "Authorization denied.",
    "database.connection.failed": "Database connection unavailable.",
    "email.delivery.failed": "Transactional email delivery failed.",
    "security.request.rejected": "Request rejected by security policy.",
    "server.starting": "Application server starting.",
    "server.ready": "Application server ready.",
    "server.stopped": "Application server stopped.",
    "worker.started": "Application worker started.",
    "worker.stopped": "Application worker stopped.",
    "worker.timeout": "Application worker timed out.",
    "worker.failed": "Application worker failed.",
    "server.error": "Application server diagnostic event.",
}
ERROR_TYPES = {
    "ValueError",
    "TypeError",
    "RuntimeError",
    "KeyError",
    "AttributeError",
    "OperationalError",
    "InterfaceError",
    "DatabaseError",
    "IntegrityError",
    "PermissionDenied",
    "AuthenticationFailed",
    "NotAuthenticated",
    "Http404",
    "DisallowedHost",
    "SuspiciousOperation",
    "EmailDeliveryError",
    "TimeoutError",
    "ConnectionError",
    "ImproperlyConfigured",
}


def error_type(error):
    name = type(error).__name__
    return name if name in ERROR_TYPES else "Exception"


def log_event(event, *, level=logging.INFO, error=None, logger_name="datalens"):
    extra = {"event": event}
    if error is not None:
        extra["error_type"] = error_type(error)
    logging.getLogger(logger_name).log(level, "", extra=extra)


def log_authentication_failure(sender, **kwargs):
    # The signal includes credentials and the request. Do not inspect either.
    log_event("auth.authentication.failed", level=logging.WARNING)


def safe_metadata(value):
    return value if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,127}", value) else None


def fallback_log(record):
    """Do not inspect messages, exception data or context on an error path."""
    name = getattr(record, "name", "")
    server = isinstance(name, str) and name.startswith("gunicorn")
    event = "server.error" if server else "application.log"
    return json.dumps(
        {
            "schema_version": 1,
            "timestamp": datetime.now(UTC).isoformat(),
            "level": "ERROR",
            "service": "backend",
            "component": "gunicorn" if server else "django",
            "environment": safe_metadata(
                os.getenv("DATALENS_ENVIRONMENT", "development")
            )
            or "unknown",
            "event": event,
            "message": EVENTS[event],
        },
        ensure_ascii=True,
        separators=(",", ":"),
    )


def safe_handler_error(record):
    # StreamHandler.handleError dumps raw messages/arguments when raiseExceptions
    # is enabled (Python's default). Never delegate to that fallback.
    try:
        sys.stderr.write(fallback_log(record) + "\n")
    except Exception:
        # A failed stderr must not trigger recursive logging or expose the record.
        pass


class SafeStreamHandler(logging.StreamHandler):
    def handleError(self, record):  # noqa: N802 -- standard logging API
        safe_handler_error(record)


class JsonFormatter(logging.Formatter):
    """Fixed messages and explicit fields also protect third-party loggers."""

    def format(self, record):
        try:
            return self._format(record)
        except Exception:
            return fallback_log(record)

    def _format(self, record):
        event = getattr(record, "event", "application.log")
        if not isinstance(event, str) or event not in EVENTS:
            event = "application.log"
        if record.name.startswith("django.security"):
            event = "security.request.rejected"
        if record.name == "django.request" and record.exc_info:
            event = "request.exception"
        component = "gunicorn" if record.name.startswith("gunicorn") else "django"
        if component == "gunicorn":
            event = "server.error"
            # Classify the unformatted server template; never include arguments.
            for prefix, name in (
                ("Starting gunicorn", "server.starting"),
                ("Listening at:", "server.ready"),
                ("Shutting down:", "server.stopped"),
                ("Booting worker", "worker.started"),
                ("Worker exiting", "worker.stopped"),
                ("WORKER TIMEOUT", "worker.timeout"),
                ("Worker ", "worker.failed"),
            ):
                if isinstance(record.msg, str) and record.msg.startswith(prefix):
                    event = name
                    break
        payload = {
            "schema_version": 1,
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname
            if record.levelname in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
            else "ERROR",
            "service": "backend",
            "component": component,
            "environment": safe_metadata(
                os.getenv("DATALENS_ENVIRONMENT", "development")
            )
            or "unknown",
            "event": event,
            "message": EVENTS[event],
        }
        version = safe_metadata(os.getenv("APP_VERSION", ""))
        if version:
            payload["version"] = version
        payload.update(request_context.get() or {})
        classification = getattr(record, "error_type", None)
        if isinstance(classification, str) and (
            classification in ERROR_TYPES or classification == "Exception"
        ):
            payload["error_type"] = classification
        if record.exc_info and record.exc_info[0]:
            payload["error_type"] = error_type(record.exc_info[1])
            # Locations only: no source lines, local variables, messages or chains.
            payload["stack"] = [
                {
                    "file": os.path.basename(frame.filename),
                    "function": frame.name,
                    "line": frame.lineno,
                }
                for frame in traceback.extract_tb(record.exc_info[2])[-20:]
            ]
        return json.dumps(payload, ensure_ascii=True, separators=(",", ":"))


class RequestDiagnosticFilter(logging.Filter):
    def filter(self, record):
        if record.name != "django.request":
            return True
        request = getattr(record, "request", None)
        status_code = getattr(record, "status_code", 500)
        return (
            bool(record.exc_info)
            and isinstance(status_code, int)
            and status_code >= 500
        ) and not getattr(request, "_datalens_exception_logged", False)


def logging_config():
    level = os.getenv("DATALENS_LOG_LEVEL", "INFO").upper()
    # Production never enables DEBUG, even via a mistakenly supplied variable.
    if level not in {"INFO", "WARNING", "ERROR", "CRITICAL"}:
        level = "INFO"
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"json": {"()": JsonFormatter}},
        "filters": {"request_diagnostic": {"()": RequestDiagnosticFilter}},
        "handlers": {
            "logging_null": {"class": "logging.NullHandler"},
            "console": {
                "()": SafeStreamHandler,
                "level": level,
                "stream": "ext://sys.stdout",
                "formatter": "json",
                "filters": ["request_diagnostic"],
            },
        },
        "root": {"handlers": ["console"], "level": level},
        "loggers": {
            "datalens": {"handlers": ["console"], "level": level, "propagate": False},
            "django": {"handlers": ["console"], "level": level, "propagate": False},
            "django.server": {"handlers": ["logging_null"], "propagate": False},
            "django.db.backends": {"handlers": ["logging_null"], "propagate": False},
        },
    }
