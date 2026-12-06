# Tagged GHCR image releases

`../../.github/workflows/release-images.yml` runs when a Git tag is pushed. It checks
both applications before publishing these coordinated images:

- `ghcr.io/kwdt-ug/datalens-backend:<tag>` — backend `production` target.
- `ghcr.io/kwdt-ug/datalens-frontend:<tag>` — hardened frontend `onprem` target.

Both images currently target `linux/amd64`, matching the Ubuntu rehearsal. Each
has source revision/version labels, BuildKit provenance and SBOM attestations.
Attestations are not a vulnerability scan or production acceptance evidence.
The existing `staging-images.yml` workflow remains unchanged: main-branch staging
builds, Docker Hub publication and Railway redeploys continue separately.

## Publishing

Commit and merge the intended workflow, Dockerfiles and application changes
before tagging the chosen revision. For example, when that revision is ready:

```bash
git tag -a v1.0.0 -m 'DataLens v1.0.0'
git push origin v1.0.0
```

The exact tag becomes the image tag; no `latest` alias is published. Version-prefixed
Git tags trigger the workflow, but names must meet Docker's tag syntax: at most
128 characters, starting with an ASCII letter, digit or underscore, followed by
letters, digits, underscores, periods or hyphens. Tags containing `/` or `+` fail
validation before builds. Use names such as `v1.0.0` or `v1.0.0-rc.1`.

The workflow runs backend and frontend checks before publishing. The workflow scans the published digest for fixable high and critical vulnerabilities and fails the run when found. The workflow also smoke-tests the published backend and frontend digests before recording their references; see OPERATIONS.md.

The workflow uses the repository's `GITHUB_TOKEN` with `packages: write` only in
the publishing job; no Docker Hub token or additional publishing PAT is needed.
Organization policy must permit package creation. If packages already exist,
grant this repository Actions write access to them. Visibility is controlled by
GHCR package settings; publishing does not make a private package public.
See [GitHub's package publishing documentation](https://docs.github.com/en/packages/managing-github-packages-using-github-actions-workflows/publishing-and-installing-a-package-with-github-actions).

## Deployment bundle delivery

The production Ubuntu server will receive a small versioned deployment archive
containing the final Compose file, startup/preflight scripts, configuration
examples and a release manifest with both image digests. The archive will be
built from the tagged source and transferred or downloaded to the server.
Application source, Git history and build tools are unnecessary on that server.
The final production Compose bundle and its archive publishing step are still
to be implemented. Keep real secrets and CA private keys in protected host
locations outside the archive.

## Consuming a release

Require the entire workflow, including both publishing jobs, to succeed. The
registry does not publish the pair transactionally: one image can exist even
when the other fails. Do not deploy a partial pair. Each successful publishing
job records a digest-pinned Compose reference in its Actions summary:

```yaml
image: ghcr.io/kwdt-ug/datalens-backend:v1.0.0@sha256:<published-digest>
```

Record both references and the tagged source revision in the approved release
manifest. Do not move release tags: reruns may rebuild different bytes if
upstream dependencies/base tags change. Digest pinning selects the exact tested
artifacts. A new source release should receive a new version tag.

Private package pulls on Ubuntu require a separately provisioned authorized
read credential. Do not place registry credentials in Compose or commit them.
This workflow publishes images only; it does not deploy, migrate databases,
create a GitHub Release or approve production use. Final
Compose, secret/CA mounts, image/runtime acceptance and production gates remain
in [OPERATIONS.md](OPERATIONS.md).
