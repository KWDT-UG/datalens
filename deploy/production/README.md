# Candidate release deployment

This bundle runs a tagged GHCR backend/frontend pair with HTTPS and a TLS PostgreSQL 18 database. Copy this directory to the Ubuntu host; no application source checkout is needed. Run on a **new, empty deployment**. An existing database requires a separate ownership and credential transition.

## Requirements

- Ubuntu amd64, Docker Engine and Docker Compose v2, available ports 80/443 for production (or separate host ports for an isolated test), DNS pointing at the host, trusted HTTPS certificate and key.
- A PostgreSQL server certificate whose SAN includes `postgres`, signed by `POSTGRES_CA_PATH`. Keep its key readable by the PostgreSQL container UID (official image: 999) and mode 0600. Keep HTTPS key readable by frontend UID 65532. Protect both on the host.
- A successful tag workflow, digest references for both images, a tested digest for PostgreSQL 18, GHCR read access where packages are private, protected password files, an independent backup repository and an approved recovery procedure.
- A real Mailtrap sending token, verified sender/domain, and no sandbox delivery. Test actual inbox delivery before approval.

Copy `.env.example` to `.env`, fill every value, and set `.env` mode 0600. The files in `*_PATH` stay outside the bundle. `docker compose config` expands paths and settings: treat its output as sensitive. The application reads secret files. The database entrypoint reads its admin password file only when initializing an empty volume.

## First deployment

1. Check the release workflow and image digests, certificates, file permissions, and backup destination. From this directory run `python3 check.py`.
2. Start only PostgreSQL: `docker compose --env-file .env up -d postgres`. Wait for healthy status. This creates a new named volume. Never reuse an uninspected existing volume.
3. Prepare separate roles using `database/prepare-new-roles.sql` as described in `database/README.md`. Set role passwords through a protected channel and enable LOGIN. The SQL deliberately refuses a nonempty database.
4. Run migrations: `docker compose --env-file .env --profile migration run --rm migrate`. Then run `database/finalize-runtime-grants.sql` and `database/audit-runtime.sql` following the database README.
5. Start application services: `docker compose --env-file .env up -d backend frontend`. Check `docker compose --env-file .env ps` and visit `https://datalens.example.org/`. HTTP port 80 redirects to HTTPS. Validate login, API, email delivery and intended browsers.

Do not run `up` on all services before role preparation. The runtime backend is intentionally unable to migrate. For upgrades, classify migrations and take a verified backup before running the migration job, finalize grants again, then update the backend/frontend pair. Do not automatically reverse migrations or remove volumes. The Compose file is a deployment mechanism; production acceptance still requires the operational gates maintained in the repository’s `deploy/production/OPERATIONS.md`.

Only frontend ports are published. The database and backend are private Compose networks. Frontend replaces the release image's Nginx config with the TLS config in this bundle, and overwrites forwarded protocol headers at the ingress. This config must be tested with every candidate image. Keep the Compose file, TLS config, and digest references together as one reviewed release bundle.

For a second stack on the existing test VM, set a unique `COMPOSE_PROJECT_NAME`, `HTTP_BIND=127.0.0.1`, `HTTP_PORT=8082`, `HTTPS_PORT=8443`, and an HTTPS URL including `:8443`. Use a certificate whose SAN covers the VM address or chosen DNS name. The HTTP redirect still targets default port 443, so do not use the HTTP listener as the browser entrypoint for this alternate-port rehearsal.

## Structured logging

Use the images and configuration from the same release. New frontend configs require
`00-logging-metadata.conf`, baked into both frontend image targets; old frontend
images are incompatible with this bundle. Production services (including the
one-shot migration service) default to journald with stable `datalens-*` tags.
The existing infrastructure-managed logging override remains compatible and must
not be overwritten. Docker Compose 2.24.4+ is required for its `!override` tag.

`python3 check.py` now includes the discovered logging override and migration
profile and rejects mismatched drivers, tags or unsupported logging options.
For an explicit custom merge use `python3 check.py --override /absolute/override.yml`
(repeat in the same order as deployment). Use that same `-f` order for pull, run,
and up. Changing a logging driver requires container recreation; a restart alone
is insufficient. Do not run `down -v` or change database volumes.

See [the logging handover](../../docs/logging/handover.md) for field types,
sanitized samples, native-log privacy limitations, required Vector changes,
release compatibility, verification, deployment and rollback.
