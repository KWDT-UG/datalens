# Structured application logging handover

Date: 2026-12-11. Status: implementation and VM runtime verification reviewed;
production acceptance blocked by native-output privacy and remaining release gates.
Source requirement: `notes/benedict-bot/production-ready-application-logging.md`.
The infrastructure installer remains unchanged. A subsequent authorized test-VM
update installed the safe structured Vector policy and logging build, seeded
synthetic records, and verified request IDs in the rendered UI; see the
[follow-up handover](structured-logging-followup.md).

## Changes and ownership

The backend emits source-sanitized JSON through standard Python logging. A fixed
message catalogue and explicit field allowlist replace arbitrary messages and
exception text. Request-local context provides correlation without retaining
request contents. Django records application completion; Nginx records ingress
completion, including upstream failures. These are two different events, joined
by request ID, rather than duplicate copies of one access event. Gunicorn access
logging is disabled; server and worker lifecycle events remain enabled.

| Files | Purpose |
| --- | --- |
| `backend/apps/common/logging.py` | JSON formatter, fixed event catalogue, safe error classes, context, logger configuration |
| `backend/apps/common/middleware.py` | IDs, timing, normalized routes, completion and exception diagnostics |
| `backend/config/settings/base.py` | Install correlation middleware first; configure logging |
| `backend/apps/common/exceptions.py` | DRF authentication/authorization failure classification |
| `backend/apps/common/apps.py`, `admin_auth.py`, `auth.py`, `email.py` | Credential-failure signal, admin account-policy denials and safe email events; remove identifiers and duplicate logs |
| `backend/config/urls.py` | Explicit readiness database connectivity failure event |
| `backend/config/gunicorn.py`, `docker-entrypoint.sh` | Safe pre-Django server logs; preserve signal delivery and bind behavior |
| Backend/frontend Dockerfiles, `frontend/scripts/logging-metadata.mjs` | Bake validated version/environment metadata into images |
| Maintained Nginx configurations in `frontend/nginx`, `deploy/production`, `deploy/onprem-test` | JSON access events, ingress IDs, safe routes, successful probe/static suppression, redirect correction |
| `deploy/production/docker-compose.yml`, `check.py` | Durable journald, compatible installer merge, restricted PostgreSQL policy and effective-config preflight |
| CI/release/staging workflows | Runtime verification and release metadata propagation |
| `backend/tests/test_logging*.py`, `tests/deployment/test_logging*.py` | Contract/privacy, real servers, metadata and Compose merge checks |

No migrations, API payload changes, business audit replacements, JavaScript browser
telemetry, new logging services or production-side image builds are introduced.
The older bundle under `notes/deploy/production` is not the supported release bundle.
The separate cached-image rehearsal at `deploy/onprem-test` remains metadata-independent
(environment=test, version omitted) to preserve its offline cached-image contract.

## Contract version 1

One JSON object per physical line for Django, Gunicorn and Nginx access events.
Native Nginx error logs, PostgreSQL stderr and Gunicorn pre-logger/direct-stderr
startup failures are documented exceptions.

| Field | Type | Required / availability |
| --- | --- | --- |
| `schema_version` | integer | Required, `1` |
| `timestamp` | string | Required, ISO 8601 UTC; Nginx image timezone is UTC |
| `level` | string enum | Required: DEBUG, INFO, WARNING, ERROR, CRITICAL; production does not enable DEBUG |
| `service` | string enum | Required: backend or frontend; postgres is collector-enriched for native events |
| `component` | string enum | Required: django, gunicorn, nginx; postgresql for normalized native events |
| `environment` | string | Required; production/staging metadata supplied by images/Compose; local default development |
| `version` | string | Backend omits when unavailable; versioned Nginx builds include the release; unversioned Nginx builds use an empty string; cached rehearsal omits it |
| `event` | string enum | Required; fixed catalogue below |
| `message` | string | Required; fixed sanitized text, never request/exception/provider text |
| `request_id` | string | Present on request-related events: 32 lowercase hexadecimal characters |
| `method` | string enum | Present on request events; known methods or OTHER |
| `route` | string | Django route declaration (maximum 240 characters), matched/unmatched fallback; Nginx category api/frontend/static/health/ready |
| `status_code` | integer | Present on completion events, HTTP status |
| `duration_ms` | nonnegative number | Django completion only; monotonic elapsed time |
| `error_type` | string enum | Optional allowlisted exception class, otherwise Exception |
| `stack` | array of objects | Optional exception locations only; at most 20 objects with file/function strings and integer line; no locals, source, messages or chains |
| `duration_seconds` | nonnegative number | Nginx native access timing extension; collector converts to duration_ms |
| `upstream_status` | string | Nginx native extension; may be empty, dash, or a retry sequence |
| `upstream_duration_seconds` | string | Nginx native extension; same availability/retry caveat |

No nullable fields are emitted; treat the Nginx empty version as unavailable. Optional fields are omitted when unavailable.
Nginx timing is kept in its actual units; no false millisecond values are emitted.
Upstream strings must not be assumed to be scalar numbers. Do not manufacture
request IDs for PostgreSQL or server lifecycle events.

## Events

| Event | Meaning |
| --- | --- |
| http.request.completed | Django response completed; INFO success/redirect, WARNING 4xx, ERROR 5xx |
| http.ingress.completed | Nginx ingress completion, including responses without a Django response |
| request.exception | Unhandled view exception or fallback Django request exception; classification and safe stack only |
| auth.authentication.failed | Invalid login or DRF authentication failure |
| auth.authorization.denied | DRF permission/CSRF failure |
| security.request.rejected | Django security logger event, including rejected Host/CSRF |
| database.connection.failed | Failed readiness database query |
| email.delivery.failed | Transactional provider failure; no recipient, user ID, body or provider exception |
| server.starting / server.ready / server.stopped | Gunicorn lifecycle (ready means listening, not database readiness) |
| worker.started / worker.stopped | Gunicorn worker lifecycle |
| worker.timeout / worker.failed | Gunicorn timeout/crash template classification |
| server.error | Other sanitized Gunicorn diagnostic; severity is preserved, so this can be INFO |
| application.log | Other Python logger event; arbitrary text discarded, severity preserved |

A 500 normally generates one exception diagnostic plus one completion event.
Django's repeated error response log is filtered after the diagnostic has been
emitted. Completion is not a duplicate diagnostic. Successful health/readiness
requests and static asset responses below 400 are suppressed; failures remain.

## Trust and source privacy

Nginx always generates `$request_id`, overwrites incoming X-Request-ID, forwards it,
hides any upstream X-Request-ID response header, and supplies one external header
with `always`, including redirects/errors. Slash redirects are relative, preserving
public ports and a TLS-terminating proxy's external scheme. Django accepts exactly 32 lowercase hex
characters only when DATALENS_TRUST_REQUEST_ID is enabled. Otherwise it generates
a new ID, even for syntactically valid incoming IDs. Context is reset in finally.

Production Compose enables trust because backend ports are not published and
only the ingress should send application requests. This is a network trust
assumption, not cryptographic authentication. Preserve ingress isolation; any
future published backend or alternative ingress must disable trust or introduce
a verified peer policy. Private direct probes get a new ID when no ID is supplied.

Structured application/access logs exclude request/response bodies, auth/session headers, raw
query strings, raw paths, client IPs, account/beneficiary IDs, financial records,
email addresses, tokens, SQL or arbitrary exception/provider messages. Normalized
Django routes contain parameter names rather than their values. Unmatched paths
are logged as unmatched. Third-party Python text is replaced with a fixed message. Malformed records and
output failures use safe fallbacks instead of stdlib raw message/argument dumps.
Handler thresholds enforce the configured INFO-or-higher default even when a
library explicitly sets its own DEBUG logger level.
The production settings' existing ban on console/file email delivery remains.
Development console mail is an explicit development-only exception and can print
synthetic email contents; never use it with real beneficiary data.

### Native-log limitations requiring production review

Gunicorn logger calls are structured, but Gunicorn itself prints some invalid
configuration, option values and AppImportError startup failures directly to
stderr before or outside its logger. Those messages can contain configured
values or exception text and are NOT sanitized by SafeGunicornLogger. The
runtime startup-failure test captures a synthetic missing-callable case in
[samples/gunicorn-startup-failure.txt](samples/gunicorn-startup-failure.txt).
Do not put secrets in Gunicorn options or import paths. A stricter policy needs
an independently reviewed source-side stderr adapter; collector filtering alone
cannot undo native text already written to journald.


Nginx `error_log /dev/stderr warn` is native text. Expected missing-file diagnostics
are suppressed with log_not_found off, but upstream/invalid-request errors may
contain request lines, query strings, client addresses or paths. Nginx access-log
JSON escaping does not sanitize its error log. Fatal configuration/startup output
can also be native text. Blanket source-level redaction of native error messages
is NOT implemented. Suppressing all native errors would lose required operations
visibility. A separate source-side sanitizer or explicitly accepted restricted
native-log policy is needed for a strict zero-sensitive-data guarantee.

PostgreSQL uses native stderr (logging_collector=off), UTC and prefix
`%m [%p] %e ` (timestamp, PID, SQLSTATE). Startup/shutdown, warnings/errors,
authentication failures and deadlocks remain visible. log_error_verbosity=terse
omits DETAIL/HINT/QUERY/CONTEXT; statements, parameters, duration/slow-query samples,
connection/disconnection chatter and lock-wait SQL diagnostics are disabled.
log_min_error_statement=panic effectively suppresses ordinary failing statements.
Nevertheless primary PostgreSQL messages can themselves contain values, role
names, client addresses, object names or malformed input. PANIC diagnostics and
external image/entrypoint output remain native exceptions. Therefore this policy
reduces exposure but does NOT satisfy an absolute ban on all sensitive native
error text. VM verification on the exact hardened PostgreSQL 18.7 image now
confirms that primary messages can carry sensitive test values into journald.
See [the native-output review](native-output-review.md).

Do not enable log_statement, slow-query SQL text, auto_explain, unrestricted
connection logging or verbose error details to troubleshoot production.
Performance diagnosis initially uses request durations and classifications.

## Actual stdout/stderr and samples

Captured from disposable local fixtures using actual Gunicorn 23, Django 5.2 and
Nginx 1.31 (not production containers):

- [Django stdout](samples/django.jsonl): a successful normalized request and one failed request.
- [Gunicorn stderr](samples/gunicorn.jsonl): server and worker startup/shutdown.
- [Nginx stdout](samples/nginx.jsonl): correlated API, failed probe and failed static request.
- [Nginx stderr](samples/nginx-native-stderr.txt): empty for these normal fixtures; not proof that native errors are always safe.

Sample versions and IDs belong to test fixtures. A startup import failure also produces structured server/worker failure events
plus the native Gunicorn AppImportError line described above.

Captured hardened PostgreSQL 18.7 stdout/stderr and Docker journal samples are
now available in the local-only evidence archive (`notes/logging/vm-2026-12-11`). Its actual
native prefix includes UTC timestamp, PID, SQLSTATE and severity; primary text
remains potentially sensitive. Production entrypoint/management command output can also be
plain text and must not be parsed as JSON or passed through blindly.

## Configuration and release compatibility

| Setting | Default / behavior |
| --- | --- |
| DATALENS_LOG_LEVEL | INFO; accepts INFO/WARNING/ERROR/CRITICAL; DEBUG and invalid values fall back to INFO |
| DATALENS_TRUST_REQUEST_ID | False in base settings; production Compose sets true for ingress-isolated networking |
| DATALENS_ENVIRONMENT | development locally; production in release images/Compose; staging in staging image builds |
| APP_VERSION | Optional validated release identifier; tagged release/commit SHA baked into images by CI |
| frontend build DATALENS_ENVIRONMENT | production default; staging workflow supplies staging; validates production/staging/development/test |
| TZ | UTC in both frontend runtime image targets |

The same tagged release supplies images and deploy/production files. New production/image Nginx
configs require the baked `/etc/nginx/conf.d/00-logging-metadata.conf`; do not mount
them into old images. Existing digest pinning, TLS, role separation, migrations,
health checks, secret files, unprivileged users and image publication remain.
Neither the installer nor its managed override is modified.

Production Compose defaults all four services to journald with only a tag option;
local docker-compose.yml retains its previous logging behavior. The existing
installer override's `options: !override` replaces logging options cleanly and
requires Compose 2.24.4+. Preflight includes the discovered override and migration
profile, rejects mismatched drivers/options, and never prints rendered secrets.
Explicit custom merges use repeatable `check.py --override FILE` and the same
ordered `-f` files for deployment commands.

## Required Vector changes — infrastructure-owner handoff

At initial handover no collector configuration had changed. The authorized test-VM
follow-up now implements the safe policy in deploy/logging; see
[executed results](structured-logging-followup.md). The unmodified installer-generated
sanitize transform intentionally reduces each event to generic text, timestamp,
service, level, outcome, marker and selected numeric fields. It discards event,
request_id, route, version, environment, component and stack. New application logs
will reach journald, but full correlation in VictoriaLogs will not work until
these separately managed changes are reviewed and applied:

1. Keep the journald source and current service filter, but recognize migration
   containers and classify service by Docker journal tag or validated Compose
   identity. Preserve operations-event handling separately.
2. Parse the journal MESSAGE/message JSON only for known application sources.
   Accept schema_version=1 and known component/event pairs. Do not replace the
   journal envelope wholesale with untrusted parsed fields.
3. Add allowlisted schema_version, component, environment, version, event,
   request_id, method, route, error_type, status_code and duration_ms to the output.
   Require IDs to match `^[0-9a-f]{32}$`, status to be 100..599, bounded strings,
   finite nonnegative durations and fixed enums. Missing fields stay absent.
   Routes must be source-normalized declarations/categories, never reconstructed
   from request URLs. Optionally retain validated stack locations; omit otherwise.
4. Reconstruct message from the fixed event catalogue rather than trusting arbitrary
   message text. Map severity from JSON level, since journald stdout/stderr priority
   does not reliably represent application severity. Retain journal timestamp as
   fallback; validate/normalize application timestamps to UTC.
5. For Nginx multiply numeric duration_seconds by 1000 to produce duration_ms.
   Preserve upstream retry sequences as bounded validated strings or explicitly
   parse them into arrays. Treat empty/dash as unavailable. Do not coerce them
   into a fabricated scalar zero. Update the existing one-hour duration ceiling
   deliberately if operational jobs require longer durations.
6. Native Nginx, PostgreSQL, entrypoint and management-command output takes a
   separate safe parser path. Export only validated severity, timestamp, SQLSTATE
   and process/service classifications; do not forward raw free text. Collector
   filtering is defense in depth and does not erase sensitive text already in
   journald; the native source limitation above remains.
7. Keep service/level as low-cardinality stream fields. Do not add request_id,
   route or version to stream identity. Request IDs should be searchable fields.
8. Test malformed JSON, forged metadata, unknown schema versions, native/multiline
   errors, retries, migration runs and a full Nginx-to-Django request before
   claiming centralized acceptance. Preserve operations backup/probe events.

### Stable container identities

Default Compose project: datalens-production. Docker tags match the unchanged
installer. Actual Docker journal metadata must be confirmed after recreation.

| Compose service | Default container name | journald tag |
| --- | --- | --- |
| backend | datalens-production-backend-1 | datalens-backend |
| frontend | datalens-production-frontend-1 | datalens-frontend |
| postgres | datalens-production-postgres-1 | datalens-postgres |
| migrate | datalens-production-migrate-run-<generated suffix> | datalens-migrate |

Compose labels `com.docker.compose.project` and `com.docker.compose.service` are
available on containers but are not automatically journal fields; the current
driver configuration does not export labels. Docker journald includes container
name/ID/tag metadata; verify the actual CONTAINER_TAG/SYSLOG_IDENTIFIER values.
Non-default project names require collector filter updates: the existing filter
only accepts container names beginning datalens-production-.

## Verification

Executed locally with Python 3.12.6, Django 5.2.20, Gunicorn 23.0.0, Nginx
1.31.10, Node and Docker Compose 5.8.1. The Docker Compose CLI can render configs
without a running Docker daemon. All fixtures use synthetic data and disposable
loopback listeners, never the production server.

| Check | Executed command | Result |
| --- | --- | --- |
| Backend suite (from backend/) | `python manage.py test --settings=config.settings.test --noinput` | 198 passed |
| Django checks (from backend/) | `python manage.py check --settings=config.settings.test` | No issues |
| Migration drift (from backend/) | `python manage.py makemigrations --check --dry-run --settings=config.settings.test` | No changes detected |
| Real server/Compose/metadata logging tests | `DATALENS_LOCAL_GUNICORN_TEST=1 DATALENS_LOCAL_NGINX_TEST=1 python -m unittest discover -s tests/deployment -p 'test_logging_*.py' -v` | 5 passed; four maintained Nginx configs covered with real version metadata |
| Deployment regressions | `python -m unittest discover -s tests/deployment -v` | 37 run, 29 passed, 8 skipped (opt-in server/VM checks); local server logging checks were separately enabled above |
| Lint | Ruff on changed backend Python files and new logging tests; E/F/I/UP/B rules on deployment checks | Passed |
| Whitespace | `git diff --check` | Passed |

The sandbox initially denied dependency downloads and loopback listeners. These
checks succeeded after approved execution outside those restrictions; initial
failed attempts are not presented as acceptance results. An independent read-only
review found version escaping, cached rehearsal, public redirect, expected-4xx and
early-mail-failure defects; failing regressions reproduced them before corrections.

Initial local verification lacked a Docker daemon. The subsequent Ubuntu VM
run passed 34 functional checks on the hardened PostgreSQL 18.7/Nginx 1.28.3
container stack, verified actual journald transport and ran all 198 backend tests
inside the backend image. It used current-source overlays on cached release
images after normal Dockerfile builds failed on registry DNS resolution. See
the local-only VM report (`notes/logging/vm-2026-12-11/report.md`) and [native privacy review](native-output-review.md).

Initial VM gates included full release Dockerfile builds. Local builds were later
completed during the 2026-12-12 review; see [current verification](requirements-review.md).
Still not completed: release publication/scans,
VM-specific legacy harnesses,
production deployment and GitHub-hosted CI. Native-output privacy failed the
strict source-privacy criterion even though all functional VM checks passed.
CI now runs the real local server fixtures and Compose rendering on Ubuntu and
uploads sanitized samples. No frontend React behavior changed.

## Deployment sequence and rollback

1. Review native-log privacy limitations with the infrastructure owner. Review and
   prepare the separate Vector field allowlist/parser update. No installer edit.
2. Require passing CI, publish the versioned images through the existing workflow,
   and obtain digests and the matching production configuration bundle. No builds
   on production. Retain the old image references and config as a rollback set.
3. On the operator's host, inspect persistent journald/collector health, confirm
   backups, inventory current driver settings, and run preflight with the exact
   override order. Retain the installer-managed override, existing project name,
   mounts, TLS, HBA, roles and database volume.
4. Apply the existing migration procedure if the broader release needs it; this
   logging change has no migrations. Recreate services using the established
   maintenance process. A PostgreSQL command/log-driver change requires database
   container recreation and a planned interruption; restart alone is insufficient.
5. Verify actual Docker log drivers/tags, health/readiness, login, email delivery,
   response IDs, absence of :8443 redirects and representative synthetic failures.
   Confirm the actual hardened image writes native diagnostics to stderr.
6. Apply/validate the separately approved Vector update and query one request ID
   across Nginx and Django in VMUI. Verify service/level parsing and operations
   events. Do not infer centralized success from local JSON samples.
7. Roll back images and configs together if needed; keep the journald driver or
   unchanged installer override so rollback does not silently revert collection.
   Preserve database volume, roles, secrets and all accumulated journal records.
   Roll back collector parsing separately without bypassing its privacy filters.

No production rollout, image publication or installer edits were made. The initial
disposable rehearsal preserved the existing stack. The later authorized test-VM
follow-up updated Vector and recreated backend/frontend, preserved PostgreSQL/data,
and visibly verified correlated events in VMUI. See the follow-up for that distinct
operation. Current code-review results and unmet requirements are tracked in
[requirements review](requirements-review.md).


## References

- [Docker journald metadata and tag options](https://docs.docker.com/engine/logging/drivers/journald/)
- [Compose merge and !override](https://docs.docker.com/reference/compose-file/merge/)
- [Nginx JSON escaping and conditional access logs](https://nginx.org/en/docs/http/ngx_http_log_module.html)
- [PostgreSQL 18 logging controls and disclosure caveats](https://www.postgresql.org/docs/18/runtime-config-logging.html)
