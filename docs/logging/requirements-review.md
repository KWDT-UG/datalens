# Logging requirements and adversarial review

Review date: 2026-12-12. Source: the supplied production-ready application logging
guide (local copy: `notes/benedict-bot/production-ready-application-logging.md`).
This document separates commit review from production acceptance. No production
deployment, installer edit or source-privacy exception is authorized by this review.

## Guide traceability

| Requirement | Implementation / evidence | Status |
| --- | --- | --- |
| 3.1 JSON schema, types, UTC, optional fields, stable events | `handover.md` contract/events; Django formatter, Nginx access format; native exceptions documented | Implemented for supported streams |
| 3.2 Django/DRF request, errors, auth, database and email events; no duplicates | Middleware, fixed-message formatter, auth signal/exception handling, readiness/email events; backend logging and runtime tests | Implemented |
| 3.3 Gunicorn lifecycle, worker errors and access ownership | Custom logger, no Gunicorn access log; real server fixtures; native pre-logger output exception | Implemented with source-privacy gap below |
| 3.4 Nginx JSON access, safe routes, upstream timing, noise and redirects | Four maintained configurations and real Nginx integration tests; native stderr available | Implemented with source-privacy gap below |
| 3.5 Trusted ingress IDs, propagation, headers and spoof rejection | Ingress overwrites IDs; middleware validates explicit trust; concurrency/error/spoof tests | Implemented; backend network isolation required |
| 3.6 PostgreSQL 18 operational policy without unrestricted SQL | Restrictive production GUCs; prior disposable PostgreSQL 18.7 TLS/roles/CRUD/deadlock/failure rehearsal | Implemented; slow SQL diagnostics intentionally deferred |
| 3.7 Source exclusion of sensitive information | Structured events use allowlists; native stderr can leak into journald | **Failed for native output; deployment blocked** |
| 3.8 Durable journald, local behavior, installer merge and release compatibility | Production Compose/preflight and effective-merge test; local Compose unchanged; installer unchanged | Implemented; local image builds verified, publication/hosted CI pending |
| 3.9 Variables, release version and documentation | Env examples, image build args, handover; release-version collector matrix | Implemented |
| 4 Automated contract/privacy/error/production/runtime checks | Backend suite, real Gunicorn/Nginx, metadata/Compose and activation checks; generated Vector-native cases in CI | See executed results below |
| 5 Scope exclusions | No new logging service, retention, alert delivery, orchestration or business audit replacement; Vector policy separately authorized later | Preserved |
| 6 Handover items 1–15 | `handover.md`, `native-output-review.md`, adapter README and dated follow-up | Documented; captures kept synthetic and bounded |
| 7 Overall production acceptance | Functional criteria covered, source privacy not satisfied; release images/hosted CI not verified here | **Not accepted for production** |

Source privacy cannot be repaired by expanding Vector's downstream filtering.
A source-side adapter needs separate design and container acceptance for signals,
PID/exit handling, initialization, bounded output and hardened PostgreSQL/Nginx
entrypoints; silently adding a partial filter or suppressing all errors would
violate other guide requirements. The gap remains explicit, with no accepted
exception. See [native-output review](native-output-review.md) and
[ADR 0001](../architecture/0001-operational-logging-boundaries.md).

## Adversarial findings and fixes

- Malformed Python records and failed output streams could trigger stdlib's raw
  message/argument stderr dump. Safe formatter and handler fallbacks now emit only
  fixed JSON; injected malformed timestamp/severity/exception and stream failures
  reproduce the prior disclosure and test the fix for Django and Gunicorn.
  Gunicorn fallbacks use `server.error` so the collector retains their structured
  component/severity metadata instead of treating them as generic process output.
- Explicit library DEBUG levels could bypass the root INFO threshold. Handler
  thresholds now enforce INFO or higher, including Gunicorn.
- Admin credential failures were absent from login-specific instrumentation.
  Django's failure signal now covers admin and API authentication without duplicate
  API events or inspecting credential/request arguments. A minimal admin form
  wrapper classifies account-policy authorization denials and re-raises Django
  validation unchanged. Malformed request-log statuses are safely dropped.
- Concurrent collector activations shared candidate/backup paths. Activation now
  locks before reading configuration and uses unique private files from creation.
- Child commands could hang after a swap and bypass rollback indefinitely. Commands
  now capture diagnostics and have bounded timeouts; tests cover validation,
  activation/probe, restoration and unsuccessful rollback recovery.
- Collector version validation rejected valid published prerelease tags. The
  collector now accepts the Docker-safe `v*` release contract and SHA versions;
  boundary and invalid-input cases protect field safety.
- Snapshot links and historical no-collector-change statements had become stale.
  Durable docs now describe the authorized follow-up and do not depend on local
  run JSON to perform supported operations.

## Commit scope and repeatable lessons

One-off VM run JSON, journal snapshots, progress reports, hardcoded test-stack
rollout/seed scripts and the disposable VM rehearsal harness were moved to ignored
`notes/logging`. Reusable application/collector code, regression tests, sanitized
samples, current contract, operational procedures and review summaries remain.
Credentials remain in protected VM secret storage; ignoring a path does not make
it suitable for credentials. No data was deleted or reseeded in this review.

The four requested project skills now explicitly cover failure-path privacy and
activation, evidence at each pipeline boundary, rendered operator UI evidence,
and platform/regeneration boundaries. Scenario review checked command exceptions,
concurrent writers, malformed formatter fallback, failed-query oracles, empty UI
filters and time windows, and overwritten collector overrides. Clarification kept
credential storage separate from ignored operational notes.

## Verification

Final executed results after review fixes:

| Check | Result |
| --- | --- |
| Full backend suite, local Python 3.11 | 204 passed; Django checks clean; no migration drift |
| Full backend suite, fresh production Dockerfile build / Python 3.12 | 204 passed with network disabled |
| Deployment suite, real local Gunicorn/Nginx enabled | 43 run: 38 passed, five opt-in VM-only rehearsals skipped |
| Generated Vector 0.63 policy | Validation passed; 39 native tests passed, including release version boundaries and missing/null/type-safe durations |
| Frontend Node 20 build image | Typecheck, 70 tests, build and PWA artifact checks passed |
| Dockerfile packaging | Backend production, frontend onprem release and frontend production/staging targets built locally; no images published |
| Route catalogue | Export matches the 432 declared-route snapshot; CI now checks drift |
| Python lint, whitespace and documentation links | Passed |
| Limited credential-pattern scan | No matches in 63 changed/new text files; not a guarantee against every secret form |
| Independent review and cross-review | Concrete commit blockers fixed; source-native privacy remains a deployment blocker |

Commands: backend `python manage.py test --settings=config.settings.test --noinput`,
`check` and `makemigrations --check --dry-run`; deployment
`DATALENS_LOCAL_GUNICORN_TEST=1 DATALENS_LOCAL_NGINX_TEST=1 python -m unittest discover -s tests/deployment -v`;
policy builders followed by Vector `validate --no-environment` and `test`; frontend
`npm run lint`, `npm run test:run`, `npm run build` and `npm run pwa:verify` in its
Node 20 build stage. CI also runs the Vector-native and activation tests. The
Vector test image/tag follows the [official installation documentation](https://vector.dev/docs/setup/installation/platforms/docker/).

The host Node 16 test process reported 70 passes then crashed during shutdown;
that command is not counted as passing. Re-running under the project's Node 20
container completed successfully. The dedicated Multipass VM remained in Starting
with no address, so fresh VM execution was unavailable; no active collector or
application stack was changed by this review. The changed activation helper has
isolated tests, and has not been reapplied to the live VM. Hosted CI, registry
publication/scans and fresh target-stack verification remain unexecuted. Local
Dockerfile build verification closes the earlier offline-overlay-only build gap,
but does not establish production deployment acceptance.

Prior VM evidence is
summarized in [the dated follow-up](structured-logging-followup.md) and
[native-output review](native-output-review.md). Local-only raw results are archived
under ignored `notes/logging`; they are not prerequisites for using this checkout.

Final disposition: adversarial review, fixes and independent cross-review are
complete; no remaining commit blocker was found. The final Gunicorn fallback
classification change passed its malformed-record regression, both real Gunicorn
checks, focused re-review and the full 204-test backend container suite.
Changes passed review; no commit was made by this review. The infrastructure installer
is unchanged. Native source privacy continues to block production acceptance.


## Live VM alignment follow-up, 2026-12-12

The VM became reachable after the earlier unavailable attempt. Read-only checks
confirm journald and fresh request correlation, but its backend, PostgreSQL policy
and Vector policy are behind the final reviewed source. See [VM alignment](vm-alignment.md).
No rollout was performed. This check also found coercion of unavailable auth-event
durations to zero; a numeric type guard now omits missing/null/string/bool values.
Eight new Vector cases failed before the fix; the expanded 39-case suite is the
current verification matrix. The typed-duration fix has independent focused review.
