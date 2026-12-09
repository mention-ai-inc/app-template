## Finish every implementation with a deployment plan

Code that is written but never shipped changes nothing. When you finish implementing a task, end your
final message with a short **Deployment plan** section: the ordered `m` commands that would ship what
you just changed, derived from the actual diff. Not a generic checklist — if the diff touched two
services and a Terraform file, name those three targets and the order they run in.

Write the plan; do not run it. Deployment changes shared infrastructure, so these targets run only
when the user explicitly asks (see `AGENTS.md`). Local `m deploy-*` works against a feature
environment only — it refuses to run against production. Production ships through the **Deployment**
GitHub Actions workflow, which the `deploy-branch` skill drives end to end.

### Deriving it from the diff

| Changed path | Target |
| --- | --- |
| `services/<name>/**` | `m deploy-<name>`, for example `m deploy-notes` for the sample service |
| `apps/<name>/**` (a backend app, with a `pyproject.toml`) | `m deploy-<name>`, for example `m deploy-channels` |
| `library/**` | `m deploy-<name>` for **every** service; they all vendor the library |
| `control-plane/providers/azure/**` | the same: the image installs every provider distribution it finds |
| `apps/web/**` | `m deploy-web` (this also applies the web Terraform) |
| `apps/mcp/**` | `m deploy-mcp` |
| `apps/mobile/**` | no `m deploy-*` target; mobile ships via `mobile-deployment.yaml` |
| `internal/admin/**` | `m deploy-admin` |
| `infrastructure/terraform/configurations/services/**` | `m terraform-services` |
| `infrastructure/terraform/configurations/operations/**` | `m terraform-operations` |
| `infrastructure/terraform/configurations/mcp/**` | `m terraform-mcp` |
| `infrastructure/terraform/configurations/admin/**` | `m terraform-admin` |
| `backfills/**` | `m deploy-admin`, then `eval "$(m environment-settings)"` and `m admin -- backfill run <name>`; see `deploy-branch` |

`m deploy-<service>` redeploys every component of that service, which is almost always what you want.
A service's components are its REST server, its pools, and its jobs — `m deploy-notes-pool-standard`
names one, and only when you are certain nothing else in the service changed. `m deploy-changes`
infers targets from the diff — convenient, but it hides the ordering below, so prefer explicit targets
in a written plan.

A deploy on Azure is `az containerapp update --image` against the freshly pushed image, which creates
a new revision and shifts all traffic to it, plus `az containerapp job update` for anything that runs
on a schedule. A job takes the new image and nothing else: its cron trigger already points at the job,
so the next run picks it up. Every Container App and job sets `ignore_changes` on the container's
image and command precisely so that a later `m terraform-services` does not roll a deployed revision
back.

A backend app under `apps/` is configured in the `apps` map of the services `terraform.tfvars`, beside
`services`, and deploys exactly like a service: its servers, pools, executors, listeners and jobs, its
own identity and signing key, but no Cosmos DB container, storage containers, or triggers.

Executors, listeners, and triggers are **routes inside a pool**, not deployable units of their own.
Adding one to an existing pool ships with `m deploy-<service>` alone. What still needs
`m terraform-services` is infrastructure the route depends on: a **new pool**, a **new Service Bus
queue** (that is, a new executor entry in `terraform.tfvars`), a **new topic subscription with its SQL
filter rule** (a new listener subscription), a **new Cosmos DB change feed trigger** (the lease
container the trigger checkpoints into), or a **new job**.

A pool's scale rules are Terraform's too. A Container App pool scales on the Service Bus queue or
subscription depth named in its `custom_scale_rule` blocks, so a route whose queue Terraform has not
created yet leaves the pool with nothing to scale on, and `SERVICE_BUS_QUEUES_JSON`,
`SERVICE_BUS_SUBSCRIPTIONS_JSON` and `CHANGE_FEED_TRIGGERS_JSON` are how the pool driver finds its
sources at all. A pool whose routing table names no source it serves fails loudly on start rather than
idling.

### Ordering is the part worth thinking about

State the order explicitly and give the reason for each constraint, so a reader can check it. The
recurring ones:

- A **backfill for a newly required field** runs *before* the services that read it deploy — new code
  rejects unmigrated documents. See `no-schema-defaults`.
- A backfill that **emits domain events** runs *after* its consumers deploy, or the events land on
  code that cannot handle them.
- Where two surfaces share a contract, the **tolerant side goes first** — a client that accepts both
  shapes before the server that requires the new one.
- An **event or command payload gaining a required field** means publisher and consumer deploy
  **together**; they cannot be sequenced apart.
- Terraform that creates a topic subscription applies **after** the code that handles the event
  exists — the subscription accumulates matching messages from the moment it is created, and the pool
  must already serve the route or they exhaust `max_delivery_count` and land in the subscription's
  dead-letter sub-queue.
- A **new pool** applies before the deploy that fills it, and an executor **moving between pools** is
  a Terraform-only change: apply it, and in-flight messages on the old queue drain against the route
  it still serves.

- The **first services apply on an environment whose task queues predate duplicate detection**
  replaces every task queue and drops what is in it. Drain first; `deploy-branch` section 7 has the
  steps.

Call out anything the plan depends on that you could not verify, and say what still needs a run in a
feature environment. If the ordering does not follow from the diff, say so and ask rather than
guessing.
