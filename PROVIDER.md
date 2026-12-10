# Azure

This branch is Azure's provider branch: `main`, plus the provider slots `docs/cloud-providers.md`
defines and nothing else. Read that document first. It defines the one rule that keeps this branch
mergeable: everything added here is a file `main` does not have. If something on `main` needs to
behave differently on Azure, add a hook to the slot on `main` and put the behaviour in the slot —
never edit the shared file here.

## Slots

- [x] `infrastructure/terraform/` — modules, plus configurations named `operations`, `services`,
      `web`, `mcp`, and `admin`.
- [x] `control-plane/providers/azure/` — the Azure data plane behind the ports in `control-plane/control_plane/application/ports/`.
- [x] `infrastructure/cli/provider/targets.mk` — every `m` target listed under "Required `m` targets"
      in `docs/cloud-providers.md`.
- [x] `infrastructure/cli/provider/deployment/` — the scripts those targets run.
- [x] `infrastructure/cli/provider/helpers/` — helpers used only by those scripts.
- [x] `infrastructure/cli/provider/envrc` — subscription, tenant, region, the `containerapp`
      extension, and `PROVIDER_REQUIRED_PACKAGES`.
- [x] `infrastructure/cli/provider/feature-environment` — `$FEATURE_ENVIRONMENT` to a resource group.
- [x] `infrastructure/cli/provider/declared-deployables` — the `services` and `apps` keys of the services
      `terraform.tfvars`, read from the file without Terraform or Azure, for `m doctor`.
- [x] `infrastructure/docker/provider/{services,apps,mcp,admin,backfills}/` — build and push recipes. The
      `Dockerfile`s are portable and stay on `main`.
- [x] `.github/workflows/` — `deployment.yaml`, `create-feature-environment.yaml`,
      `destroy-feature-environment.yaml`, `pull-request-cloud-checks.yaml`.
- [x] `.agents/rules.provider.json` and `.agents/rules/deployment-plan.md`.
- [x] `.agents/skills/deploy-branch/` and `.agents/skills/investigate-systems/`.
- [x] `docs/bootstrap.md` — an empty Azure subscription to a first deploy.
- [x] `docs/rename.provider.md` and `docs/remove-sample.provider.md` — Azure's sections of the rename and
      remove-sample guides.
- [ ] A root ignore file. Azure needs none: images build locally with `docker buildx` against the
      `Dockerfile.dockerignore` beside each `Dockerfile`, and nothing uploads a source context to
      the cloud.

## What is shaped differently here

- **Feature environments are prefixes in one subscription**, as on AWS. There is one subscription and
  one tenant; operations, production and feature are resource groups, and every feature environment is
  a Terraform workspace whose name prefixes the resources it creates.
- **Pools pull.** Service Bus has no push delivery, so a pool receives from its queue or subscription
  and replays the request into its own FastAPI app in process. `SERVICE_BUS_QUEUES_JSON`,
  `SERVICE_BUS_SUBSCRIPTIONS_JSON` and `CHANGE_FEED_TRIGGERS_JSON` are how it finds its sources. A trigger
  names a collection in the services `terraform.tfvars` (`publish_event = { collection = "events" }`),
  and `modules/cosmos-change-feed-trigger` turns it into the `documentType` the document store writes,
  `<env><service>_<collection>`, which is what the pool filters the container's change feed on.
- **A failed delivery is held before it is abandoned.** An executor or listener post that fails is
  kept under its renewed lock for 2 seconds after attempt 1, doubling to at most a minute, then
  abandoned, so a short dependency outage does not spend every attempt at once. Service Bus counts
  the deliveries and dead-letters at `max_task_attempts` / `max_delivery_attempts` as before; a crash
  during the wait lets the lock expire and the message return
  (`control-plane/providers/azure/README.md`).
- **One replica reads each trigger's change feed.** A trigger's continuation lives in one lease
  document in its lease container, and a pool replica reads the feed only while it owns that lease:
  it takes the lease when it is free, released or not renewed for thirty seconds, renews it before
  every batch, every ten seconds while a batch is being delivered and with every continuation it
  writes, and writes only with an `If-Match` on the lease's etag. A replica that finds its lease taken
  over delivers nothing after the item in flight and never moves the continuation, and a stopping
  replica stops after the item in flight and releases the lease so the next revision starts at once. The continuation is recorded after every
  delivered page of the feed, so delivery stays at least once: a takeover or a failed post resends
  only the page that was not recorded. A failed post is retried with a backoff capped at a minute and
  an error log naming the trigger, the item and its consecutive failures.
- **A change the handler keeps refusing is parked, not dropped.** After the trigger's
  `max_delivery_attempts` consecutive failures of one version of an item (5 unless the trigger sets
  it in the services `terraform.tfvars`, as executors and listeners do), the pool writes a parked
  record (`trigger`, `itemId`, `item`, `failures`, `reason`, `parkedAt`) into the trigger's lease
  container, logs an error, and delivers the items after it. The record is written before the
  continuation moves past the item; if it cannot be written the trigger stays where it was and keeps
  retrying. An operator finds parked changes by running
  `SELECT * FROM c WHERE IS_DEFINED(c.parkedAt)` on `<service>-<trigger>-leases` in the portal's Data
  Explorer, and replays one by saving the item named by `itemId` unchanged in the service's container
  once the handler is fixed, then deleting the record (`control-plane/providers/azure/README.md`).
  There is no replay tool.
- **CI holds no secret.** Every workflow exchanges a GitHub OIDC token for an Entra token through
  `azure/login@v2` against the federated credentials in `modules/github-federation`. Entra matches a
  credential's subject exactly, so every subject is built from the operations configuration's
  `github_subject_prefix`, the `sub_claim_prefix` GitHub issues for the repository
  (`m github-subject-prefix` prints it): `repo:<owner>/<repo>` by default,
  `repo:<owner>@<owner id>/<repo>@<repo id>` for a repository with immutable subject claims (every new
  repository).
- **Nothing a merge or a pull request runs holds the subscription.** Every job signs in with
  `AZURE_CLIENT_ID` as the `<display name> GitHub Actions CI` identity, federated for `main` and `pull_request`,
  which holds Contributor, Storage Blob Data Contributor and a conditioned Role Based Access Control
  Administrator on the production and feature resource groups, Key Vault Secrets and Crypto Officer on
  their vaults, Reader on the operations resource group, DNS Zone Contributor on the zone, AcrPush on
  the registry and data access to the `terraform-state` container. The
  condition admits only the roles the deploy configurations assign (`deploy_assigned_roles` in
  `modules/permissions`), so a role a configuration starts assigning goes there, and operations is
  applied, first. The `<display name> Terraform` identity, Owner on the subscription, federates only the `operations`
  GitHub environment, which carries a `main`-only branch policy, required reviewers where GitHub's
  plan offers them, and `AZURE_OPERATIONS_CLIENT_ID`; the
  Deployment workflow's `operations` job is the one job that declares it. Resource groups, role
  definitions and Entra applications (admin's included) are therefore operations' alone: the
  `operations/README.md` lists every role and how to move a deployment applied before this.
- **`validate-schemas` runs pull-request code against production data.** The job authenticates as
  the `<display name> GitHub Actions CI` identity through its `pull_request` federated subject, and that identity holds
  Cosmos DB Data Reader on the production account (and its other production roles, Contributor and
  the vaults' Secrets and Crypto Officer among them). Whatever a pull request's branch puts in `m validate-data` or the language hook runs
  with that reach, so the job runs only for branches of this repository, never forks, and anyone who
  can push a branch can read production data through it. It warns and passes only when production is
  not created yet; a credentials or read failure on an existing production fails it, and its comment
  carries counts and document ids, never field values. To put it behind a reviewer: create a GitHub
  environment (for example `production-data`) with required reviewers and `main`-only deployment
  branches off, give the job `environment: production-data`, add a `github-federation` module in
  operations Terraform with the single subject `<github_subject_prefix>:environment:production-data`
  holding Reader on the production resource group and Cosmos DB Data Reader on its account, set that
  environment's `AZURE_CLIENT_ID` to its client id, and then remove
  `github-actions-production-data-reader` and the `pull_request` subject's production reach from the
  CI identity.
- **Names are short.** Container Apps caps a name at 32 characters, so `modules/container-app-name`
  truncates and appends a digest. `infrastructure/cli/provider/helpers/container-app-name` mirrors
  that function for the scripts that have to name an app the `deployable_components` output does not
  cover.
- **Front Door endpoints are named after their host.** An endpoint's name, and its
  `<name>-<hash>.azurefd.net` host, is reserved across every tenant, so `<env>api` would collide with
  any other product's. `modules/front-door` names the endpoint after the API's own host
  (`demoapi.example.com` becomes `demoapi-example-com`, shortened with a digest past Front Door's 46 characters) and tags it
  with its feature environment, which `m list-feature-environments` and
  `m ensure-feature-environment` read. An environment whose endpoint was named `<env>api` before this
  gets a new endpoint on its next services apply; Front Door takes up to twenty minutes to serve a new
  endpoint's routes.
- **The control plane needs its own role.** `IJobRunner` starts a `manual_trigger_config` job through
  the ARM jobs API, which `Reader` does not permit, so `admin-identity` carries a custom role with
  exactly `Microsoft.App/jobs/read`, `start/action` and `executions/read`. Operations defines it once
  per environment resource group (`<slug>-production-job-operator`, `<slug>-feature-job-operator`),
  because the CI identity cannot create role definitions.
- **Backfills run as their own identity.** `admin-j-backfill` runs as `{env}admin-backfill`, which
  holds the Cosmos DB data role on the environment's database, Key Vault Secrets User and AcrPull,
  and nothing else; a backfill that needs Service Bus or blobs adds the role to `backfill_roles` in
  `modules/permissions`. `{env}admin-s` (the admin API, its trigger pool and the seed job) holds the
  data role on admin's container and its trigger's lease container only. `{env}admin-backfill` also holds Reader on
  its own job, to read the execution it runs: the backfill job audits its own run, and
  `current_execution()` names that execution from `CONTAINER_APP_JOB_NAME` and
  `CONTAINER_APP_JOB_EXECUTION_NAME`, with `started_by` from the execution's `systemData.createdBy`
  when ARM returns it (otherwise the operator is recorded as claimed). The person who runs
  `m admin -- backfill run` needs only to start the job and read its logs, and writes nothing: list
  them by environment in `backfill_operators` of the admin `terraform.tfvars`, which grants the
  job-operator role on the backfill job alone and Log Analytics Reader on the workspace, and no data
  role. `m environment-settings`, which `m admin` reads
  its settings from, reads Terraform state, so an operator without state access gets those `export`
  lines from someone who has it. `ILogReader` queries
  `ContainerAppConsoleLogs_CL` — note that wants the workspace GUID, not the ARM resource id — and
  ingestion lags, so an execution can finish before its logs arrive.
- **`m admin` reads Terraform's settings.** The services and admin configurations publish
  `local_environment`, the nonsecret settings those adapters and the audit record read, and
  `m environment-settings` prints them as `export` lines for `eval "$(m environment-settings)"`.
  They are nonsecret by design, and `backfill run` needs no secret: the job lists the environment's
  Clerk organizations itself. `seed run` still writes its launch's audit record from the laptop, so
  it needs a data role on admin's container, which no Terraform here grants a person, and, without `--organization-id` or
  `FEATURE_ENVIRONMENT_SEED_ORGANIZATION_ID`, `CLERK_SECRET_KEY` from the feature vault.
- **A custom domain's certificate is bound outside the provider.** Azure issues a managed certificate
  only for a hostname an app already carries, and azurerm has no resource that binds one, so
  `modules/container-app-server` adds the hostname unbound, then creates the certificate, then binds
  it with `az containerapp hostname bind` from a `terraform_data` provisioner (and removes the
  hostname with `az containerapp hostname delete` before the certificate is destroyed). Wherever
  admin or MCP Terraform runs needs `az`; `run-terraform` installs the `containerapp` extension there.
- **The gate is the platform's.** `IOperatorAuth` reads the `X-MS-CLIENT-PRINCIPAL` header the
  container app's built-in auth injects after terminating Entra sign-in. `admin_ip_allowlist` narrows
  who can reach the login page; it is not the thing keeping anyone out.
- **Apps are services without storage.** The services configuration's `apps` map takes the same
  component settings as `services`. Each app gets an identity `{env}<app>-s`, a signing key
  `{env}<app>-s-signing`, queues `{env}<app>-<command>`, and a place in every deployable's
  `SERVICE_BUS_QUEUES_JSON`, but no Cosmos DB container, data role, storage container or trigger. Its
  image is `<env>apps/<app>` built from `infrastructure/docker/apps/Dockerfile` with `APP`.
- **Every deployable signs with its own Key Vault key.** `IIdentity.sign_jwt` signs as
  `{env}<name>-s` with the key `{env}<name>-s-signing`, and verifying reads the caller's key. Feature
  environments share one vault, so no key role is granted on the vault or the resource group: each
  deployable holds Key Vault Crypto User on its own key alone, and Key Vault Reader (the public key,
  `keys/read`, no `sign`) on each other deployable's key in its environment. Admin has no key of its
  own; it holds Key Vault Crypto User on exactly the keys of the services named in its
  `impersonated_services` (`notes`, the service `internal/admin/admin/seed/auth.py` signs as). The
  first services and admin applies on an environment created before this remove the resource-group
  Crypto User assignments and add the per-key ones in the same apply; Terraform may delete before it
  creates, and Azure RBAC takes minutes to propagate, so signing and verifying can fail for those
  minutes. Apply in a quiet window, services before admin.
- **Task queues deduplicate.** A named task is a Service Bus message id on a queue with duplicate
  detection (`PT1H`). A queue gets duplicate detection only when it is created, so the first apply on
  an environment whose queues predate it replaces every task queue; `deploy-branch` section 7 has the
  drain steps.
- **Confirmation tokens share one generated secret.** Services Terraform generates
  `CONFIRMATION-TOKEN-SECRET` (prefixed per feature environment) into the environment's vault, and every
  service, app and admin references it.
- **Azure is the default, not a requirement.** `infrastructure/cli/provider/feature-environment`, which
  every `m` target sources, sets `CLOUD_PROVIDER=azure` only when nothing chose a provider. To run
  without Azure, choose the built-in `local` provider and name a feature environment, because a target
  given none takes it from the branch and on `main` that is production:
  `CLOUD_PROVIDER=local FEATURE_ENVIRONMENT=local m validate-data`. A server or pool started on your
  machine, or a backend app's image run with `docker run`, takes the same two variables in its
  environment; its stores then live in the process, so it needs no Cosmos DB, Service Bus or Key Vault.
