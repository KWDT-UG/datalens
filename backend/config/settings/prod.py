"""Opt-in HTTPS deployment settings; dev/test retain their local defaults."""

import os
import re

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403
from .production_env import (
    bounded_int,
    database_host,
    https_url,
    readable_file_path,
    required_value,
    secret_value,
    strict_bool,
    validate_email_backend,
)

if strict_bool("DJANGO_DEBUG", False):
    raise ImproperlyConfigured("DJANGO_DEBUG must be false in production.")
DEBUG = False
SECRET_KEY = secret_value("DJANGO_SECRET_KEY", required=True)
if (
    len(SECRET_KEY) < 50
    or len(set(SECRET_KEY)) < 5
    or SECRET_KEY.startswith("django-insecure-")
):
    raise ImproperlyConfigured("DJANGO_SECRET_KEY must be a strong production secret.")

ALLOWED_HOSTS = [
    host.strip() for host in required_value("DJANGO_ALLOWED_HOSTS").split(",")
]
# Require explicit names/IPs. Wildcards, schemes and ports must not broaden Host trust.
if any(
    not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*|\[[0-9A-Fa-f:]+\]", host)
    for host in ALLOWED_HOSTS
):
    raise ImproperlyConfigured(
        "DJANGO_ALLOWED_HOSTS must contain explicit host names or IPs."
    )

if os.environ.get("POSTGRES_SSLMODE", "verify-full") != "verify-full":
    raise ImproperlyConfigured("POSTGRES_SSLMODE must be verify-full in production.")

DATABASES["default"] = {  # noqa: F405
    **DATABASES["default"],  # noqa: F405
    "NAME": required_value("POSTGRES_DB"),
    "USER": required_value("POSTGRES_USER"),
    "HOST": database_host("POSTGRES_HOST"),
    "PASSWORD": secret_value("POSTGRES_PASSWORD", required=True),
    "OPTIONS": {
        "sslmode": "verify-full",
        # GSSAPI otherwise takes precedence over certificate-verified TLS.
        "gssencmode": "disable",
        "sslrootcert": readable_file_path("POSTGRES_SSLROOTCERT"),
        "connect_timeout": bounded_int(
            "POSTGRES_CONNECT_TIMEOUT",
            default=5,
            minimum=1,
            maximum=60,
        ),
    },
}
EMAIL_HOST_PASSWORD = secret_value("DJANGO_EMAIL_HOST_PASSWORD")
MAILTRAP_API_KEY = secret_value("MAILTRAP_API_KEY")
# Console/file mail backends expose reset/invitation tokens; dummy/local-memory
# backends silently discard them. A production delivery transport is explicit.
if MAILTRAP_API_KEY:
    required_value("MAILTRAP_USE_SANDBOX")
    if strict_bool("MAILTRAP_USE_SANDBOX", True):
        raise ImproperlyConfigured("MAILTRAP_USE_SANDBOX must be false in production.")
    MAILTRAP_USE_SANDBOX = False
else:
    EMAIL_BACKEND = required_value("DJANGO_EMAIL_BACKEND")
    if EMAIL_BACKEND in {
        "django.core.mail.backends.console.EmailBackend",
        "django.core.mail.backends.filebased.EmailBackend",
        "django.core.mail.backends.locmem.EmailBackend",
        "django.core.mail.backends.dummy.EmailBackend",
    }:
        raise ImproperlyConfigured(
            "DJANGO_EMAIL_BACKEND must provide production email delivery."
        )
    validate_email_backend(EMAIL_BACKEND)
    if EMAIL_BACKEND == "django.core.mail.backends.smtp.EmailBackend":
        EMAIL_USE_TLS = strict_bool("DJANGO_EMAIL_USE_TLS", False)
        EMAIL_USE_SSL = strict_bool("DJANGO_EMAIL_USE_SSL", False)
        if EMAIL_USE_TLS == EMAIL_USE_SSL:
            raise ImproperlyConfigured(
                "Enable exactly one of DJANGO_EMAIL_USE_TLS or DJANGO_EMAIL_USE_SSL."
            )

CSRF_TRUSTED_ORIGINS = [
    https_url("DJANGO_CSRF_TRUSTED_ORIGINS", origin.strip(), origin_only=True)
    for origin in required_value("DJANGO_CSRF_TRUSTED_ORIGINS").split(",")
]
FRONTEND_APP_URL = https_url("FRONTEND_APP_URL", required_value("FRONTEND_APP_URL"))

for _name in (
    "DJANGO_SECURE_SSL_REDIRECT",
    "DJANGO_SESSION_COOKIE_SECURE",
    "DJANGO_CSRF_COOKIE_SECURE",
    "DATALENS_AUTH_COOKIE_SECURE",
):
    if not strict_bool(_name, True):
        raise ImproperlyConfigured(f"{_name} must be true in production.")
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
DATALENS_AUTH_COOKIE_SECURE = True
if DATALENS_AUTH_COOKIE_SAMESITE not in {"Lax", "Strict"}:  # noqa: F405
    raise ImproperlyConfigured("DATALENS_AUTH_COOKIE_SAMESITE must be Lax or Strict.")

# Only trust this header when an ingress strips/overwrites untrusted client values
# and direct backend access is restricted to that ingress/private probes.
SECURE_PROXY_SSL_HEADER = (
    ("HTTP_X_FORWARDED_PROTO", "https")
    if strict_bool("DJANGO_TRUST_X_FORWARDED_PROTO", False)
    else None
)
# Private HTTP probes need no credentials. Host validation still applies.
SECURE_REDIRECT_EXEMPT = [r"^health/$", r"^ready/$"]
