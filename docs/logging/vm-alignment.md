# Test VM alignment, 2026-12-12

Read-only checks against `datalens-prod-test` confirm that the logging pipeline
works, but the running stack is **not yet the final reviewed implementation**.
No services, images, data, installer or collector configuration were changed.
Only an unauthenticated synthetic GET and scoped query for its request ID were used.

| Surface | Observed state | Alignment |
| --- | --- | --- |
| Running services | Backend and PostgreSQL healthy; frontend running | Matches operator's supplied process listing |
| Image IDs | Backend `3fe434b200e6…`, frontend `97339c577eba…`, PostgreSQL `a9d453fb2d50…` | Earlier logging overlays and existing hardened PostgreSQL 18.7 |
| Journald | Backend/frontend/postgres use journald with correct datalens service tags; effective migration service also configured | Matches intended routing; backend/DB ports unpublished |
| Nginx configuration | Installed config hash matches reviewed `deploy/production/nginx-https.conf`; `nginx -t` passed | Aligned |
| Backend source | Middleware, email, DRF handler, base settings and entrypoint match; logging, apps, auth, Gunicorn and urls differ; admin_auth.py absent | Latest formatter fallback, threshold and admin login fixes are not installed |
| Compose | Three-file effective merge valid; journald tags correct, application images match running containers | Installed base differs from reviewed production base; PostgreSQL logging flags absent |
| Vector | 0.63.0, active/running, fail-closed settings enabled, source filter matches | Earlier policy, missing expanded release-tag support and missing-duration fix |
| Installer | SHA256 `5b60b2579f005f0b5057ee5bd5e837d956fa855083fc933275889289423ff089` | Unchanged from original verification |

## Effective PostgreSQL settings

Read from `pg_settings`, not inferred from Compose or process health:

| Setting | Running VM | Reviewed production policy |
| --- | --- | --- |
| log_error_verbosity | default | terse |
| log_min_error_statement | error | panic |
| log_line_prefix | `%m [%p] ` | `%m [%p] %e ` |
| log_parameter_max_length | -1 | 0 |
| log_parameter_max_length_on_error | 0 | 0 |
| log_statement | none | none |
| logging_collector | off | off |
| log_timezone | UTC | UTC |
| log_min_duration_statement / log_min_duration_sample | -1 / -1 | -1 / -1 |
| log_duration / log_lock_waits / log_disconnections | off | off |
| ssl | on | on, preserving existing TLS/roles |

The current VM can log failing SQL and default error details. The reviewed
restrictions reduce this exposure, but primary native error messages can still
contain sensitive values even with those restrictions. The existing source-privacy
deployment gate therefore remains open. No fault SQL was run against live data.

## Fresh pipeline verification

A certificate-pinned GET to `/api/v1/communities/` without credentials returned
401. Ingress replaced the spoofed client request ID. VictoriaLogs returned exactly
one ingress completion, one Django completion and one authentication failure for
request ID `bd1beb02f0527a47627fc96c2548a142`. Both completions retained status,
route, timing, environment=test and version=logging-vm-check.

This proves current ingestion/query correlation, not a fresh rendered VMUI check.
The previous rendered UI inspection remains dated in the follow-up handover.

The auth event incorrectly had duration_ms=0.0 despite no duration in its source
record. Local Vector regression tests reproduce coercion of missing/null or invalid
values; the source policy now preserves duration only for numeric inputs. All 39 Vector-native regression cases and configuration validation passed after
the fix; focused independent review found no important issue. The VM policy was
not changed by this verification.

## Configuration and rollout implications

`docker compose ps` lists existing containers; it does not prove that a subsequent
plain `docker compose up` will select the same images. Rendering only the installed
base and `.env` selects older `v0.1.0-rc.2` application images, not the running
logging overlays. Preserve the explicit order documented in the
[adapter README](../../deploy/logging/README.md#existing-test-stack-compose-configuration):
base, installer-managed logging override, then logging-test image override.

Aligning the VM requires a separate test-stack rollout of the final backend image,
updated production bundle/PostgreSQL policy, and separately validated Vector policy.
The frontend configuration already matches. Recreate PostgreSQL only in a planned
window to apply its command changes; preserve its hardened image, roles, TLS and
volume. Backend/frontend recreation alone will not apply database settings.
The infrastructure installer must remain unchanged. Re-run actual settings,
request correlation and rendered UI checks after rollout.

Local-only public runtime summaries are archived in ignored
`notes/logging/vm-alignment-2026-12-12`. No credentials or private config were exported.
