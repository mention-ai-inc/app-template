---
paths:
  - "backfills/backfills/**/*.py"
  - "control-plane/control_plane/domain/**/*.py"
  - "library/library/domain/**/*.py"
  - "services/*/*/**/domain/**/*.py"
---

## No default values on aggregates, entities, event payloads, or command payloads

Every field on an aggregate, entity, model value object, event payload, or command payload is **required and has no default**. A default value is a lie the schema tells: it makes an absent field look like a present one, so a document that was never migrated deserializes as if it had been, and the bug surfaces later — as a silently wrong count, an empty list where data should be, a null that propagates into an LLM prompt — far from the change that caused it.

The wrong move is adding a field with a default so that old documents keep parsing. The right move is adding it as required and migrating the old documents to carry it.

This also rules out the softer variants of the same shim: a default factory, an optional field defaulted to null purely so unmigrated data validates, and model configuration or before-validators that fill in a missing key.

### Adding a field to an existing model → write a backfill

When a model already has stored documents, adding a required field means **writing a backfill migration**, not defaulting the field.

1. Add the field as required on the model.
2. Add a date-prefixed migration to the `backfills/` package, exposing a backfill with a name, a description and a run function. The package discovers migrations automatically — migrations are data, not new CLI commands.
3. Migrations run **raw**: they go through the installed cloud provider's document store against a permissive model declared in the migration itself — no service imports, no events — precisely because the real model rejects the old shape they are there to fix. Going through the provider rather than a cloud SDK keeps `backfills/` free of any cloud dependency.
4. Support a dry run: the run function takes the environment, an `apply` flag and an optional organization id, writes only when `apply` is true, and prints what was (or would be) rewritten.
5. Make it idempotent — skip documents that already carry the field, and mint any new IDs deterministically from stable inputs so partial runs and re-runs converge.

Run it with `m admin -- backfill list` / `m admin -- backfill run <name> [--apply] [--organization-id ...]`. **The backfill must run to completion in an environment before the new service code is deployed there** — it is a hard prerequisite, not a cleanup task.

`m admin -- backfill run` launches the `${env}admin-j-backfill` job through the cloud provider and
follows it to completion, so the work happens inside the environment's own network — backfills that
touch Redis work in every environment, production included. The job runs the deployed `backfills`
image, so deploy it first — `m deploy-admin` in a feature environment, or the **Deployment** workflow's
`admin` input for production — and run the backfill *before* the deployment that depends on it. See
`backfills/README.md` and `internal/admin/README.md`.

### Event and command payloads

Same rule, no backfill: payloads are messages, not stored records. A new field is required, and the publisher and consumer deploy together. Do **not** default a field so that in-flight or replayed old messages keep parsing — if a message shape has to change compatibly, that is a decision to raise explicitly, not to paper over with a default.

### The narrow exception

A default is fine only when it is part of the domain, not part of a migration:

- Identity and lifecycle plumbing on base classes (a generated event id, `ttl`, `published_at`).
- A field whose absence is genuinely meaningful **from the model's first day** — a nullable `error`, a nullable `expires_at` — where null means "no error" / "never expires", not "we haven't backfilled this yet".

If you are reaching for a default because documents already exist without the field, that is the case this rule exists to stop. Write the backfill.
