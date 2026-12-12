# Structured logging and synthetic-data follow-up

Date: 2026-12-11. Target: existing **test VM** `datalens-prod-test`.
Completed: active Vector policy update, logging-build backend/frontend recreation,
namespaced data seeding, HTTPS workflow checks and **rendered VMUI verification**.
The infrastructure installer and its managed logging override are unchanged.

## What changed

The base Compose file still declared json-file, but running containers already
used journald through the installer override. Routing was working. The missing
pieces were the running release's lack of structured request logs and Vector's
intentional removal of most application fields.

The installed base file now defaults to journald without json-file rotation
options. Backend/frontend now run the immutable logging-enabled test images
already verified in the earlier VM checks. Their configured environment is test.
The PostgreSQL container ID, mounts/data volume and environment file did not change;
no schema migrations were applied. Backend migration-state and frontend Nginx
preflight checks passed before recreation. Existing source/secret mounts and TLS
configuration were preserved.

Vector now retains validated event, component, environment, version, request ID,
method, normalized route, status, timings and safe error classifications. It
reconstructs human-readable messages from a fixed catalogue rather than forwarding
arbitrary strings. Native text and unknown fields are withheld. Source, checkpoint,
sink, buffer and credentials remain unchanged. Remap errors/aborts fail closed.

The active private configuration is `/srv/datalens-ops/secrets/vector-runtime.yaml`. Its current protected rollback
copy is `/srv/datalens-ops/secrets/vector-runtime.before-structured-1797022455.yaml`. The original pre-structured backup is also retained in
the local-only `notes/logging/vector-update-initial-result.json`. Credentials and private configurations were
not exported into this repository.

## Validation and privacy

- Vector 0.63.0 validation and all **23 Vector-native tests passed**.
- Three isolated activation readiness/probe tests passed.
- Independent read-only policy review found no concrete raw-text escape path;
  its startup/rollback findings were corrected before activation.
- Vector's new process remained stably healthy and a fresh probe reached the sink.
- The source and sink sections were preserved byte-for-byte, including credentials.
- The seed was tested in a disposable, network-isolated database: repeated runs
  returned the same records, preserved an existing account and refused a collision.
- The live seed also verified existing user password hashes were unchanged.
- The final **14 HTTP checks passed**, including 200 reads/updates, 400 validation
  and bad login, 401 unauthenticated access, 404 missing record and 204 logout.
  The earlier create phase successfully returned 201 for a new group and member.
- A synthetic sensitive value in a failed-login body, invalid-member body and
  private query string was absent from VictoriaLogs.
- One completed request produced exactly one Django completion and one Nginx
  ingress record with the same ID and useful fixed messages.
- The generated test-account password stayed on the VM in a mode-0600 file.

The first workflow expectation incorrectly assumed logout would return 200.
The API returns 204 by contract. That initial result is retained; a fresh repeat
used the correct expectation and passed without repeating creation POSTs.

## Seeded dataset

Namespace: `DL-LOG-20261211`. Records are explicitly synthetic and independent of
existing business records. Personal-looking test emails use example.test; phone
fields are blank. No mail was sent. The seed is transactional and idempotent,
refuses namespace collisions, and does not reset existing users or modify their
roles. A dedicated synthetic administrator supports these test requests.

| Entity | Current synthetic count |
| --- | ---: |
| Community | 2 |
| Group | 7 |
| Member | 31 |
| Institution | 2 |
| Committee | 2 |
| Cooperative | 2 |
| CommitteeMembership | 6 |
| CooperativeMembership | 6 |
| Resource | 4 |
| ResourceBeneficiary | 4 |
| ResourceStatusEvent | 4 |
| ImpactRecord | 4 |

Counts include the API-created group/member, so totals are **2 communities,
7 groups and 31 members**. The 4 resources have status history, beneficiaries and
impact records. Six committee memberships and six cooperative memberships provide
relationship cases. Existing database records were not replaced or deleted.

## Actual UI verification

In the existing authenticated [VMUI view](http://127.0.0.1:19428/select/vmui/#/?g0.end_input=2026-12-11T21%3A02%3A11.166Z&g0.range_input=24h&g0.relative_time=last_24_hours&step=1h&query=request_id%3A%3D%2243a60b1ce662b11d8914927af44fc7fd%22), with Last 24 hours selected,
this exact query visibly rendered two records:

```text
request_id:="43a60b1ce662b11d8914927af44fc7fd"
```

- `HTTP request completed.` — backend/django, status 200, normalized route
  `api/v1/communities/(?P<pk>[^/.]+)/$`, duration 103.423 ms.
- `Ingress request completed.` — frontend/nginx, route category api, status 200,
  duration 109.0 ms.

The backend row was expanded in the browser. Its request_id, event, component,
environment=test, route, status_code, duration_ms and version were visibly present.
The verified tab was left open at that time. This was rendered UI inspection, not just API or
HTML reachability. No arbitrary log content was substituted into message text.

Useful queries (use a time window containing the target events and Execute;
for the historical request below use 2026-12-11 20:00–22:00 UTC):

```text
environment:="test"
event:="http.request.completed"
level:="ERROR"
event:="auth.authentication.failed"
request_id:="43a60b1ce662b11d8914927af44fc7fd"
```

Old generic records remain as historical data. Only new records use the new
policy; legacy/native records still use safe classifications rather than raw text.
Request IDs remain searchable fields, not high-cardinality stream identity keys.

## Evidence and maintenance

Run-specific JSON snapshots and VM journal evidence are archived under ignored
`notes/logging/`; they are not reusable fixtures or part of the deployment bundle.
The durable results, limitations and merge order are described here and in the
[policy maintenance guidance](../../deploy/logging/README.md).

Use the ordered Compose files in [the adapter maintenance guide](../../deploy/logging/README.md#existing-test-stack-compose-configuration).
The third selects current local test images; omitting it reselects older image
references from the unchanged .env. Protected rollout backups are at
`/srv/datalens-ops/secrets/logging-test-stack-before-update`. Keep PostgreSQL/data intact during application rollback.

A future installer regeneration may overwrite the manually managed Vector policy.
Reapply/test this separate override after such regeneration; the installer was
intentionally not edited. Route changes require regenerating the exact route
catalogue and testing the policy. Published release image builds/scans still belong
to the existing release workflow; these locally cached overlays are test artifacts.

## Remaining production limitation

Downstream filtering does not erase sensitive native Nginx/PostgreSQL/Gunicorn text
already written to journald. The [native-output review](native-output-review.md)
remains applicable. This test update does not close the strict source-privacy gate
or constitute a production rollout. No raw beneficiary data, request/response
bodies, credentials, SQL or arbitrary exception messages are forwarded by this
Vector policy to VictoriaLogs.

## Pre-commit preparation, 2026-12-12

Vector adapter sources remain in `deploy/logging`; VM-only rollout, seed and
exercise helpers are archived in ignored `notes/logging/test-stack-helpers`. Activation tests live
in `tests/deployment` and run in CI. Generated policy/test output is ignored.
The activation helper now rolls back even when restart or probe commands/parsing
raise exceptions; four isolated tests cover health, delivery and rollback.
This source update was not reapplied to the already healthy VM collector.
See [placement and portability](portability.md) and the
[requirements and review handoff](requirements-review.md) for current verification and gates.
