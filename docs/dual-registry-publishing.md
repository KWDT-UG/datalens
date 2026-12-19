# Dual-registry publishing

## Registry ownership

| Environment | Trigger | Location |
| --- | --- | --- |
| Railway staging | Push to `main` or dispatch on `main` | Public Docker Hub `dmjx/datalens`, with `backend-staging`, `frontend-staging`, and matching `<component>-sha-<full-commit>` tags |
| On-premises production | Creation of a Docker-compatible Git tag matching `v*` | Private `ghcr.io/kwdt-ug/datalens-backend`, `datalens-frontend` and `datalens-postgres`, tagged with the exact Git version |

The candidate jobs build independently after the source, Django, frontend and PWA checks pass. Each image is built once with SBOM and build provenance, then uploaded under `candidate-<component>-<run>-<attempt>`. Staging candidate tags are public because they live in the existing public repository. Railway tracks only the staging tags. The candidate jobs verify the index and its attached evidence, pull the only runnable platform by digest, check the revision label, run the unchanged non-root native privacy probe, scan for fixable HIGH/CRITICAL findings, and run the applicable image smoke checks.

Promotion starts when all candidates pass. It copies each verified OCI index in the same repository and reads back the resulting tag digest. Staging records both commit tags before updating either deployment tag. A failed update attempts to restore both previous moving tags, including a write that may have succeeded server-side before the client timed out. Registry tag updates are separate operations. An interrupted job, registry outage, or missing previous tag may require repair. Railway deploys only after both moving tags resolve to the verified indexes. The staging promotion and deployment job uses a shared lock and checks the current `main` head immediately before promotion.

GHCR promotion preflights all three version tags, refuses conflicting existing versions and records the verified digests. On-premises operators use references such as `ghcr.io/kwdt-ug/datalens-backend:v0.1.0-rc.4@sha256:<digest>`. Production rollout is manual. Confirm package visibility and repository Actions access in GitHub package settings. The release jobs use the repository `GITHUB_TOKEN` with `packages: write` and `contents: read`.

## GitHub and Railway setup

In GitHub repository **Settings → Secrets and variables → Actions**, configure these values.

| Setting | Type | Value or scope |
| --- | --- | --- |
| `DOCKER_IMAGE_REPOSITORY` | Variable | Optional, defaults to `dmjx/datalens` |
| `DOCKERHUB_USERNAME` | Variable or existing secret | Docker Hub account allowed to push the repository |
| `DOCKERHUB_TOKEN` | Secret | Docker Hub token with Read and Write access |
| `RAILWAY_TOKEN` | Secret | Railway project token for the `dev` environment |
| `RAILWAY_PROJECT_ID` | Variable | `0129a638-27cb-4b19-8716-65972f8bbe8a` |
| `RAILWAY_ENVIRONMENT_ID` | Variable | `18e69074-f8f5-47d0-bba8-e11373813a1a` |
| `RAILWAY_BACKEND_SERVICE_ID` | Variable | `622907d5-c394-49d8-a079-5af91d46d640` |
| `RAILWAY_FRONTEND_SERVICE_ID` | Variable | `9c3f8317-fce2-48b1-bd7a-e83c6cbd3cc9` |
| `RAILWAY_FRONTEND_URL` | Variable | `https://agile-bravery-production-ea09.up.railway.app` |

1. In Railway, open `skillful-surprise`, then **Project Settings → Tokens**. Create a project token scoped to **dev** and replace the GitHub Actions `RAILWAY_TOKEN` secret. The preflight checks the token’s project and environment via the Railway public API before promotion. It uses the `Project-Access-Token` header. The workflow uses the API directly, so npm and Railway CLI versions are outside the deployment path. [Railway API authentication](https://docs.railway.com/integrations/api)
2. Keep `datalens` and `agile-bravery` on their Docker Hub staging sources with Railway image auto-updates disabled. GitHub Actions controls when both services deploy. The Railway frontend image uses the unprivileged Nginx runtime on port `8080`. Change the existing frontend public domain target port from `80` to `8080` as part of the first deployment. Keep `BACKEND_UPSTREAM` pointed at the backend’s private hostname and port. [Railway image auto-updates](https://docs.railway.com/deployments/image-auto-updates)
3. In the backend service, correct `DJANGO_ALLOWED_HOSTS` to a comma-separated list of explicit permitted hostnames, including the backend private hostname and any host required by the Railway health check. Verify the exact hostname in **Networking** and use bare hostnames without wildcards, schemes or port numbers. Railway’s health-check Host is `healthcheck.railway.app`. Keep the existing `python manage.py migrate` pre-deploy command and review the current custom Gunicorn start command against the image’s native logging entry point before rollout. The previous pre-deploy failed during settings import, before migration execution. [Railway health checks](https://docs.railway.com/deployments/healthchecks)
4. Run staging on a current `main` commit after approval. Wait for both recorded deployment IDs to reach `SUCCESS`. The smoke test uses the frontend’s public ingress because the backend has only a private address. It verifies the exposed backend commit at `/health/`, database readiness at `/ready/`, the frontend HTML and commit at `/version.txt`, and the proxied JSON CSRF endpoint. Compare the digest in the GitHub summary with Railway deployment metadata as part of the first rollout. [Railway service deployments](https://docs.railway.com/integrations/api/manage-services)

## Troubleshooting and rollback

- Candidate failure leaves deployable tags untouched. Inspect the candidate job’s probe, scanner, smoke test and summary. A prior release blocked on a fixable HIGH vulnerability in `libzstd1`; keep the existing Trivy gate and update affected packages or base images if it recurs.
- If moving-tag promotion fails, compare both staging tag digests with the summaries. If needed, restore both from a prior verified staging run. Retag each from `dmjx/datalens@sha256:<prior-index>` using `docker buildx imagetools create --prefer-index=false --tag dmjx/datalens:<component>-staging ...`, then confirm both tag digests before requesting any deploy. Coordinate manual tag writes with Actions so they cannot race. If there was no previous tag, repair both from a known-good pair before deploying.
- If Railway fails after promotion, inspect the recorded deployment IDs and the pre-deploy output. Check migration compatibility before rolling back the application; reverting an image does not revert the schema. Restore the two known-good registry tags and roll back both deployments in Railway, or rerun the failed staging job after fixing configuration. If rolling back to an older frontend that listened on `80`, restore the matching domain target port.
- If a GHCR promotion stops after writing one version tag, rerun **failed jobs** to keep the previously verified candidate outputs. A full rerun can produce different index digests. Resolve an immutable-tag conflict using the original verified digests or an approved new release tag. Leave previously published versions intact.

## Incident evidence and validation

The December 12 [staging run](https://github.com/KWDT-UG/datalens/actions/runs/49023129718) exported the same backend platform manifest (`b593c10e…`) and image config (`1b065bdb…`) in both builds. The literal saved from the local Docker image inspect matched the platform manifest digest. The push added an attested index (`dc295299…`), and the pull succeeded before the Docker daemon ID comparison failed. The image IDs came from different import paths. The build logs show no manifest or config drift from the cache, labels, arguments, platform or timestamps on that run. The three images in the [release run](https://github.com/KWDT-UG/datalens/actions/runs/49025427523) show the same pattern. Candidate and registry exports therefore cannot be compared using the daemon’s local `.Id` as the artifact identity. [Docker attestation storage](https://docs.docker.com/build/metadata/attestations/attestation-storage/) · [Buildx manifest promotion](https://docs.docker.com/reference/cli/docker/buildx/imagetools/create/)

The [earlier Railway job](https://github.com/KWDT-UG/datalens/actions/runs/47710779137) loaded a masked `RAILWAY_TOKEN`, installed CLI 5.77.2 and received an invalid-token response. The logs do not reveal whether the secret was expired, mis-scoped or the wrong token type. Railway’s later `dev` backend deployment failed separately at `python manage.py migrate` because Django rejected `DJANGO_ALLOWED_HOSTS`.

Run the registry regression tests with `python3 -m unittest discover -s tests/deployment -p test_registry_promotion.py`. Live Docker Hub publishing, Railway rollout and a fresh private GHCR release require external validation. Confirm the next release tag is unused and obtain approval before creating it.

## Proposed pull request description

**Promote verified OCI digests in Docker Hub and GHCR**

Build each container once, verify the registry candidate by digest, and promote that same index with its SBOM and provenance. Gate Railway on both staging tags, serialize staging promotions, and verify the two running commit markers and the proxied API. Preflight production version tags and preserve existing releases.

- [ ] On `main`, both staging candidate jobs pass and both public staging tags resolve to the verified commit pair.
- [ ] Railway authenticates with the `dev` token, both deployment IDs succeed, and commit, health, readiness and API checks pass.
- [ ] After tag approval, all three version tags resolve to verified attested digests and the packages are private.
- [ ] Failure and retry validation covers conflicting immutable tags and restoration after a partial moving-tag update.
