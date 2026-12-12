# Vector logging adapter

This directory is separate from the infrastructure installer. The installer is
unchanged. The active override was applied to
`/srv/datalens-ops/secrets/vector-runtime.yaml` on `datalens-prod-test`.
No credential-bearing runtime configuration is stored in this repository.

The application emits a platform-independent JSON contract. This directory holds
the Vector adapter; its activation helper currently targets Ubuntu/systemd.
See [placement and portability](../../docs/logging/portability.md).

## Files

| File | Purpose |
| --- | --- |
| service-filter.vrl | Explicit application container identities and existing operations identities |
| structured-sanitize.vrl | Source reconstruction, schema/type validation, fixed messages, native classifications |
| normalized-routes.json | 432 exact Django route declarations, no request parameter values |
| export_routes.py | Regenerate declared routes inside a configured backend; no database reads |
| build_policy.py | Render message/error/route catalogues from the application contract |
| build_tests.py / policy-tests.json | Generate and run 39 Vector-native regression cases with synthetic canaries |
| apply_vector_policy.py | VM-side private-config update, protected backup, validation/tests, stable health and end-to-end probe, atomic rollback |
| ../../tests/deployment/test_vector_activation.py | Six isolated activation/rollback tests; no systemd or real secret access |

One-off VM rollout, seed and workflow helpers are archived under ignored
`notes/logging/test-stack-helpers`; they are not part of the supported deployment API.

## Policy behavior

Structured records must have schema_version=1, a known component/event pair and a
service matching their Docker source. Vector reconstructs the message from the
application's fixed catalogue. Arbitrary messages, bodies, credentials, cookies,
SQL, beneficiary identifiers, extra fields and stack data are discarded.

Only lowercase 32-hex request IDs, known methods, HTTP status integers, bounded
numeric timing, fixed environments/error classes, approved version formats and
exact route catalogue values survive. Nginx seconds become milliseconds; bounded
upstream retry strings remain strings. Native PostgreSQL SQLSTATE/severity and
Nginx severity can produce fixed classifications, never raw free text.
Operations success/failure/probe events remain supported. Service/level stay the
only stream-identity fields. The remap has drop_on_error and drop_on_abort enabled:
unexpected failures cannot pass unsanitized input directly to the sink.

This is downstream filtering before VictoriaLogs. It does **not** remove native
sensitive text already written to journald. See the native-output privacy review.

## Validation and application

From this repository:

```sh
python3 deploy/logging/build_policy.py
python3 deploy/logging/build_tests.py
python3 -m unittest discover -s tests/deployment -p test_vector_activation.py
```

`policy-tests.json` is a synthetic-only Vector test configuration. On the VM it
was validated with `vector validate --no-environment` and `vector test`; all 23
original cases passed, including tests against each private candidate before
activation. The expanded 39-case matrix now passes locally in Vector 0.63 and runs
in CI. See [current review results](../../docs/logging/requirements-review.md). Never print or copy that private candidate: it contains
the existing sink authorization header.

`apply_vector_policy.py` runs as root in the VM and reads this JSON input from
stdin: `filter` (service-filter.vrl text), `sanitizer` (rendered policy text), and
`tests` (the generated Vector test array). Only a result summary leaves the VM.
It preserves the source, checkpoints, sink, buffer and credential text verbatim,
saves a mode-0600 backup beside the active file, restarts Vector, waits for stable
process health and verifies a new synthetic marker through VictoriaLogs.
It holds an exclusive lock before reading configuration, creates unique files at
mode 0600, captures diagnostics and bounds each child command to 30 seconds.
On failure it restores atomically and checks rollback health separately.
The lock coordinates this helper only; do not run installer regeneration concurrently.

After changing application routes, run export_routes.py inside the configured
backend and replace normalized-routes.json, then rebuild/test/reapply the policy.
Unknown routes are omitted rather than forwarded as raw paths.

**Installer upgrades:** an installer phase that regenerates Vector configuration
can replace this manual policy. Reapply and verify this separate policy after
such regeneration. Do not modify the installer to silently embed this override.

## Existing test-stack Compose configuration

Base file now defaults to journald. The effective ordered files are:

1. `/home/ubuntu/datalens-candidate/production/docker-compose.yml`
2. `/srv/datalens-ops/config/app-logging.override.yml` (installer-managed, unchanged)
3. `/home/ubuntu/datalens-candidate/production/docker-compose.logging-test.override.json`

The third file selects the immutable local logging-test images and test metadata.
Use this exact merge order for current test-stack management. Omitting it selects
the older image references still recorded in the unchanged `.env`. Do not promote
these offline test overlays as published release images. Production rollout still
requires publication, target-stack verification and the source-privacy gate.

Rollback files live in the protected
`/srv/datalens-ops/secrets/logging-test-stack-before-update` directory. Restore the
matching old image/configuration set and recreate backend/frontend only; keep
PostgreSQL and its volume. The Vector result records protected backup paths for
collector rollback. Never restore databases or delete volumes for this change.

## Synthetic data

Namespace: `DL-LOG-20261211`. All members are explicitly Synthetic/Test and use
reserved example.test email addresses; phone fields are blank. No email is sent.
The base seed is idempotent and refuses collisions with unrelated records.
A dedicated synthetic administrator is created without changing existing users.
Its generated credential is root-only in
`/srv/datalens-ops/secrets/logging-troubleshooting-account.json` (mode 0600).
Do not place its password in chat, source, logs or shell arguments.

The API exercise's initial create phase adds one group and member; do not repeat
those POSTs blindly. Pass `create_records=false` on repeated exercises. Seed
repeats remain idempotent. Logout correctly expects HTTP 204.

See [the executed handover](../../docs/logging/structured-logging-followup.md)
for actual counts, request IDs, UI verification, evidence and remaining limits.


## Current VM alignment

The live test stack still uses earlier logging overlays and collector policy.
Read-only verification is recorded in [VM alignment](../../docs/logging/vm-alignment.md).
The source policy includes the later release-tag and typed-duration fixes; they
have not been applied to the active collector. Never interpret missing durations
as zero. Only numeric inputs are normalized; unavailable timing fields stay absent.
