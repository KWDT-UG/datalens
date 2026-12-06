"""Strict production configuration parsing without disclosing secret values."""

import os
import re
from ipaddress import ip_address
from pathlib import Path
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from django.core.mail.backends.base import BaseEmailBackend
from django.utils.module_loading import import_string


def required_value(name):
    value = os.environ.get(name, "").strip()
    if not value:
        raise ImproperlyConfigured(f"{name} must be explicitly configured.")
    return value


def secret_value(name, *, required=False):
    file_name = name + "_FILE"
    if name in os.environ and file_name in os.environ:
        raise ImproperlyConfigured(f"Configure only one of {name} and {file_name}.")
    if file_name in os.environ:
        try:
            value = (
                Path(os.environ[file_name]).read_text(encoding="utf-8").rstrip("\r\n")
            )
        except (OSError, ValueError, UnicodeError):
            raise ImproperlyConfigured(f"{file_name} could not be read.") from None
        if not value.strip():
            raise ImproperlyConfigured(f"{file_name} must contain a nonempty secret.")
    else:
        value = os.environ.get(name, "")
    if required and not value.strip():
        raise ImproperlyConfigured(f"{name} or {file_name} must be configured.")
    return value


def strict_bool(name, default):
    value = os.environ.get(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
        raise ImproperlyConfigured(f"{name} must be a boolean.")
    return normalized in {"true", "1", "yes", "on"}


def https_url(name, value, *, origin_only=False):
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme == "https"
            and parsed.hostname
            and not parsed.username
            and not parsed.password
            and "*" not in parsed.netloc
            and not parsed.fragment
            and not parsed.query
            and not any(character.isspace() for character in value)
            and parsed.port != 0
        )
        if origin_only:
            valid = valid and not parsed.path
    except ValueError:
        valid = False
    if not valid:
        raise ImproperlyConfigured(f"{name} must contain explicit HTTPS URLs.")
    return value


def readable_file_path(name):
    """Validate a public certificate path without loading it as a secret value."""
    value = required_value(name)
    path = Path(value)
    if not path.is_absolute() or not path.is_file():
        raise ImproperlyConfigured(f"{name} must be an absolute readable file path.")
    try:
        with path.open("rb") as certificate:
            nonempty = bool(certificate.read(1))
    except OSError:
        raise ImproperlyConfigured(
            f"{name} must be an absolute readable file path."
        ) from None
    if not nonempty:
        raise ImproperlyConfigured(f"{name} must reference a nonempty file.")
    return value


def bounded_int(name, *, default, minimum, maximum):
    value = os.environ.get(name, str(default))
    if not value.isascii() or not value.isdecimal():
        raise ImproperlyConfigured(
            f"{name} must be an integer from {minimum} to {maximum}."
        )
    parsed = int(value)
    if not minimum <= parsed <= maximum:
        raise ImproperlyConfigured(
            f"{name} must be an integer from {minimum} to {maximum}."
        )
    return parsed


def database_host(name):
    """Keep libpq on a single TCP target, where verify-full is enforced."""
    value = required_value(name)
    valid = False
    if not any(character in value for character in "/@,%"):
        try:
            ip_address(value)
            valid = True
        except ValueError:
            dns_name = value.removesuffix(".")
            valid = (
                len(dns_name) <= 253
                and not re.fullmatch(r"[0-9.]+", dns_name)
                and all(
                    re.fullmatch(
                        r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label
                    )
                    for label in dns_name.split(".")
                )
            )
    if not valid:
        raise ImproperlyConfigured(f"{name} must be a single DNS name or IP address.")
    return value


def validate_email_backend(path):
    """Import the configured class without constructing or contacting a provider."""
    try:
        backend = import_string(path)
        valid = (
            isinstance(backend, type)
            and issubclass(backend, BaseEmailBackend)
            and backend is not BaseEmailBackend
        )
    except Exception:
        valid = False
    if not valid:
        raise ImproperlyConfigured(
            "DJANGO_EMAIL_BACKEND must reference an importable email backend class."
        ) from None
