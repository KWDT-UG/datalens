# ADR 0002: Capture native output inside the container

Date: 2026-12-12. Status: implementation under verification.

ADR 0001's source-privacy gate cannot be closed by Vector: native Nginx,
PostgreSQL and pre-logger Gunicorn errors reach journald first. Disabling errors
loses required operational visibility; free-text replacement cannot recognize all
sensitive data. User authorization is to address the blocker, without changing
the infrastructure installer or accepting a privacy exception.

Use a static standard-library Go supervisor around each original production
entrypoint, including migration execution. A named Docker build context shares
its source without widening application build contexts. The production PostgreSQL
image derives from the exact existing hardened digest, adding only the supervisor;
its original entrypoint, user, server binary, TLS and data layout remain intact.
The coordinated release adds a PostgreSQL policy-image artifact.

Every captured line is reconstructed from a finite public contract. Native text
becomes fixed component/severity/SQLSTATE classifications, never raw messages.
JSON is also validated and reconstructed: event/component, method, declared route,
request ID, status and numeric durations; message and deployment metadata are
controlled. Arbitrary fields, SQL, stack text, URLs and personal data are discarded.
The checked-in generated contract is drift-checked in CI.

The supervisor starts signal handling before the child, forwards server control
signals to the original master, and preserves its exit status. It bounds partial
lines, discards oversized frames through newline, captures stdout/stderr from
startup, drains remaining output with a deadline, and kills leftover child-group
members on exit. A bounded output queue drops sanitized records under sustained
sink backpressure instead of blocking the service; a fixed drop diagnostic is
best-effort when the sink recovers. No error path falls back to raw text.

This protects managed container entrypoints. `docker exec` operator tools and host
processes do not go through this wrapper; keep their output in protected operator
channels. Earlier raw journal records are not rewritten or removed. Access control,
retention and audit requirements still apply. Do not bypass the image entrypoint
in deployment overrides. Direct application dependencies on Vector/VictoriaLogs
remain absent; the installer stays unchanged.

Acceptance requires real native-fault and startup tests, signal/exit behavior,
malformed/chunked/oversized input, closed/blocked output, PostgreSQL18 TLS and role
preservation, and checks at the Docker/journald boundary before collector filtering.
Only then roll out on the dedicated test VM with protected configuration rollback
and the existing database volume, followed by settings/correlation/UI verification.
