"""Request correlation and completion, including Django-generated error responses."""

import logging
import re
import time
import uuid

from django.conf import settings
from django.core.exceptions import BadRequest, PermissionDenied, SuspiciousOperation
from django.http import Http404
from django.urls import Resolver404, resolve

from .logging import log_event, request_context


def normalized_route(request):
    try:
        match = request.resolver_match or resolve(request.path_info)
    except Resolver404:
        return "unmatched"
    route = match.route
    # Only route declarations, never the path, resolver kwargs or query string.
    return route if len(route) <= 240 else "matched"


class RequestLoggingMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        supplied = request.META.get("HTTP_X_REQUEST_ID", "")
        request_id = (
            supplied
            if settings.DATALENS_TRUST_REQUEST_ID
            and re.fullmatch(r"[0-9a-f]{32}", supplied)
            else uuid.uuid4().hex
        )
        request.request_id = request_id
        method = (
            request.method
            if request.method
            in {
                "GET",
                "HEAD",
                "POST",
                "PUT",
                "PATCH",
                "DELETE",
                "OPTIONS",
                "TRACE",
                "CONNECT",
            }
            else "OTHER"
        )
        token = request_context.set({"request_id": request_id, "method": method})
        started = time.monotonic()
        try:
            response = self.get_response(request)
            route = normalized_route(request)
            request_context.set(
                {
                    **request_context.get(),
                    "route": route,
                    "status_code": response.status_code,
                    "duration_ms": round((time.monotonic() - started) * 1000, 3),
                }
            )
            response["X-Request-ID"] = request_id
            if not (route in {"health/", "ready/"} and response.status_code < 400):
                level = (
                    logging.ERROR
                    if response.status_code >= 500
                    else logging.WARNING
                    if response.status_code >= 400
                    else logging.INFO
                )
                log_event("http.request.completed", level=level)
            return response
        finally:
            request_context.reset(token)

    def process_exception(self, request, exception):
        if isinstance(exception, PermissionDenied):
            log_event("auth.authorization.denied", level=logging.WARNING)
            return None
        if isinstance(exception, (Http404, BadRequest, SuspiciousOperation)):
            # Django owns expected 4xx/security conversion and its security event.
            return None
        request._datalens_exception_logged = True
        request_context.set(
            {**request_context.get(), "route": normalized_route(request)}
        )
        # Formatter emits only safe classification and stack locations.
        logging.getLogger("datalens").error(
            "",
            extra={"event": "request.exception"},
            exc_info=(type(exception), exception, exception.__traceback__),
        )
