# Backend languages and cloud providers

This template ships one base branch and two axes of additions. `main` holds everything that depends
on neither a backend language nor a cloud; a `lang/*` branch adds the product backend in one
language; a `cloud/*` branch adds one cloud's infrastructure; and a leaf `<language>/<cloud>` is the
merge of `main` and one branch from each axis. Products are generated from leaves only.

```
main                               the base: apps, control plane, admin, m CLI, checks, product docs
 ├── lang/python                   main + the Python backend (library, services, backfills)
 ├── cloud/gcp                     main + GCP provider slots
 ├── cloud/aws                     main + AWS provider slots
 ├── cloud/azure                   main + Azure provider slots
 ├── python/gcp                    main + lang/python + cloud/gcp
 ├── python/aws                    main + lang/python + cloud/aws
 └── python/azure                  main + lang/python + cloud/azure
```

Python is the only backend language today; a TypeScript backend (`lang/ts`, leaves `ts/<cloud>`)
is the second one planned. The `m` CLI, `internal/admin` and `control-plane` are Python on every branch
because they are tooling and operations, not product: a product developer on a non-Python leaf
never edits them.

To start a product, follow `docs/getting-started.md` and generate an independent `main` from a
leaf. The branch rules below apply only to this template, not to a generated product with a root
`project.json`.

## The invariant

1. **Every non-`main` branch differs from `main` by additions only.** A branch never edits a file
   `main` also has.
2. **`lang/*` and `cloud/*` add disjoint file sets**, so merging one of each into a leaf never
   conflicts.
3. **A leaf differs from the union of its parents by additions only**, and the only files a leaf
   may add are the ones that are both language- and cloud-specific. Today that is the TypeScript
   provider package (`library/providers/<cloud>/` on a `ts/<cloud>` leaf); Python leaves add
   nothing.
4. **Base owns every slot directory and its `README.md`.** A branch that needs different behaviour
   from a base file never edits it; it adds a hook on `main` that reads from a slot, and puts the
   behaviour in the slot.

Rule 1 is what keeps `git merge main` conflict-free forever. The moment both sides edit the same
file, every future sync conflicts on it and the branches drift apart for good.

Rule 4 is how `main` stays independently testable. Every base script that needs the backend or the
cloud looks for its hook and does nothing when the hook is absent, so `m run-checks`,
`m run-tests-backend`, `m check-api-contract`, `m run-web`, `m run-mobile` and the parity and PRD
targets all pass on `main` with nothing installed.

### Ownership

What each branch may add is checked, not just documented:

| Branch | May add |
| --- | --- |
| `lang/<l>` | `library/`, `services/`, `backfills/`, `infrastructure/cli/language/`, `infrastructure/docker/services/`, `infrastructure/docker/apps/`, `infrastructure/docker/backfills/`, `.agents/rules.language.json`, rules under `.agents/rules/`, `.agents/skills/<skill>/LANGUAGE.md`, `docs/*.language.md`, and the generated `.claude/` and `.cursor/` mirrors of its guidance. |
| `cloud/<c>` | `infrastructure/terraform/`, `infrastructure/cli/provider/`, `infrastructure/docker/provider/`, `control-plane/providers/`, `.github/workflows/`, `.agents/rules.provider.json`, rules and skills under `.agents/`, anything under `docs/`, a root `PROVIDER.md`, a root ignore file, and the mirrors. |
| `<l>/<c>` | Nothing, except the language-and-cloud-specific package named in rule 3. |

Taking a file off `main` and onto a branch is the deletion-in-shared-ancestry sequence that
`docs/ports-and-adapters.md` section 6 records: commit A on `main` with the file present and
everything green, commit B on `main` deleting it, then `git checkout A -- <path>` on the branch.
The deletion is then in shared ancestry and every later merge of `main` is clean.

## Merge direction

`main` merges into `lang/*` and `cloud/*`; `main` and both parents merge into each leaf. Nothing
merges back.

```
m sync-branches
m check-branches
m check-branches -- --strict
```

`m sync-branches` merges `main` into every `lang/*` and `cloud/*` branch, then `main`, `lang/<l>`
and `cloud/<c>` into every leaf, checking the invariant after each merge. It refuses to run on a
dirty tree, a detached `HEAD`, or a generated product, and needs every branch of the topology to
exist locally. A conflict aborts that merge and stops the run; a merge that leaves a branch in
violation stops the run with the finding, leaving the merge in place because merging `main` is
always legitimate. It finishes on the branch it started from and prints one row per branch: how
many files the branch adds, what the sync did, and the result.

`m check-branches` runs the same checks without merging: every slot README exists on `main`; each
branch is additive-only against its merge base with `main` and adds nothing `main` has since gained;
each branch adds only what its axis owns; `lang/*` and `cloud/*` are pairwise disjoint; each leaf
adds exactly the union of its parents plus its leaf-only package; and each leaf's
`infrastructure/cli/language/project.json`, `infrastructure/cli/provider/project.json` and single
`control-plane/providers/<c>/pyproject.toml` name the language and cloud its branch name says.
`-- --strict` also requires every branch to contain the tip of `main` (and every leaf the tips of
its parents), which is what a release build needs. `-- --as <branch>` checks `HEAD` as if it were
that branch's tip, which is how `template-checks.yaml` checks a pull request before it merges. A
leaf receives its parents' changes only from the sync after a merge, so with `--as` a file that a
parent has added or deleted since the leaf last merged it is not a finding, whether the change is the
pull request's own or an earlier merge still waiting for `m sync-branches`. Because the leaves do not
hold the pull request's manifests yet, `--as` also checks those manifests on the language or cloud
branch `HEAD` stands in for. Without `--as`, every unsynced file is still reported.

Work that belongs to every language and every cloud is committed on `main` and merged outward.
Work that belongs to one language or one cloud is committed on that branch and stays there. If you
find yourself wanting to merge a branch into `main`, what you actually have is base work committed
in the wrong place: move it.

## The language slots

Base owns each slot's directory and its `README.md`; the README states the contract. Everything
else under a slot comes from the language branch.

| Slot | Language branch provides |
| --- | --- |
| `library/` | The product kernel in that language: cross-service commands and events, shared building blocks, shared infrastructure, on top of `control-plane`. `library/providers/` inside it is the slot for TypeScript provider packages on `ts/<cloud>` leaves. |
| `services/<name>/` | One deployable service per directory, `notes` being the sample. Each puts `run-server-rest`, `run-pool-<type>s` (`executors`, `listeners`, `triggers`) and `run-job-<name>` on `PATH` in its image. |
| `backfills/` | The schema-change migrations and the `backfill` executable (`list --json`, `run <name> [--apply] [--organization-id <id>]`) that admin's backfill job runs. |
| `infrastructure/docker/services/Dockerfile`, `infrastructure/docker/backfills/Dockerfile` | The image recipes, each with its sibling `Dockerfile.dockerignore`. Build-arg `SERVICE` and the executables above are the contract the cloud branches build and deploy against. |
| `infrastructure/docker/apps/Dockerfile` | The image recipe for a backend app a product adds at `apps/<name>`, with its sibling `Dockerfile.dockerignore`; build-arg `APP` names the directory. The template ships no backend app; `apps/web`, `apps/mobile` and `apps/mcp` are base files. |
| `infrastructure/cli/language/` | `project.json` (`{"language": "<l>"}`), `targets.mk`, `envrc`, `init`, `create-virtual-environment`, `run-checks`, `run-tests-backend`, `generate-openapi`, `service-components`, `validate-data`, `helpers/`, and for Python `pyright.json`. Each is a hook a base script calls when present. |
| `.agents/rules.language.json` and the rules it names | Language-specific agent rules, including a `<rule>-python` companion for each mixed rule whose prose on `main` is language-neutral. `m sync-agent-parity` merges this manifest with `.agents/rules.json`; a rule named by two manifests is an error. |
| `.agents/skills/<skill>/LANGUAGE.md` | The language-specific supplement a skill reads first when it exists. |
| `docs/add-service.language.md`, `docs/remove-sample.language.md` | The language-specific sections of `docs/add-service.md` and `docs/remove-sample.md`. |

What `main` keeps of the backend, because it is the same for every language: `control-plane/`,
the Python kernel of ports, domain primitives, audit model, API scaffolding, provider registry and
`local` provider that `admin`, every provider and every backend build on; the golden stored-document
fixtures under `control-plane/tests/fixtures/documents/` that every kernel must emit and parse; and
the API contract described below.

## The cloud slots

| Slot | Cloud branch provides |
| --- | --- |
| `control-plane/providers/<cloud>/` | The provider package: one distribution exporting an `ICloudProvider` under the `acme.cloud_provider` entry point group, plus its conformance tests. The cloud's SDKs are its dependencies, never `control-plane`'s. |
| `infrastructure/terraform/` | All modules and configurations. Configuration names are the contract: `operations`, `services`, `web`, `mcp`, `admin`. |
| `infrastructure/cli/provider/targets.mk` | The deployment `m` targets, included by `infrastructure/cli/Makefile`. |
| `infrastructure/cli/provider/deployment/` | The scripts those targets run. |
| `infrastructure/cli/provider/helpers/` | Provider-specific helpers used only by those scripts. |
| `infrastructure/cli/provider/envrc` | Credentials, SDK on `PATH`, and any `PROVIDER_REQUIRED_PACKAGES`. Sourced by `.envrc`. |
| `infrastructure/cli/provider/feature-environment` | Maps `$FEATURE_ENVIRONMENT` onto a provider account or project. Sourced by `infrastructure/cli/_helpers/set-feature-environment`. |
| `infrastructure/cli/provider/declared-deployables` | Prints the name of every service and backend app the cloud's Terraform declares for deployment (the `services` and `apps` maps of the services configuration), one per line, read from the committed configuration without calling the cloud. `m doctor` blocks on a service or backend app it does not name, and on a name with no such directory. |
| `infrastructure/cli/provider/project.json` | `{"cloud": "<c>", ...}`: nonsecret field mappings and read-only onboarding checks. |
| `infrastructure/cli/provider/pyright.json` | A partial pyright configuration for the provider package, merged like the language one. |
| `infrastructure/docker/provider/<component>/` | The build-and-push recipe for `services`, `apps`, `mcp`, `admin`, and `backfills`. The `Dockerfile`s themselves are language or base files and stay out of it. |
| `.github/workflows/` | `deployment.yaml`, `create-feature-environment.yaml`, `destroy-feature-environment.yaml`, `pull-request-cloud-checks.yaml`. Base owns `pull-request-checks.yaml`, `mobile-deployment.yaml`, `mobile-version.yaml`, `template-checks.yaml` and `template-release.yaml`; the last two run only in this template (`template-checks.yaml` runs the launcher tests, the snapshot exports and `m check-branches` on every pull request) and are left out of generated products. The identity that deploys accepts runs from `main` only. A job of an open pull request uses it nowhere: the backend tests take no cloud credentials, and `validate-schemas` reads demo with a read-only identity of its own, whose repository variables start with `PULL_REQUEST_`; while they are unset it passes with a warning. Every action is pinned to a commit with its version after it (`infrastructure/cli/tests/test_workflows.py`). `deployment.yaml` plans with `m deployment-settings`, whose `services` output is the space-separated names to deploy (empty when there are none): every service (a directory under `services/` holding a file git tracks or would track, `services/README.md`) and every backend app, a directory under `apps/` with a `pyproject.toml`. A name that is both is refused. The workflow offers a `services` text input that takes those names on a manual run, refuses any other name, and runs `m deploy-<name>` for each, so the cloud's `targets.mk` defines `deploy-<app>` for a backend app as it does `deploy-<service>`. |
| `.agents/rules.provider.json` and the rules it names | Provider-specific agent rules (`firestore-indexes.md` on Google Cloud), merged by `m sync-agent-parity` like the language manifest. |
| `.agents/skills/` | `deploy-branch/` and `investigate-systems/`. Skills are discovered by directory, so no manifest edit is needed. |
| `docs/bootstrap.md` | Taking an empty account to a first deploy. |
| `docs/rename.provider.md` | The account, project or subscription ids this cloud names, and where they live. |
| `docs/remove-sample.provider.md` | The cloud's sections of `docs/remove-sample.md`, under its section numbers: 3, every place the cloud's Terraform, onboarding targets and helpers name `notes`; 4, the provider tests that use `notes` as their service; 7, the stored collections or tables the sample leaves behind. |
| `PROVIDER.md` | The branch's own checklist of what it adds and what is shaped differently. |
| Root ignore file | `.gcloudignore` or the provider's equivalent, when a build uploads a source context. |

### Required `m` targets

A cloud branch's `targets.mk` must define every target `AGENTS.md` and the `deploy-branch` skill
name, because the rest of the repository and the agent guidance assume they exist:

`deploy-<service>`, `deploy-<app>` (a backend app under `apps/`), `deploy-admin`, `deploy-changes`, `deploy-web`, `deploy-mcp`,
`terraform-operations`, `terraform-services`, `terraform-mcp`, `terraform-admin`,
`create-feature-environment`, `destroy-feature-environment`, `clear-feature-environment`,
`list-feature-environments`, `ensure-feature-environment`, `build-service-<service>`, `build-admin`,
`build-backfills`, `list-cache-keys`, `terraform-plan-*`, `format-terraform`, and
`check-cloud-onboarding`.

On `main` these targets do not exist, and neither do the language ones (`test-library`,
`test-service-<name>`, `test-backfills`, `create-venv-<package>`). A leaf has both.

## Composing the hooks

Some base files cannot take additions by directory, so they compose from the slots instead:

| Base file | How the slots reach it |
| --- | --- |
| `infrastructure/cli/Makefile` | `-include`s `infrastructure/cli/provider/targets.mk` and `infrastructure/cli/language/targets.mk`. |
| `.envrc` | Sources `infrastructure/cli/provider/envrc` and `infrastructure/cli/language/envrc` when present; each appends to its `*_REQUIRED_PACKAGES` list. |
| `pyproject.toml` ruff | `src` globs already name `library`, `services/*`, `backfills` and `control-plane/providers/*`; a glob with nothing behind it is inert. |
| `pyproject.toml` pyright | `infrastructure/cli/_helpers/pyright_config.py` merges the root `[tool.pyright]` with the slots' `pyright.json` into the git-ignored `/pyrightconfig.json`; `m init` and the check scripts run it. |
| `pnpm-workspace.yaml`, `.npmrc` | The workspace globs name the backend directories; pnpm ignores a glob with no `package.json`, and `shared-workspace-lockfile=false` keeps every package's lockfile beside it. |
| `.gitignore`, `.dockerignore`, `osv-scanner.toml` | Nested beside the files they govern instead of edited at the root: per-Dockerfile `Dockerfile.dockerignore`, per-lockfile `osv-scanner.toml`. |
| `.agents/rules.json` | `rules.language.json` and `rules.provider.json` are merged in; overlap is an error. |
| `.agents/skills/*/SKILL.md` | Reads `LANGUAGE.md` beside it first, when it exists. |
| `docs/add-service.md`, `docs/remove-sample.md` | Their language-specific sections point at `docs/<doc>.language.md`, and `docs/remove-sample.md`'s cloud-specific ones at `docs/remove-sample.provider.md`. |

Adding a service still needs one `main` edit: the `Service` enum in
`control-plane/control_plane/domain/value_objects/common.py` (`docs/add-service.md` section 2).

## The API contract

`packages/acme-api/openapi.json` is the canonical API contract, `packages/acme-api/src/api.d.ts`
is the client compiled from it, and `packages/acme-tools/manifest.json` lists the routes an agent
may call as tools. All three are base files, committed on `main`, because every surface and every
backend language builds against the same contract. The generator that produces the contract lives
in the language slot (`infrastructure/cli/language/generate-openapi`), so `main` cannot regenerate
it on its own.

`m compile-api` runs the slot generator once when it is installed and feeds its raw output to two
helpers: `infrastructure/cli/_helpers/canonicalize_openapi.py` writes `openapi.json`, and
`infrastructure/cli/_helpers/generate_tool_manifest.py` writes `manifest.json`. The manifest is
read from the raw output because canonicalizing drops the field descriptions a tool's input schema
needs. With or without a language installed it then compiles `api.d.ts` from `openapi.json`;
without one it keeps the committed `openapi.json` and `manifest.json`. `m check-api-contract`
compiles all three into a temporary directory (`API_CONTRACT_OUTPUT`) and fails on any difference:
on `main` it proves `api.d.ts` matches `openapi.json`, and on a language branch or leaf it also
proves the backend matches the contract and the manifest. `pull-request-checks.yaml` runs it on
every pull request.

A route becomes a tool by declaring it: `openapi_extra=tool(name=..., description=...,
who_may_call=(...), asks_first=...)` from `control_plane.presentation.tools` puts an `x-tool`
object on the operation, and `withheld_words()` merged into the same mapping adds
`x-withheld-words`. The next `m compile-api` writes one manifest entry for it: the tool fields,
`withheld_words`, the service named by its `/rest/<service>/` path, its method and path, and one
input schema built from its path and query parameters and its JSON body with every `$ref` inlined,
with `path_params`, `query_params` and `body_fields` saying where each input goes. The generator
refuses a duplicate tool name, a malformed `x-tool`, a header or cookie parameter, a non-JSON body
and a schema that refers to itself. `@packages/acme-tools` validates the manifest when it loads
and gives its readers `tools()`, `toolsFor(role)`, `findTool(name)`, `buildRequest(tool, input)`,
`refusal(text)` and `isPreview(data)`.

The MCP server (`apps/mcp`) has no tools of its own: it lists `toolsFor(role)` with each entry's
input schema, the role read from the token's `org_role` claim (`org:admin` is `admin`, anything else
`member`). A call to a tool the role may not call is refused without reaching the API. Otherwise
`buildRequest` makes the request, sent with the caller's bearer token and, on anything but a GET, a
fresh `Idempotency-Key`. A refusal comes back as the route's `detail`. An `asks_first` route's first
answer is a preview and a confirmation token; the server returns the preview and tells the agent to
call again with the same input and that token as `confirmation`. A web or mobile surface that calls
a tool uses `createToolCaller` from `@packages/acme-api-client`, which reads the same manifest and
sends the `Idempotency-Key` its caller gives.

To change the contract in this template:

1. Change the routes on the language branch (`lang/python`) and commit there.
2. Check out a leaf of that language (`python/gcp`), run `m init` and `m compile-api`.
3. Copy the regenerated `packages/acme-api/openapi.json`, `packages/acme-api/src/api.d.ts` and
   `packages/acme-tools/manifest.json` to `main` and commit them there; discard the leaf's
   working-tree copy.
4. Run `m sync-branches`.

In a generated product `main` carries the backend, so `m compile-api` just regenerates the three
files in place and the product's pull-request checks keep them honest.

## Standalone releases

Standalone launcher releases are built on `main` after `m sync-branches`, and
`m check-branches -- --strict` is the gate: every branch must contain the release commit and differ
from it by additions only. `m test-template-launcher` tests the package and
`m build-template-release` produces the wheel, source distribution, and one pinned archive per leaf.
See `docs/template-releases.md`. That page and the shared `.github/workflows/template-release.yaml`
and `.github/workflows/template-checks.yaml` are maintainer material and are left out of generated
products, so a product's pull-request checks never run the launcher's tests; `tools/mention-template` ships into
them because `m configure-project`, `m doctor`, `m project-settings` and `m deployment-settings` run
from it.

## The ports

`control-plane/control_plane/application/ports/` states everything the base needs from a cloud,
and nothing more. Each port is a `typing.Protocol`; each cloud branch ships one package that
satisfies all of them. `main` itself is satisfied by the built-in `local` provider under
`control-plane/control_plane/providers/local/`, which is what keeps the ports honest — a port no
second implementation can meet is a port that has leaked its first cloud's semantics. The
conformance suite under `control-plane/tests/application/ports/conformance/` holds every provider
to the same contract and is the definition of done for a new cloud.

| Port | local | GCP | AWS | Azure |
| --- | --- | --- | --- | --- |
| `IDocumentStore` | SQLite table | Firestore | DynamoDB | Cosmos DB NoSQL |
| `ITransaction` | `LocalTransaction` | Firestore transaction | `TransactWriteItems` | transactional batch |
| `IDocumentChangeFeed` | request body | Eventarc trigger | Streams via EventBridge Pipes | change feed with leases |
| `IEventBus` | SQLite table | Pub/Sub topic | SNS topic to SQS | Service Bus topic |
| `ITaskQueue` | SQLite table | Cloud Tasks | SQS queue | Service Bus queue |
| `IBlobStore` | SQLite table | Cloud Storage | S3 | Blob Storage |
| `ISecretStore` | environment | Secret Manager | Secrets Manager | Key Vault secrets |
| `IIdentity` | RSA key per identity in SQLite | IAM `signJwt` | KMS asymmetric sign | Key Vault keys |
| `IRuntimeContext` | environment | project metadata | STS caller identity | subscription settings |
| `IPoolDriver` | `LocalPoolDriver` when state is shared | none | `SqsPoolDriver` | `AzurePoolDriver` |
| `IJobRunner` | in-process task | Cloud Run job | ECS `RunTask` | Container Apps job |
| `ILogReader` | captured log records | Cloud Logging | CloudWatch Logs | Log Analytics |
| `IOperatorAuth` | a header | IAP assertion | ALB OIDC data | built-in auth principal |

`IAsyncCache` is the exception that proves the shape: Redis is portable, so `main` owns the only
implementation and a cloud branch supplies nothing but `REDIS_HOST`, `REDIS_PORT`, and `REDIS_TLS`.

`IPoolDriver` is where the clouds differ most. GCP pushes work over HTTP — Pub/Sub and Cloud Tasks
both deliver into Cloud Run — so a pool is an ordinary server and the port returns `None`. AWS and
Azure have no push delivery, so their drivers long-poll the queue and dispatch into the application's
own routes. The local provider does the same from its SQLite file when `LOCAL_STATE_PATH` names one,
and returns `None` without it. Everything above `run_pool()` is unaware of which it got.

The ports are the same for every backend language. A Python backend calls them through
`control-plane` directly; a TypeScript backend reimplements the same protocols and holds its
providers to the same conformance suite, which is why the port surface is kept this narrow.

The Terraform estates line up the same way, though nothing in the base depends on them:

| | GCP | AWS | Azure |
| --- | --- | --- | --- |
| Compute | Cloud Run | ECS Fargate | Container Apps |
| Registry | Artifact Registry | ECR | ACR |
| Edge | Load balancer, Certificate Manager, Cloud Armor | ALB, ACM, WAFv2 | Front Door |
| DNS | Cloud DNS | Route 53 | Azure DNS |
| Network | Shared VPC, Cloud NAT | VPC, NAT gateway, endpoints | Container App environment |
| CI identity | Workload identity federation | IAM OIDC role | Entra federated credentials |
| Observability | Logging sink, Monitoring, BigQuery | CloudWatch alarms, Glue | Log Analytics, Monitor |

The web app deploys to Vercel from every branch.

## Choosing a provider

`control-plane/control_plane/providers/registry.py` resolves the provider once per process from the
`acme.cloud_provider` entry point group. No distribution installed means `local`. Exactly one means
that one, with no configuration. More than one is an error rather than a guess, and `CLOUD_PROVIDER`
says which to use — set it in CI, where a branch may install a second provider to test against.

`CLOUD_PROVIDER=local` selects the built-in `local` provider, whose stores live in one SQLite
database, over an installed one. `LOCAL_STATE_PATH` names that database's file, which every process
given the same path shares and which survives a restart; without it each process keeps its own in
memory. It is how to run without a cloud: `m validate-data`, a backend app's image, or a server on
your machine. Name an environment at the same time:
`CLOUD_PROVIDER=local FEATURE_ENVIRONMENT=local m validate-data`. Without
`LOCAL_STATE_PATH`, `m validate-data` against the local provider reads an empty store, so it proves
the hook and the schemas load, not that stored data parses.

A server and its pools run together that way as one process each, the entry points they have when
deployed, with the same `LOCAL_STATE_PATH` and `FEATURE_ENVIRONMENT`, and `SERVICE` and
`COMPONENT_TYPE` set for each as a deployment sets them. `PORT` is the port a server binds, 8080
without it, `GUNICORN_HOST` the address it binds, every interface (`0.0.0.0`) when it is unset or
empty, and `GUNICORN_ERROR_LOG` is where gunicorn writes its errors (`-` for stderr), which are
discarded without it. The cache is still a real Redis.

Finished deliveries, messages and tasks are kept, so the state file only grows. To reset it, stop
every process that uses it and delete it together with its `-wal` and `-shm` files.

`m run-local` sets all of this and starts everything (`docs/getting-started.md`, Run the whole app on
one machine). A server started by hand on macOS also needs `OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES`:
without it a gunicorn worker aborts on its first network call.

Every `m` target that touches an environment resolves it in
`infrastructure/cli/_helpers/set-feature-environment`, and either gets a valid name or stops:

- `FEATURE_ENVIRONMENT` is used when it is set, with dashes dropped. Unset or empty, the branch name
  is used the same way, so `issue-12` gives `issue12`.
- A name is lowercase letters and digits, starting with a letter. Anything else is refused, as are
  `main`, `default` and a branch named `production`: `main`, `claude/x` and a detached `HEAD` name no
  environment.
- `FEATURE_ENVIRONMENT=production` is the only way to name production. Scripts then see
  `FEATURE_ENVIRONMENT` empty, which is what production is inside scripts, containers and Terraform.
- `RESOLVED_ENVIRONMENT` carries the result to a script that sources the helper again, which could
  not otherwise tell production from a missing name. Set `FEATURE_ENVIRONMENT`, never this: `m` drops
  an inherited value, so a script that calls `m` names the environment again.

A cloud branch therefore needs no `CLOUD_PROVIDER` anywhere in its estate: installing its own
provider package is the whole of the configuration. Every environment that installs Python loops
over `control-plane/providers/*/pyproject.toml` and installs what it finds, which is nothing on
`main` and exactly one provider on a cloud branch or leaf.

Local environments install `control-plane`, `library` and the providers as editable path
dependencies, so an edit to their sources is live in every dependant's `.venv` with no sync step;
the images stub them, run `uv sync --frozen --no-editable`, and copy the real sources into
`site-packages` afterwards so the dependency layer stays cached.

## The control plane

`admin` runs the same three ports on every cloud: it starts a job, polls the execution, reads the
execution's logs, and identifies the operator whichever gate fronts it.

That gate is the one place the clouds cannot be made to look alike, so the port absorbs it. Each
cloud terminates the login at the edge and hands the application a header — IAP's signed assertion,
the load balancer's `x-amzn-oidc-data`, the container app's `X-MS-CLIENT-PRINCIPAL` — and the
adapter's whole job is to turn that header into an `Operator`. The staff allowlist and the audit
actor stay on `main`, because they are the same everywhere.

The deployed API is for people. No cloud's gate admits a machine, so `m admin` does not call it: the
CLI resolves the same ports and launches the job itself, with the operator's own cloud credentials.
That is why `IOperatorAuth` also answers `caller_identity()`: the CLI hands it to a backfill job as
the identity that asked for the run.

A backfill job audits its own run, so no run escapes the audit trail and an operator needs no data
role. `IJobRunner.current_execution()` tells code inside a job which execution it is, and
`JobExecution.started_by` is whom the cloud attests started it: Cloud Run's `creator` on GCP, ARM's
`systemData.createdBy` on Azure when present, and nothing on AWS, where ECS records no caller. Where
the cloud attests nothing, the identity the launcher passed is recorded as claimed.

`admin` depends on `control-plane` alone and never imports a service or the language kernel. Its
backfill commands launch the language slot's `backfills` image and read the catalogue out of the
job's logs, so the same admin serves a Python backend and a TypeScript one.
