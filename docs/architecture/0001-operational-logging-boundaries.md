# ADR 0001: Operational logging and privacy boundaries

Status: accepted for the application/collector boundary; native-output source
privacy remains an unmet release condition. Date: 2026-12-12.

Data Lens needs useful request/error diagnostics without exporting beneficiary
information. Existing independently managed infrastructure collects Docker
journald output through Vector into VictoriaLogs. Its installer must stay unchanged.

The application owns versioned JSON events, fixed messages, normalized routes and
request IDs. Nginx generates IDs at the ingress; Django trusts them only in isolated
networks. Vector validates source identity and reconstructs an allowlist, preserving
only low-cardinality service/level stream keys. Business audit data stays in its
existing database records. Host-specific activation remains a separate adapter.

Alternatives considered: direct application-to-VictoriaLogs dependencies would
couple request handling to a deployment/sink; free-text redaction would miss unknown
sensitive values; disabling native errors would lose required crash/connectivity
visibility. None satisfies the requirements better than the current separation.

Source-sanitized structured events plus downstream allowlists reduce exposure, but
native Nginx/PostgreSQL/pre-logger Gunicorn output still reaches journald unfiltered.
Downstream exclusion is not acceptance of this exposure. A complete source adapter
must preserve initialization, signals, exit status, output bounds and hardened
image contracts, and needs separate container-level verification. No exception to
the guide's source-privacy criterion has been accepted; deployment remains blocked.

Collector policy changes are validated before atomic replacement under a lock,
with private unique backups and bounded commands. Failure reports distinguish
configuration restoration from service recovery. An installer regeneration can
replace the manual policy; operators must reapply and verify it, without modifying
the installer. Migration to another platform must revisit transport, identities,
secret delivery, lifecycle and native privacy, while retaining the event contract.
