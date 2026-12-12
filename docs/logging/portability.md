# Logging placement and portability

The application owns the JSON event contract in `backend/apps/common/logging.py`
and the request context in its middleware. Nginx emits the corresponding ingress
records. These producers do not depend on Vector or VictoriaLogs APIs.

`deploy/logging` is the appropriate home for the Vector adapter: source selection,
field validation, message reconstruction, route allowlists and policy generation.
`apply_vector_policy.py` is explicitly an Ubuntu/systemd activation adapter, with
current protected paths and service names. It is not a portable installer.

VM-specific image rollout, synthetic seeding and authenticated exercises live in
ignored `notes/logging/test-stack-helpers`. Automated activation checks live in
`tests/deployment`. Generated policy and test output are ignored; source templates,
generators and the declared-route snapshot are reviewable inputs.

A platform migration can retain the application contract, request IDs and privacy
rules. It must adapt source metadata/identities, the logging driver or collection
transport, service lifecycle, secret delivery and sink configuration. Re-run the
native-output privacy probes and end-to-end correlation checks on that platform.
A different collector requires translating the Vector policy and its regression
cases; moving directories alone does not make its configuration interchangeable.

Keep the infrastructure installer unchanged. Its regeneration can overwrite the
manual Vector override, so reapply and verify the separate policy afterward.
See [the handover](structured-logging-followup.md) for deployment and rollback
procedures and [the adapter README](../../deploy/logging/README.md) for commands.

Downstream filtering protects VictoriaLogs, but cannot remove sensitive native
output already captured in the host journal. The documented source-output privacy
and release publication/target verification gates remain deployment requirements.
The latest local Dockerfile build results are in [the review](requirements-review.md).
