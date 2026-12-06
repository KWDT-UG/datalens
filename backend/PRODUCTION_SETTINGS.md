# Production settings contract

Select `DJANGO_SETTINGS_MODULE=config.settings.prod` explicitly. The existing
management/WSGI defaults and development/test settings remain unchanged. This
module requires HTTPS and refuses development configuration; the current HTTP
rehearsal must continue using its existing settings until a final deployment is
approved.

## Required configuration

| Variable | Contract |
| --- | --- |
| `DJANGO_SECRET_KEY` or `DJANGO_SECRET_KEY_FILE` | At least 50 characters and five distinct characters; no `django-insecure-` prefix. Generate a random production value. |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_HOST` | Explicit, nonempty values. The host must be one DNS name, IPv4 address or bare IPv6 address matching the server certificate identity. Unix/abstract sockets, host lists, URL schemes and embedded ports are rejected. |
| `POSTGRES_PASSWORD` or `POSTGRES_PASSWORD_FILE` | Explicit, nonempty password. |
| `POSTGRES_SSLROOTCERT` | Absolute path to a readable, nonempty PostgreSQL CA certificate file. This public CA path is passed to the driver, not loaded as a password. |
| `DJANGO_ALLOWED_HOSTS` | Explicit comma-separated host names or IPs; no wildcard, URL scheme or port. Bracket IPv6 addresses. Include the actual Host used by private probes. |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | Explicit comma-separated HTTPS origins, including any required port; no wildcard, path, query or user information. |
| `FRONTEND_APP_URL` | Explicit HTTPS frontend URL for invitation/password-reset links. No user information, query or fragment. |

`POSTGRES_SSLMODE` defaults to `verify-full` and rejects every other value.
`POSTGRES_CONNECT_TIMEOUT` defaults to 5 seconds and accepts integers from 1–60.
The database `OPTIONS` pass `sslmode`, `sslrootcert`, `connect_timeout` and
`gssencmode=disable` to PostgreSQL's driver. Disabling GSSAPI encryption ensures
it cannot take precedence over certificate-verified TLS, as described in the
[libpq SSL mode documentation](https://www.postgresql.org/docs/18/libpq-connect.html#LIBPQ-CONNECT-SSLMODE). `POSTGRES_PORT` retains the existing default of `5432`.
The connection timeout does not provide a query execution deadline.

## HTTPS and cookies

`DJANGO_DEBUG` defaults to false and rejects true. These flags default to true
and reject false: `DJANGO_SECURE_SSL_REDIRECT`, `DJANGO_SESSION_COOKIE_SECURE`,
`DJANGO_CSRF_COOKIE_SECURE`, and `DATALENS_AUTH_COOKIE_SECURE`.
Malformed boolean values fail startup. `DATALENS_AUTH_COOKIE_SAMESITE` defaults
to `Lax`; `Strict` is also accepted.

`DJANGO_TRUST_X_FORWARDED_PROTO` defaults to false. Set it true only when the
controlled ingress overwrites incoming `X-Forwarded-Proto` and direct backend
access is restricted to that ingress and private probes. It then trusts
`X-Forwarded-Proto: https`. TLS termination, certificates and HSTS policy still
require final deployment validation; HSTS is currently unset.

`GET /health/` remains unauthenticated liveness. `GET /ready/` executes `SELECT 1`
and returns `{"status":"ready"}` with HTTP 200, or generic
`{"status":"unavailable"}` with HTTP 503 for database errors. Readiness uses
`Cache-Control: no-store` and exposes no database diagnostics. Only these exact
paths are exempt from HTTPS redirects; Host validation still applies. Keep
probes on the private network; readiness does not verify migration currency,
email delivery or static/media availability.

## Email and secret files

If `MAILTRAP_API_KEY` or `MAILTRAP_API_KEY_FILE` is configured,
`MAILTRAP_USE_SANDBOX` must explicitly be false. Otherwise,
`DJANGO_EMAIL_BACKEND` must explicitly select an importable class derived from
Django's `BaseEmailBackend`; the base class itself and non-backend objects are
rejected without exposing underlying import errors. Startup validation imports
the class but does not instantiate it or contact a transport. Django's
console, file, local-memory and dummy backends are rejected in this case.
For Django's SMTP backend, explicitly enable exactly one of
`DJANGO_EMAIL_USE_TLS=true` (STARTTLS) or `DJANGO_EMAIL_USE_SSL=true` (implicit
TLS); both default false, and neither/both enabled or malformed boolean values
fail startup. Configure the relay host/port and verify certificate-validated
SMTP delivery before release. Custom delivery backends must enforce and verify
their own protected transport. Mailtrap bypasses Django's SMTP backend. `DJANGO_EMAIL_HOST_PASSWORD_FILE` is supported
as an alternative to `DJANGO_EMAIL_HOST_PASSWORD`.

For each supported secret, setting both its direct variable and its `_FILE`
variable fails startup, even if the direct value is empty. Secret files must be
readable and nonempty. Their trailing CR/LF characters are removed; other
characters are preserved. Read failures expose neither paths nor contents.
File values are read at process startup, so rotation requires restarting the
application. The backend does not mount files or rotate credentials itself.
Provider failure logs and rendered delivery exceptions use generic text;
password-reset delivery warnings omit provider tracebacks.

## Image and release validation still required

The Dockerfile retains `python:3.12-slim`. Its shared `base` installs runtime
requirements; `development` adds development requirements and retains root for
bind-mounted commands. The final/default `production` target derives directly
from `base`, runs as UID/GID `10001:10001`, and owns `/app/staticfiles` and
`/app/media`. Both targets inherit the executable Gunicorn startup command;
Compose can override `CMD`. Local credentials, SQLite files, caches and runtime
data are excluded from the build context.

Source tests verify settings parsing, file handling, readiness and process
signal behavior. Temporary dummy CA files prove configuration wiring only.
A fresh production image build/publication, package scan and dependency lock
choice, non-root runtime and mounted-volume/file permissions, static collection
and media serving, real PostgreSQL TLS success and wrong-CA/hostname/password
failures, actual email delivery, HTTPS/HSTS and final Compose secret mounts
remain release gates. Existing images and deployment secrets are unaffected by
these source changes.
