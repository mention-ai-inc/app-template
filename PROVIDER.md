# AWS

This branch is AWS's provider branch: `main`, plus the provider slots `docs/cloud-providers.md`
defines and nothing else. Read that document first. It defines the one rule that keeps this branch
mergeable: everything added here is a file `main` does not have. If something on `main` needs to
behave differently on AWS, add a hook to the slot on `main` and put the behaviour in the slot —
never edit the shared file here.

## Slots

- [x] `infrastructure/terraform/` — modules, plus configurations named `operations`, `services`,
      `web`, `mcp`, and `admin`.
- [x] `control-plane/providers/aws/` — the AWS data plane behind the ports in `control-plane/control_plane/application/ports/`.
- [x] `infrastructure/cli/provider/targets.mk` — every `m` target listed under "Required `m` targets"
      in `docs/cloud-providers.md`.
- [x] `infrastructure/cli/provider/deployment/` — the scripts those targets run.
- [x] `infrastructure/cli/provider/helpers/` — helpers used only by those scripts.
- [x] `infrastructure/cli/provider/envrc` — region, profile or assumed role, and
      `PROVIDER_REQUIRED_PACKAGES`.
- [x] `infrastructure/cli/provider/feature-environment` — `$FEATURE_ENVIRONMENT` to a Terraform
      workspace.
- [x] `infrastructure/cli/provider/declared-deployables` — the keys of the `services` and `apps`
      maps in `infrastructure/terraform/configurations/services/terraform.tfvars`, parsed from the
      file by `helpers/declared_deployables.py` with no Terraform and no AWS call.
- [x] `infrastructure/docker/provider/{services,apps,mcp,admin,backfills}/` — build and push recipes. The
      `Dockerfile`s are portable and stay on `main`.
- [x] `.github/workflows/` — `deployment.yaml`, `create-feature-environment.yaml`,
      `destroy-feature-environment.yaml`, `pull-request-cloud-checks.yaml`.
- [x] `.agents/rules.provider.json`, empty: this cloud adds no rules of its own.
- [x] `.agents/skills/deploy-branch/` and `.agents/skills/investigate-systems/`.
- [x] `docs/bootstrap.md` — an empty AWS account to a first deploy.
- [x] `docs/rename.provider.md` — the AWS ids a renamed product replaces.
- [x] `docs/remove-sample.provider.md` — the AWS sections of `docs/remove-sample.md`.
- [ ] A root ignore file. AWS needs none: images build locally with `docker buildx` against the
      `Dockerfile.dockerignore` beside each `Dockerfile`, and nothing uploads a source context to
      the cloud.

## What is shaped differently here

- **Feature environments are prefixes in one account.** Operations, production and feature share a
  single account; every feature environment is a Terraform workspace whose name prefixes the
  resources it creates, and `""` is production.
- **Pools pull.** SQS has no push delivery, so a pool long-polls its queue and replays the message
  into its own FastAPI app in process. `SQS_EXECUTOR_QUEUES_JSON`, `SQS_LISTENER_QUEUES_JSON` and
  `SQS_TRIGGER_QUEUES_JSON` are how it finds its sources. Every pool task gets all three, and a queue
  binds to a route of its own kind only (`/commands`, `/events`, `/triggers`), so an executor and a
  listener that share a name never poll each other's queues. Listener subscriptions deliver the SNS
  envelope (raw message delivery off): `SnsMessageParser` reads the message id, timestamp and
  attributes from it, and the pool posts the queue's body to the listener as it is.
- **JSON-valued attributes travel as Binary.** SNS treats a String message attribute whose value is a
  JSON object as invalid for filtering and drops the whole message from every filtered subscription
  (`NumberOfNotificationsFilteredOut-InvalidAttributes`). `SnsEventBus` therefore publishes any
  attribute value starting with `{` or `[` (the `actor`) as a Binary attribute, and
  `SnsMessageAttribute.text()` decodes it on receipt. Filter policies only ever match the String
  attributes (`service`, `event`, `model_name`). In the archived events Athena reads, such an
  attribute's `Value` is base64.
- **The change feed takes a hop.** DynamoDB Streams cannot deliver to a queue on their own, so
  `modules/dynamodb-stream-trigger` runs the stream through an EventBridge Pipe into SQS, and the
  pool reads it like any other source.
- **One table, one index.** Every collection shares a single DynamoDB table partitioned by the port's
  partition key, and queries that the key cannot answer go through `gsi1`, keyed on the adapter's
  `_collection` and `_document_id` attributes. `DYNAMODB_COLLECTION_INDEX` names it so the adapter
  never hardcodes the Terraform's choice. TTL is on the `ttl` attribute, which the adapter writes as
  epoch seconds, and the same table holds the claims that de-duplicate named tasks.
  **An existing table's first apply rebuilds `gsi1`.** Tables created while the index was keyed on
  `gsi1pk`/`gsi1sk` get it deleted and created again in place, and every collection read (`query`,
  `count`, `query_ids`, `query_fields`) fails until DynamoDB has backfilled it; schedule that apply
  (see `deploy-branch`, section 7).
- **Delayed tasks are re-sent.** `DelaySeconds` stops at 15 minutes, so the pool driver puts back a
  command that arrives before its scheduled time with the remaining delay.
- **The load balancer owns its target groups.** `modules/application-load-balancer` creates them and
  `modules/ecs-server` is handed an ARN. The other way round deadlocks: ECS refuses a service whose
  target group has no load balancer, and a listener rule derived from the failed module can never
  recover on a retry.
- **Tasks run on Graviton.** Task definitions are ARM64, so every build recipe defaults
  `DOCKER_PLATFORM` to `linux/arm64`. An amd64 image reaches ECR and then fails at pull time.
- **CI holds no secret.** Every workflow exchanges a GitHub OIDC token for the role in
  `modules/github-oidc-role`. That role is also assumable by the engineers group, so the same
  Terraform runs from a laptop. The role trusts the `sub` claim prefix in the operations
  configuration's `github_subject_prefix`, which is exactly what GitHub issues for the repository:
  `repo:<owner>/<repo>` by default, `repo:<owner>@<owner id>/<repo>@<repo id>` for a repository with
  immutable subject claims (every new repository). `m github-subject-prefix` prints it. Only that
  prefix is trusted, so a repository later created under the same name never matches.
- **Engineer permissions are one policy.** IAM caps a group at ten managed policies, so
  `modules/permissions` builds a single customer-managed policy from a list of service actions
  rather than attaching AWS's.
- **Operations is destroyed by its own target.** The `terraform` role every configuration assumes is
  managed by operations (the hand-made one is adopted by an import block), so a plain destroy would
  delete it mid-run and leave the state unwritable. `m destroy-operations` takes the role out of
  state first and lets the operations buckets go with their objects; `run-terraform` refuses to
  destroy operations. The role and the state bucket are deleted by hand, last.
- **The control plane launches raw tasks.** `IJobRunner` is `ecs:RunTask` against the job's task
  definition, not a scheduler, so admin must be told its cluster, subnets and security group, and
  must hold `iam:PassRole` on the two task roles. ECS task ids carry no job name, so the adapter
  composes the `{job}-{task}` execution id the port promises; inside a task, `current_execution()`
  composes the same id from the task metadata endpoint (`ECS_CONTAINER_METADATA_URI_V4`, `TaskARN`
  and `Family`). ECS records no caller on a task (`startedBy` is whatever the caller wrote), so
  `started_by` is always `None` and a backfill run is audited with its operator as claimed
  (`requested_by_attested: false`); only CloudTrail's `RunTask` event attests the caller, minutes
  later, and nothing reads it. `ILogReader` reads the log group the
  `ecs-job` module already creates; `IOperatorAuth` verifies the `x-amzn-oidc-data` header the ALB's
  Clerk OIDC action injects.
- **Apps are services that own nothing.** A backend app under `apps/<name>` is an entry in the
  services configuration's `apps` map, shaped like a `services` entry without triggers. It gets the
  task role `{env}<name>-s`, its queues `{env}<name>-c-<task>`, entries keyed `<name>:<task>` in
  `SQS_EXECUTOR_QUEUES_JSON` and `EXECUTOR_POOLS_JSON`, and its image in `{env}apps`. The deploy
  script recognises an app by `apps/<name>/pyproject.toml`.
- **Every deployable has a KMS signing key.** `IIdentity` signs JWTs with the key aliased after the
  deployable's role, `alias/{env}<name>-s`; see the adapter README for who may sign and verify with
  which key.
- **Generated secrets never enter state.** `{env}CONFIRMATION_TOKEN_SECRET` is written once from an
  ephemeral random password into a write-only `secret_string`, so the services configuration needs
  Terraform 1.11 or later.
- **Two secrets do enter state.** Whoever can read these state files can read the values, so treat
  the state bucket as a secret store:
  - the ElastiCache auth token: the operations configuration generates it with `random_password`
    and writes it to `REDIS_PASSWORD`, so its value is in the operations state;
  - `SENTRY_AUTH_TOKEN`: the web configuration reads it from Secrets Manager (when `enable_sentry`
    is on) and writes it to the Vercel project as a sensitive environment variable, so its value is
    in every web state, production's and each feature environment's.
- **A laptop reads an environment's settings from Terraform.** Subnet, security-group and cluster
  ids exist only once Terraform has created them, so `m environment-settings` prints the services
  and admin configurations' `local_environment` outputs as `export` lines for `m admin` and
  `m validate-data`. It fails when the settings cannot be read (expired credentials, a failed
  `terraform init`, a state without `local_environment`); with `-- --if-created` it prints nothing
  and succeeds only when the environment has no services outputs at all, because it was never
  created.
- **The services map is checked offline.** `modules/deployables` holds the validation of the
  services configuration's `services` and `apps` maps: known component keys only, no triggers on an
  app, every executor on a declared pool, every listener subscribed with an event, a source and a
  declared topic, every trigger on a collection, no name in both maps. The configuration passes
  its maps through it, so a plan refuses a malformed entry, and `m check-cloud-onboarding` runs
  `terraform test` over the committed `terraform.tfvars` and every module's own tests with no AWS
  call. A service or app missing from the maps is `m doctor`'s check, through
  `declared-deployables`.
- **Running without AWS takes `CLOUD_PROVIDER=local`.** The AWS provider is installed in every
  environment, so a process selects it by default and needs an environment's settings to start:
  `DYNAMODB_TABLE_NAME` for every store, and `SQS_EXECUTOR_QUEUES_JSON`, `SQS_LISTENER_QUEUES_JSON`
  and `SQS_TRIGGER_QUEUES_JSON` for a pool. Without them `m validate-data` exits 2 and a pool
  refuses to start. To run against an environment, `eval "$(m environment-settings)"` first. To
  run with no AWS at all, set `CLOUD_PROVIDER=local` and name a feature environment, for a server,
  a pool, an app image or `m validate-data`:
  `CLOUD_PROVIDER=local FEATURE_ENVIRONMENT=local m validate-data -- --organization-id org_x`, and
  `docker run -e CLOUD_PROVIDER=local -e FEATURE_ENVIRONMENT=local <image> run-pool-executors`.
  Nothing on this branch sets `CLOUD_PROVIDER`, so an explicit value always wins.
- **Schema validation reads production from a pull request.** The `validate-schemas` job in
  `pull-request-cloud-checks.yaml` runs the pull request's own code with the `terraform` role, which
  can read (and write) production data. It runs only for branches of this repository, never for
  forks, so anyone who can push a branch can run code with those credentials. It passes with a
  warning only when production has not been created yet; settings it cannot read fail it, and so do
  documents that do not parse, with a comment on the pull request giving counts and document ids.
  To require an approval first, create a GitHub environment (for example `production-data`) with
  required reviewers, add `environment: production-data` to the job, and give it a role of its own:
  a `github-oidc-role` instance whose `subject_patterns` is `["environment:production-data"]`, with
  read-only DynamoDB, S3 and KMS actions and read access to the Terraform state bucket, its ARN
  stored as that environment's
  `TERRAFORM_ROLE_ARN` variable. A job outside the environment then cannot assume it.
