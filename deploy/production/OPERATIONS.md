# Production operations handover

This document distinguishes prepared source and disposable tests from the work required before go-live. The HTTP rehearsal bundle is retained under `deploy/onprem-test/`. A candidate production Compose bundle is now under `deploy/production/`. It is for a new empty deployment and still needs a live TLS, migration and restore rehearsal before go-live. These notes do not authorize changing an existing database or service.

Configuration contracts: [backend production settings](../../backend/PRODUCTION_SETTINGS.md), [database policy tools](database/README.md), and [current-image startup procedure](../../deploy/onprem-test/README.md). Current release acceptance gates are documented below. Local synthetic test artifacts under ignored `notes/deploy/testing-notes/` are supporting evidence, not a production audit record.

## Prepared and tested, with limits

| Area | Prepared source / demonstrated mechanics | Still required |
| --- | --- | --- |
| Application | Strict production settings, secret-file readers, certificate-verifying DB options, generic DB readiness, sanitized email failures and executable Gunicorn startup; source tests cover their behavior. | Fresh image builds/scans and real non-root, mounted-file, TLS, static/media and shutdown validation. Existing images do not acquire source changes. |
| Frontend | Missing-asset 404s, Docker DNS recovery, Host preservation, query-safe access logs and security headers exercised with cached Nginx runtimes. Opt-in `onprem` image target prepared on port 8080. | Build the actual candidate image and test final topology. Existing frontend CI still selects the separate `production` target; do not assume it builds the candidate. |
| Database | Reviewable new-empty-database role/grant/audit SQL. Disposable PostgreSQL 18 tests exercised migration/runtime separation, Django migrations and CRUD, denied DDL/escalation and wrong-password rejection. | Existing-database transition, real identities/rotation, SCRAM/HBA audit, certificate verification and final credential separation. Role tests are not TLS evidence. |
| Recovery | Disposable PostgreSQL 18 base backup plus archived-WAL recovery to a restore point kept marker A, excluded later marker B and left source unchanged. | Independent encrypted repository, key escrow, selected/supported backup tooling, approved RPO/RTO and full restore drill. The small fixture's seconds-long recovery is not a capacity or production RTO measurement. |
| Deployment | Current startup bundle supplies locks, deadlines, protected env handling, collision checks, explicit migrations, authenticated DB query and bounded logs. | Coordinated immutable release manifest, live candidate Compose/HTTPS/secret-mount testing, health-gated updates and schema-aware rollback rehearsal. |

These results do not establish production readiness. Preserve the existing stack, credentials and data until a deliberate transition is reviewed. Do not prune volumes or treat an unlabelled existing volume as an empty deployment.

The current-image bundle uses the frontend image's native entrypoint: Compose mounts `nginx.conf` as `/etc/nginx/templates/default.conf.template` and supplies `BACKEND_UPSTREAM=http://backend:8000`; envsubst renders the writable runtime configuration. Cached-image checks and the isolated rehearsal exercised this path. Do not mount this template as a literal `default.conf` or bypass its rendering entrypoint. The separate `onprem` candidate instead copies the static `frontend/nginx/onprem.conf` listening on 8080; its final application image is still unbuilt.

## Database identity and transport gates

Use separate operations/admin, migration and runtime identities. Keep admin credentials outside application containers; expose migration credentials only to the explicit migration job. Runtime must have no object ownership, schema CREATE, role/database administration, migration-history writes, privileged predefined role or SET ROLE path to higher privileges.

The [SQL README](database/README.md) describes the prepared tools: they create password-free NOLOGIN roles only for a confirmed new empty database, then require protected password provisioning and deliberate LOGIN enablement. Migrate as the migration identity, finalize grants, and audit as runtime. Repeat grant finalization after migrations. Existing deployments need their own ownership/grant inventory and reviewed transition: changing `POSTGRES_USER` on an existing volume does not migrate database users or objects.

Before accepting DB policy:

1. Prove migrations and post-migration hooks work as migrator, application CRUD/sequence allocation works as runtime, and a newly migrated table receives the intended default grants.
2. Prove runtime cannot CREATE/ALTER/DROP app objects, TRUNCATE, write `django_migrations`, create roles/databases or SET ROLE to migrator/admin. Review inherited privileges and actual ownership, not just role flags.
3. Audit HBA first-match behavior and parse errors; eliminate unintended trust/plaintext matches for application traffic. Set SCRAM password encryption and rotate existing passwords through a protected channel; changing the encryption setting alone does not convert existing verifiers.
4. Require server TLS and client `sslmode=verify-full` with a trusted CA. The certificate must cover the actual connection hostname. Prove correct CA/name/password succeeds, wrong CA/name/password and plaintext fail, and the actual runtime session reports TLS. Keep a tested administrative recovery path.

CA issuance, certificate/key ownership and renewal, actual HBA/network ranges, protected credential delivery and final mounts are external deployment decisions. Do not put passwords, hashes, full connection strings, expanded Compose config or secret-containing inspection output in evidence.

Reference: PostgreSQL [HBA policy](https://www.postgresql.org/docs/18/auth-pg-hba-conf.html), [TLS verification](https://www.postgresql.org/docs/18/libpq-ssl.html), and [default privileges](https://www.postgresql.org/docs/18/sql-alterdefaultprivileges.html). Default grants apply to the actual object-creating role; membership alone does not make every creator inherit another role's defaults.

## Backups and recovery acceptance

A retained named volume is not a backup. A dump alone does not provide PITR; recovery requires a valid base backup plus its continuous WAL chain. Never rely on copying live PGDATA. Configuration, HBA, certificates/keys and any required media need separate recovery arrangements. See [PostgreSQL continuous archiving](https://www.postgresql.org/docs/18/continuous-archiving.html).

Choose and provision an independent encrypted repository, recovery key escrow, retention/deletion protection, scheduling and an operator. pgBackRest is a candidate, not a selected or installed production solution; confirm PostgreSQL 18/image compatibility before integration. Its [official guide](https://pgbackrest.org/user-guide.html) covers encryption, retention and targeted restore. The handoff's proposed RPO ≤15 minutes and RTO ≤4 hours require approval and measurement. WAL archival timing must meet the selected RPO even during low-write periods.

Production acceptance requires a recorded drill:

- Restore to a separate empty target using repository access and keys that remain available without the original host. Disable restored-environment email and other external side effects.
- Restore to a selected point between committed synthetic markers A and B. Verify A exists and B does not, then check sequences/constraints, migration state, runtime credentials, authenticated API CRUD and required config/media recovery.
- Record backup ID/version/time, target point/timeline, archive continuity, recovery elapsed time and measured data loss against approved targets. Do not extrapolate from the small local fixture.
- Simulate archive failure/missing WAL, failed backup and unavailable repository. Verify alerts reach a named owner. Have a second operator follow the runbook and schedule repeat drills.

No production restore may overwrite current writes by default. Use explicit maintenance/reconciliation decisions for recovery involving accepted-data loss. Keep source data and production volumes intact during drills.

## Release and rollback gates

The [tagged GHCR workflow](RELEASE_IMAGES.md) prepares backend/frontend versioned images from pushed Git tags. Require both publishing jobs to succeed and record their digest-pinned references; it does not deploy or replace staging CI. Image scanning and final runtime acceptance remain separate gates.

Bind frontend/backend digests, source revision, deployment configuration identity and migration expectations in an approved release manifest. Keep the database image/version outside automatic application updates. Existing staging CI publishes Docker Hub images and triggers Railway; it is not an approved on-prem production release channel.

Reuse startup locks, ownership checks and bounded probes. Before changing services, confirm image availability/access, backup recovery evidence, migration classification, maintenance window and previous known-good release. Credentials and resolved configuration must stay out of release logs.

Classify schema changes before every rollout:

- For backward-compatible migrations, prove the previous app still works against the resulting schema before permitting app-only rollback. On readiness failure, restore the known image pair only under that proven compatibility rule.
- For incompatible/destructive changes, plan maintenance or expand/contract migrations. Current startup can run migrations while an old app still serves; this is unsuitable for an unreviewed breaking migration.
- Never automatically unapply migrations. `communities/0002_remove_community_code.py` removes data; `groups/0004_activity_parties.py` can raise `IrreversibleError` once group-less activities exist; other data migrations use noop reversals. A syntactically reversible migration is not proof of data restoration.

Rehearse unavailable-image failure before mutation, migration failure preserving the prior app, concurrent-run rejection, successful coordinated updates, failed readiness, permitted rollback and refusal of unsafe rollback. Check retained records and browser authentication throughout. Measure downtime under representative load; single-instance Compose does not establish zero downtime, and the proposed <60-second interruption is not yet approved or demonstrated.

## HTTPS, browsers, secrets and email

Select DNS, ingress, public/private CA and certificate renewal owner before final configuration. Trust forwarded protocol only when the controlled ingress overwrites untrusted headers and direct backend access is restricted. Current proxy `$scheme` represents its own hop; an upstream TLS terminator requires an intentional forwarding design. Otherwise HTTPS redirects can loop. Follow the [Django proxy trust contract](https://docs.djangoproject.com/en/5.2/ref/settings/#secure-proxy-ssl-header).

Final acceptance must demonstrate:

- Intended Chrome, Safari and Edge profiles reach the actual host and trust the certificate chain/name; local-network permission issues are checked separately from allowed hosts and authentication. Prior one-browser/localhost tests do not replace this.
- HTTP redirects safely; secure auth/session/CSRF cookies, exact HTTPS CSRF origin and final HTTPS email links work; spoofed forwarded headers cannot bypass policy. Select HSTS deliberately after HTTPS is stable.
- PWA secure-context operation, refresh/offline behavior and API requests stay on the intended origin. Only intended ingress ports are published; DB/backend stay private.
- Certificate renewal/reload and expiry alerts work. Secret files have correct permissions for the built non-root runtime and never appear in logs/inspection reports. Rotation requires protected DB/provider changes plus an application restart; file readers alone do not rotate credentials.
- Real Mailtrap delivery token with sandbox false and verified sender/domain, or explicitly chosen working SMTP, delivers invitations and reset messages to an authorized inbox. Test link expiry/single-use and generic provider failure responses. Provider API acceptance alone is not inbox-delivery proof.

The production settings contract rejects test mail backends, but it cannot prove actual delivery. The HTTP rehearsal intentionally disables email and must remain distinct.

## Observability, host capacity and ownership

Keep `/health/` as liveness; use `/ready/` for DB-aware readiness. Readiness does not validate schema currency, email, static/media or complete workflow health. The connection timeout is not a query deadline: verify bounded probe behavior in the final topology. Docker health status alone does not notify an operator or establish automatic recovery.

Retain bounded container logs and use controlled event fields. Application email failures are sanitized; frontend access logs exclude query strings/referers because reset/invitation tokens appear in URLs. Check the final external ingress and error logs too, and never enable body/cookie/token capture. Agree access, retention and off-host collection for logs containing personal data.

Provision monitoring independent of the application host. Cover external HTTPS/readiness, error rate/latency, restarts/OOM, DB connections/locks, disk bytes/inodes including WAL/spool, archive lag/failure, backup/drill age, certificate expiry and mail failures. Set approved thresholds and test alert plus recovery delivery to primary and backup owners. Rotation limits disk use; it does not supply monitoring.

Inventory the actual KWDT host: architecture/CPU/RAM, Docker/Compose packaging and versions, free disk/inodes/IO throughput, DB/WAL growth, backup/log/image storage, network/firewall/DNS/time, outbound provider access, UPS and recovery access. Measure representative load and backup/restore throughput there. VM test capacity is not evidence of physical-server capacity. Do not replace Docker packaging or reboot the host as an unapproved diagnostic shortcut.

Assign named primary/backup owners for releases, database/admin credential escrow, backup restores, DNS/certificates/email, host patching/capacity and incident response. Agree maintenance windows, RPO/RTO, availability/downtime, retention and escalation. Review the documented MVP Django-staff capability bypass with the product owner and inventory staff accounts; changing that behavior is a product-security decision, not an incidental deployment fix.

## Final decision boundary

Prepared source can be reviewed now. Production acceptance remains blocked on the coordinated fresh-image build and scanning decision, live verification of the candidate production Compose and secret/CA mounts, registry and credential provisioning, real TLS/certificate lifecycle, independent encrypted backup storage and restore evidence, actual mail delivery, host/browser tests and operational ownership. Record each gate's owner and evidence before go-live; no current test result substitutes for these gates.
