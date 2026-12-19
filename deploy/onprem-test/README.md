# Local on-prem Ubuntu deployment test — current images

This bundle starts the existing frontend, Django backend and PostgreSQL images without a source checkout or build on Ubuntu. **It is an explicit HTTP test deployment, not production sign-off.** Email delivery is disabled. Secret files, least-privilege DB roles, non-root app images, HTTPS and other image changes remain hardening work.

## Automated clean-install check

The [Ubuntu deployment smoke workflow](../../.github/workflows/ubuntu-deployment-smoke.yml)
runs on pushes to `main`, nightly at 03:23 UTC, and on demand. It builds the
backend, port-80 frontend, and PostgreSQL images directly on a fresh runner,
then uses this bundle to test migrations, database access, frontend health, and
the proxied CSRF endpoint. It uses a disposable database and loopback-only
HTTP. The production HTTPS bundle and existing-data upgrades require a separate
rehearsal.

## Transfer the bundle without cloning the repository

On a development machine with the repository, package only this directory. The
archive contains scripts, Compose, Nginx configuration and a placeholder
`.env.example`. It excludes a configured `.env`, credentials, logs and database
data. Inspect the archive listing before copying it.

```bash
tar -C deploy/onprem-test -czf /tmp/datalens-onprem-test.tar.gz \
  .env.example .gitignore README.md docker-compose.yml nginx.conf \
  start.sh start.py validate.py probe.py
tar -tzf /tmp/datalens-onprem-test.tar.gz
scp /tmp/datalens-onprem-test.tar.gz ubuntu@SERVER:/home/ubuntu/
```

On Ubuntu, extract it into a dedicated deployment directory and continue with
the configuration steps below. A Git checkout is unnecessary on Ubuntu.

```bash
mkdir -p /home/ubuntu/datalens-onprem-test
tar -xzf /home/ubuntu/datalens-onprem-test.tar.gz \
  -C /home/ubuntu/datalens-onprem-test
cd /home/ubuntu/datalens-onprem-test
```

Keep a separately protected `.env` on Ubuntu for reruns. Before replacing an
existing bundle, preserve its configured `.env` and project name, and verify
that the extracted files belong to the intended release.

## Requirements

- An AMD64 Ubuntu host with Python 3, Docker Engine and Docker Compose v2+ supporting `up --wait` and `--pull never` (tested with Compose v5.5.1).
- Permission to use the Docker daemon. Run `sudo ./start.sh` if your account needs sudo; the script does not modify Docker permissions or group membership.
- The complete bundle in a dedicated writable deployment directory. Copy this directory only, not application source, `node_modules` or a developer `.env`.
- All three selected images already available locally. The script never builds, pulls, installs packages or rotates credentials.
- A frontend port reachable from your browser through the Ubuntu firewall/network.

Run the launcher on the Ubuntu host that runs the containers. Its socket checks use the local host, and the frontend hostname must resolve there to a local IPv4 address. Check reachability separately from the intended browser. Use a trusted deployment directory writable only by the operator, especially when running the bundle with `sudo`.

Before first use, confirm `docker info` reports a Linux x86-64 daemon and check the active Docker context. Compose must support `config --format json`, `up --wait --wait-timeout`, `up --pull never` and `run --pull never`. `./start.sh --check` validates the rendered configuration and cached image architecture. It checks the required Compose `up` and `run` flags before any service changes. The shell procedure below also needs `flock` and GNU `timeout` on the host.

Use a **new project name and free port** for the first run. Do not point this bundle at an existing database volume or reuse an older deployment's project name without a separate migration/recovery plan.

## Configure once, then start manually

From this directory on Ubuntu:

```bash
umask 077
test -e .env || cp .env.example .env
chmod 600 .env
nano .env
```

Set:

- `COMPOSE_PROJECT_NAME`: a stable, unique project name. Keep it unchanged on future runs so Compose reuses the same named database volume.
- `FRONTEND_PORT`: a free host port, such as 8090 on the rehearsal VM.
- `FRONTEND_URL`: the exact HTTP origin your browser will reach, for example `http://192.168.252.2:8090`. Do not use `0.0.0.0` as a browser hostname.
- `DJANGO_ALLOWED_HOSTS`: that hostname/IP plus `localhost,127.0.0.1`; no URL schemes or ports here.
- `DJANGO_CSRF_TRUSTED_ORIGINS`: the exact `FRONTEND_URL`, including the port.
- `POSTGRES_PASSWORD`: a unique random value of at least 16 characters.
- `DJANGO_SECRET_KEY`: a unique random value of at least 50 characters.

Keep the explicit HTTP cookie settings false and `DEPLOYMENT_MODE=http-test` for this bundle. Use single quotes in `.env` around custom values containing `$` or `#` so Compose treats them literally. Never `source .env` or run `docker compose config` without `--quiet` in logs: expanded configuration contains credentials.

The example pins the existing tested image digests. If missing from the host, explicitly import image archives with `docker load -i IMAGE.tar` or pull those exact configured references yourself before startup. Credentials and images are not provisioned by the startup script.

```bash
chmod +x start.sh
./start.sh --check  # read-only preflight; creates only a local lock file
./start.sh          # starts services and prints the URL only when ready
```

Both commands work when invoked by absolute path from another directory. Python, Compose and Docker errors return nonzero; Docker/application output is suppressed to avoid leaking credentials. Preflight rejects foreign project containers (including stopped ones), external/custom database volumes and any volumes without a matching ownership label (even if a matching old container remains). Keep the bundle in its original directory on reruns; moving an existing deployment requires a deliberate migration plan. The script checks protected `.env` permissions, Compose validity, image availability/architecture, host/origin/cookie settings and port conflicts. It ignores inherited application environment variables so the selected `.env` remains authoritative.

Startup waits for PostgreSQL, runs explicit migrations once, starts/waits for all three containers, reloads Nginx to refresh the backend address, runs an authenticated DB query, and probes both frontend HTML and proxied health JSON. Timed-out Docker/Compose client process groups are stopped without deleting daemon-owned containers or volumes. There is a per-step timeout (`STARTUP_TIMEOUT`, default 120 seconds), not one global deadline. The lock prevents simultaneous invocations in the same deployment folder. A stable migration-container name also prevents a retry from starting a second migration if the first Docker client timed out or was interrupted. An existing migration container blocks startup; inspect it before retrying. Never remove it while its migration is running. Failures do not delete containers or volumes, and the script never automatically rolls back migrations.

On success, output ends with:

```text
All services are ready; authenticated database access and frontend/API probes passed.
Frontend URL: http://YOUR-SERVER:YOUR-PORT/login
```

Probes check the local published endpoint with the configured Host header, reject redirects, verify the browser hostname resolves to a local address, and run in a subprocess with a wall-clock timeout. The health probes run on Ubuntu; browser reachability through a Mac/LAN firewall still needs to be checked from that browser.

## Create the first administrator

Startup does not create accounts or seed demo data. After startup, define the `dc` function from the manual procedure below and create an administrator interactively; the password prompt does not echo:

```bash
dc exec backend python manage.py bootstrap_system_admin FIRST_USERNAME --email FIRST_EMAIL
# For Django admin-site access instead, run: dc exec backend python manage.py createsuperuser
```

Do not place administrator passwords in command arguments, `.env.example`, tickets or logs. The rehearsal stack already has a disposable test account created during validation; do not reuse it for production.

## Manual startup

Run `./start.sh --check` and then `./start.sh` from this bundle. The launcher performs preflight, migrations and readiness checks before printing the browser URL. Use `docker compose --env-file .env -f docker-compose.yml ps` to inspect services after startup.

## Stop, restart and diagnose safely

```bash
dc ps
dc stop          # retains containers and the named database volume
./start.sh       # safe rerun; retains credentials and volume, reruns idempotent migrations
```

Do not use `down -v`, volume prune, a different project name, or a new DB password as a troubleshooting shortcut. Changing `.env` does not change an existing PostgreSQL role's password. This rehearsal overrides the cached backend command with an explicit exec; graceful stop was verified. The rebuilt production image still needs the prepared non-root/entrypoint recipe and runtime validation.

If preflight fails, correct the named files/settings or image availability. If startup fails, inspect `dc ps` first, then restricted service logs locally; logs can contain sensitive application details, so do not paste them wholesale. Never use expanded Compose config or a full `docker inspect` in shared reports. If the database remains running after a failure, its volume is intentionally preserved.

The bundled Nginx template resolves Docker DNS dynamically (5-second validity) and recovers after backend IP replacement without a reload. `dc exec -T frontend nginx -s reload` remains useful after editing Nginx configuration. This does not retrofit older operator deployments that still use a static upstream config.

## Deferred production hardening

- Deploy/test prepared secret-file readers with final mounts and managed rotation; `.env` values are still exposed to Docker administrators/container inspection.
- Separate DB administrator, migration and runtime roles; SCRAM/TLS policy; encrypted independent backups and tested restores/PITR.
- Build and validate the prepared non-root backend and opt-in hardened frontend images, signal handling and native template behavior; no fresh images have been built in this work.
- Validate the prepared asset/DNS/logging fixes in final images, plus static/media requirements and the new DB-aware application readiness endpoint.
- Deploy/test the prepared strict production settings with HTTPS/certificates, secure cookies/CSRF and real email; complete image scans, release/rollback automation, monitoring and actual-host go-live checks.

Compose-level health checks, startup DB readiness, bounded log rotation and a controlled Nginx reload are included without rebuilding images. These do not resolve all the items above. See `deploy/production/OPERATIONS.md` for production acceptance gates.
