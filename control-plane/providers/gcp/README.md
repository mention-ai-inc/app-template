# control-plane-provider-gcp

The Google Cloud data plane behind the ports in `control-plane/control_plane/application/ports/`:
Firestore as the document store and transaction, Pub/Sub as the event bus, Cloud Tasks as the task
queue, Cloud Storage as the blob store, Secret Manager, and IAM-backed identity.

Installing this distribution is what selects GCP — it registers `gcp` in the `acme.cloud_provider`
entry-point group, and `control_plane.providers.registry` picks it up. Nothing in `control-plane`
imports it.

The admin control plane's adapters live here too: `control_plane_provider_gcp/cloud/run.py`,
`logging.py`, and `compute.py` are the REST clients behind `IJobRunner`, `ILogReader`, and
`IOperatorAuth`. This distribution depends on `control-plane`, never the other way round, and the
product kernel in `library` never imports it.

What a delivery carries back into the shared error handler and command results is read here, by the
same parsing that delivers it (`docs/ports-and-adapters.md`, section 12): `Pubsub.delivered_attributes`
parses the push envelope with `PubSubMessage`, the model `PubSubMessageParser` takes;
`Tasks.delivery_attempt` is `X-CloudTasks-TaskRetryCount` plus one; and
`GcpRuntimeContext.request_trace_id` is the trace part of the Google front end's
`X-Cloud-Trace-Context`.

Run its suite with `m test-provider-gcp`; set `FIRESTORE_EMULATOR_HOST` to also run the shared document
store and transaction conformance classes against the Firestore emulator. `PROVIDER.md` at the
repository root says how this provider meets each persistence contract and how to start the emulator.
