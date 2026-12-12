# Native error-output privacy review

Review date: 2026-12-11. Target: dedicated Multipass VM `datalens-prod-test`.
Only fresh containers, synthetic identities, generated credentials and disposable
data were used. No operator stack logs or real beneficiary records were inspected.

## Deployment recommendation

Do not approve deployment against the guide's strict source-privacy acceptance
criterion yet. The configured native outputs demonstrably carry synthetic
sensitive values into Docker logs and journald. Structured Django/Gunicorn logger
calls and Nginx access events excluded the test canaries, but that does not sanitize
native error streams. Vector filtering occurs after journald and cannot close this
source-level gap.

These are confirmed behaviors of the tested runtimes, not merely theoretical
limitations. The evidence directory contains synthetic values deliberately used
to establish exposure; do not substitute real credentials or beneficiary data.

## Findings

| Component / path | Observed native output | Source privacy result |
| --- | --- | --- |
| Nginx upstream connection failure | Full request path/query, upstream URL and client address; synthetic query token survives | Fails strict source exclusion |
| Hardened PostgreSQL 18.7 invalid parameter cast | SQLSTATE 22P02 primary ERROR includes the synthetic email-like value | Fails despite TERSE and disabled SQL/parameter logging |
| PostgreSQL warning / raised exception | Primary WARNING/ERROR contains synthetic text | Free-text primary messages remain unsafe |
| PostgreSQL authentication failure | Primary FATAL includes requested synthetic username | Authentication messages can contain personal-looking identifiers |
| Gunicorn invalid option before logger setup | argparse prints the invalid workers value directly to stderr | Custom logger cannot sanitize this path |

Representative captured excerpts (all values below are synthetic):

```text
request: "GET /api/v1/logging-probe/items/123/?token=privacy-canary-query-token-7391 HTTP/1.1"
22P02 ERROR: invalid input syntax for type integer: "privacy-canary-beneficiary@example.test"
gunicorn: error: argument -w/--workers: invalid int value: 'privacy-canary-beneficiary@example.test'
```

The Nginx and PostgreSQL markers were also found in their fixture-specific journal
messages, proving the exposure exists before Vector. Gunicorn's short-lived
invalid-option container was configured with journald; its direct stderr sample
is retained. The source may be a test-only fault endpoint or an operator option;
this establishes runtime behavior, not a claim that a particular production API
currently permits that exact malformed value.

## Controls that worked

- Django completion/exception/authentication/authorization/connectivity events
  used fixed messages, normalized routes and valid request IDs.
- The ingress replaced the client ID and its ID matched exactly one Django
  completion and one Nginx access event.
- No test query token, email-like marker, exception message marker or generated
  database password appeared in structured request logs.
- PostgreSQL statements, parameter dumps and DETAIL were absent; generated role
  passwords were absent from its server output.
- Unique-constraint detail suppression, actual deadlock reporting and
  startup/shutdown visibility worked with the production logging policy.
- Successful health/readiness probes were suppressed while failures remained.

## Resolution options

### Recommended: source-side sanitization of native streams

Add an independently tested adapter before native output reaches the container's
stdout/stderr/journald boundary. It should emit a bounded allowlist of metadata
(component, UTC time, severity, SQLSTATE where present, stable event classification)
and fixed message text. Unknown or malformed native lines must become a generic
sanitized event rather than pass through raw. Arbitrary primary error text, URLs,
client addresses and option values must not be retained.

The adapter must preserve child PID/signal handling, shutdown, exit status,
health/readiness and unprivileged execution. It must handle initialization output,
multiline/partial records, restarts, buffer limits and malformed input without
blocking server progress or leaking fallback tracebacks. PostgreSQL's hardened
entrypoint, TLS, file permissions, database roles and mounts must remain intact.
This is application/container packaging work; the infrastructure installer and
Vector configuration need not be changed to implement it.

Do not implement a few regular-expression replacements for the observed canaries:
real names, URLs, tokens and SQL values are not a finite denylist. Do not assume
JSON native output would remove primary-message content.

### Alternative: explicit temporary exception to the source-privacy requirement

An accountable owner could explicitly accept restricted raw native logging with
host journal access controls, retention limits and existing downstream dropping
of raw messages. That would be a policy exception, not satisfaction of the current
guide. Restricting VictoriaLogs output alone leaves raw journal records intact.
No such exception has been accepted in this task.

Disabling all PostgreSQL/Nginx error logging would discard required crash,
connectivity and availability diagnostics and is not the recommended resolution.

## Evidence and remaining gates

The local-only VM acceptance report and raw run evidence are archived in ignored
`notes/logging/vm-2026-12-11`; the findings above are retained as the durable summary. Full release Dockerfile builds remain a separate gate: the VM could
not resolve external registries, so runtime tests use current-source overlays on
cached release images. The initial rehearsal made no installer or collector edits. The authorized
collector follow-up below completed test-VM schema/correlation acceptance.


## Authorized collector follow-up

The subsequent [structured logging update](structured-logging-followup.md) safely
retains useful fields in VictoriaLogs and withholds native text, with fail-closed
remap behavior. It does not erase earlier raw journal contents or implement a
source-side native-output adapter. The production source-privacy recommendation
above therefore remains applicable.

## Review follow-up, 2026-12-12

Local builds of the backend production and both frontend deployment targets now
pass, and the final backend container suite passes 204 tests. This closes the
previous local build-evidence gap. Hosted CI, publication/scans and fresh target
verification remain separate gates. The native source-privacy findings above
remain unresolved; no source-stream adapter or policy exception was introduced.
See [the requirements review](requirements-review.md).
