# GCP

This branch is GCP's provider branch: `main`, plus the provider slots `docs/cloud-providers.md`
defines and nothing else. Read that document first. It defines the one rule that keeps this branch
mergeable: everything added here is a file `main` does not have. If something on `main` needs to
behave differently on GCP, add a hook to the slot on `main` and put the behaviour in the slot —
never edit the shared file here.

## Slots

- [x] `infrastructure/terraform/` — modules, plus configurations named `operations`, `services`,
      `web`, `mcp`, and `admin`.
- [x] `control-plane/providers/gcp/` — the GCP data plane behind the ports in `control-plane/control_plane/application/ports/`.
- [x] `infrastructure/cli/provider/targets.mk` — every `m` target listed under "Required `m` targets"
      in `docs/cloud-providers.md`.
- [x] `infrastructure/cli/provider/deployment/` — the scripts those targets run.
- [x] `infrastructure/cli/provider/helpers/` — helpers used only by those scripts.
- [x] `infrastructure/cli/provider/envrc` — application default credentials, project, and
      `PROVIDER_REQUIRED_PACKAGES`.
- [x] `infrastructure/cli/provider/feature-environment` — `$FEATURE_ENVIRONMENT` to a project.
- [x] `infrastructure/cli/provider/declared-deployables` — the keys of the `services` and `apps` maps in
      `configurations/services/terraform.tfvars`, read as text without Terraform or the cloud.
- [x] `infrastructure/docker/provider/{services,apps,mcp,admin,backfills}/` — Cloud Build recipes. The
      `Dockerfile`s are portable and stay on `main`.
- [x] `.github/workflows/` — `deployment.yaml`, `create-feature-environment.yaml`,
      `destroy-feature-environment.yaml`, `pull-request-cloud-checks.yaml`.
- [x] `.agents/rules.provider.json` and `.agents/rules/firestore-indexes.md`.
- [x] `.agents/skills/deploy-branch/` and `.agents/skills/investigate-systems/`.
- [x] `docs/bootstrap.md` — an empty GCP organization folder to a first deploy.
- [x] `docs/rename.provider.md` and `docs/remove-sample.provider.md` — the GCP sections of
      `docs/rename.md` and `docs/remove-sample.md`.
- [x] `.gcloudignore` — what `gcloud` must not upload as a build context.

## What is shaped differently here

- **Three projects, one of them shared.** Operations hosts the Shared VPC, the state bucket and the
  registry; production and feature are service projects attached to it. Feature environments are
  Terraform workspaces prefixing resources inside the feature project, so a branch costs a prefix
  rather than a project.
- **Pools are pushed to.** Pub/Sub and Cloud Tasks both deliver over HTTP into Cloud Run, so a pool
  is an ordinary server and `pool_driver()` returns `None` — the same shape `main` runs locally. AWS
  and Azure have no push delivery and have to pull.
- **The change feed is managed.** `modules/eventarc-trigger` points Eventarc at a Firestore
  collection and at the trigger pool's route. No stream, no pipe, no leases container.
- **Images build in the cloud.** Each component has a `cloudbuild.yaml` rather than a local
  `docker buildx` invocation, which is why `.gcloudignore` exists and why the build service account
  needs `logging.logWriter` and `artifactregistry.writer` before the first deploy.
- **Secrets are references.** `configurations/operations/secrets.tf` declares every secret a provider
  issues, once and empty; a person adds the values. Cloud Run services and jobs name a secret and
  read its latest version at start (`secrets` on the `cloud-run-*` modules), so no secret value
  passes through Terraform variables or state. The only values Terraform makes are generated:
  `REDIS_PASSWORD`, which the cache VM reads at boot, and each environment's
  `CONFIRMATION_TOKEN_SECRET`. The web build is the exception: Vercel cannot read Secret Manager,
  so `SENTRY_AUTH_TOKEN` is copied into the Vercel project as a sensitive variable. Each
  deployable's service account may read exactly the secrets its configuration references
  (`google_secret_manager_secret_iam_member` per secret: `deployable-secret-accessor` in services,
  `admin-secret-accessor`, `mcp-secret-accessor`); none holds `secretmanager.secretAccessor` on a
  project, so a service, app, admin or the MCP server cannot read the Vercel or Sentry tokens or
  another environment's secrets. A secret added to a configuration's `secrets` is granted with it.
- **`m check-cloud-onboarding` reads the services tfvars.** Beside `terraform validate` it runs
  `configurations/services/tests`, a `terraform test` that plans the committed `terraform.tfvars`
  against mocked providers. The `services` and `apps` variables refuse an unknown component kind, an
  executor whose pool its entry does not declare, and a name that is both, so a malformed entry fails
  there instead of at `m terraform-services`. A service or app with no entry is `m doctor`'s check.
- **CI holds no secret.** Every workflow exchanges a GitHub OIDC token through the workload identity
  pool in `modules/workload-identity`.
- **The control plane is pushed to as well.** `IJobRunner` is Cloud Run jobs and `ILogReader` is
  Cloud Logging, but `IOperatorAuth` is the interesting one: IAP verifies the operator before the
  request arrives and signs an assertion whose audience is the load balancer's numeric backend
  service id, so the adapter has to resolve that id at startup and keep a project-number table.
  `control_plane_provider_gcp/cloud/` holds the REST clients all three are built on. Inside a job,
  `current_execution()` reads the execution named by `CLOUD_RUN_JOB` and `CLOUD_RUN_EXECUTION`, and
  `started_by` is the execution's `creator`, the email Cloud Run attests started it; the backfill job
  records it beside the operator the launcher claims. The job runs as `{env}admin-s`, whose
  `roles/run.developer` already reads executions.

## Persistence contracts

How this provider meets `docs/ports-and-adapters.md` section 9:

- **Create if absent** is Firestore's `create`, which fails with `ALREADY_EXISTS` when the document is
  there; that answers `False`. A create Firestore aborts under contention is retried a few times and
  then raised as `TRANSACTION_CONFLICT`. On the blob-backed store (`FireStorage`) each create
  attempt uploads its blobs first, under field ids carrying a random suffix no other attempt shares,
  and only then creates the document that points at them. A reader never sees a created document
  whose blobs are missing, and a losing creator never overwrites the winner's blobs; it deletes its
  own and answers `False`. An upload that fails deletes what the attempt uploaded and raises, so no
  document was created and a retry can still win. A later `set` writes the blobs under the plain
  field ids; the create's suffixed blobs stay until the document is deleted.
- **Absent reads** are transactional reads: `exists(..., uow=...)` reads through the Firestore
  transaction, which locks the document whether or not it is there. The default database runs
  Firestore's pessimistic concurrency, so a contender waits on that lock or is aborted rather than
  committing over the read. A read after a write inside a block is refused as `CLOUD_ERROR`.
- **Field updates of an absent document** are Firestore updates, which carry an `exists`
  precondition. `update_fields` after a `delete` of the same document in the block raises
  `RESOURCE_NOT_FOUND` when it is called, from the writes the transaction already holds; one whose
  document is absent at commit fails the commit with `NOT_FOUND`, raised as `RESOURCE_NOT_FOUND`
  with nothing written. `field_set` and `mutate_fields` turn `NOT_FOUND` into the same error.
- **Field queries** are a `select` projection.
- **Expiry** needs no conversion: a `datetime` is stored as a Firestore `Timestamp`, which is the
  form TTL acts on. `configurations/services/persistence.tf` puts a TTL policy on field `ttl` for
  each service's `events`, `commands`, `audit` and `idempotency_keys` collection groups
  (`local.expiring_collections`). A TTL policy names a collection group by its id, so a partitioned
  collection (`{service}_{partition}_{collection}`) cannot carry one; keep expiring collections
  unpartitioned, and add a new one to that list.
- **Named tasks** become Cloud Tasks task names (`<queue>/tasks/<name>`). There is one queue per
  handler and command, so the queue scopes the name to `(handled_by, task)`. A duplicate answers
  `409 ALREADY_EXISTS`, which is success. Cloud Tasks keeps a name for about an hour after its task
  ran or was deleted, so a re-submission inside that window is dropped and one after it is delivered
  again. A scheduled named task is both delayed and de-duplicated natively.

## Addressing a deployable

A command's handler (`handled_by`) and a token's issuer are a service or an app, both named by their
`Service` or `App` value. The adapter addresses a deployable called `<name>` in feature environment
`<env>` (empty in production) as:

| What | Service | App (`App.includes(name)`) |
| --- | --- | --- |
| Service account (`service_identity`, `sign_jwt`, `verifying_keys`, the task's OIDC token) | `<env><name>-s@<project>.iam.gserviceaccount.com` | `<env><name>-a@<project>.iam.gserviceaccount.com` |
| Pool URL (`get_url`, task target) | `https://<env><name>-p-<pool>-<project number>.<region>.run.app` | the same |
| Queue | `<env><name>-<task>-<random hex>`, found through `CLOUD_TASKS_QUEUES_JSON["<name>:<task>"]` | the same |
| Pool of a command | `EXECUTOR_POOLS_JSON["<name>:<task>"]` | the same |

`<name>` is used verbatim everywhere: in the service account id, the Cloud Run names, the queue name
and the hostname. So a `services` or `apps` key is lowercase letters, digits and hyphens, starts with
a letter and does not end with a hyphen; `modules/deployable-names` refuses any other at plan time,
so `push_deliverer` must be `push-deliverer` (and so must its `Service` or `App` value). Underscores
in a pool, job or command name do become hyphens in the URL, the Cloud Run name and the queue name.
`cloud/project.py`'s `deployable_service_account` is the one place the suffix is chosen.

The services configuration creates both from `terraform.tfvars`: `services` and `apps` are merged
into one map of deployables, so an app's servers, pools, listeners, executors and jobs, and the
`CLOUD_TASKS_QUEUES_JSON` and `EXECUTOR_POOLS_JSON` entries for them, come out exactly as a service's.
An app gets an `-a` service account with fewer roles than a service (no Firestore, no buckets, no
Eventarc triggers or indexes), and every service may act as it, because a service enqueues the
tasks an app's executors run. `apps` defaults to empty:

```hcl
apps = {
  bot = {
    servers        = { rest = {} },
    executor_pools = { standard = { timeout_seconds = 60 } },
    executors      = { deliver_message = { pool = "standard" } },
    listeners = {
      deliver_message = {
        subscriptions = [{ event_name = "InvoiceIssued", source_service_name = "billing", topic_name = "domain_events" }]
      },
    },
  },
}
```

A server answers under `path_prefix`, `/rest/<name>/` unless the entry sets one, and `m deploy-<app>`
builds `infrastructure/docker/apps/Dockerfile` with `APP=<name>` into the environment's `apps`
registry.

## Tests

`m test-provider-gcp` runs the mocked adapter tests, the shared task queue conformance classes against
an in-process fake of the Cloud Tasks API (`tests/test_conformance_cloud_tasks.py`), and, when
`FIRESTORE_EMULATOR_HOST` is set, the shared document store and transaction conformance classes
against the Firestore emulator (`tests/test_conformance_firestore_emulator.py`; skipped otherwise).

`m test-firestore-emulator` runs all of them. It starts the emulator from
`gcr.io/google.com/cloudsdktool/google-cloud-cli:emulators` in a container of its own on a free local
port, sets `FIRESTORE_EMULATOR_HOST`, runs `m test-provider-gcp`, and removes the container however the
run ends. It needs Docker running, and no Java on the host. Arguments after `--` go to pytest.

The emulator settles lock contention by timing out after two seconds, which can abort an outside
writer instead of the transaction, or every contending transaction; `TestAbsentReads` allows both, so
it passes there as written.
