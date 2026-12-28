---
name: deploy-branch
description: Ship the current branch end to end - commit, push, open a PR that records the production deploy plan, wait for checks, squash merge, watch the demo deploy, then run the branch's backfills and dispatch the production deployment.
---

# Deploying a branch

Drives a branch from working tree to demo, then straight on to production. The PR body
is the durable record of the production plan, so a later session can resume at "Production" with
nothing but the PR number.

**This skill needs a session on the user's computer.** A cloud session (`CLAUDE_CODE_REMOTE` is
`true`) has no cloud provider credentials, and `gh pr` fails there, so it can neither run the
backfills nor merge as described below. There, commit, push and open the pull request with the
built-in GitHub tools or `gh api`, with the production plan in its body (section 2), and stop. Tell
the user to run this skill from their computer to finish.

Deploys run through GitHub Actions; **backfills do not** — there is no Backfill workflow, and on Azure
`m admin` starts them as Container Apps job executions against the deployed `backfills` image
(section 7). `gh` is required — no MCP tool can dispatch a workflow. Preflight `gh auth status`; the
token needs the `repo` scope, which covers both dispatching workflows and reading runs. If it is invalid, stop and ask the user to run
`gh auth login -h github.com` (suggest they type `! gh auth login -h github.com`). Do not attempt to
work around a bad token.

You also need an Azure sign-in that can apply Terraform. `az account show` proves it;
`infrastructure/cli/provider/envrc` sets the subscription and tenant. Everything CI does is Entra
federated credentials through `azure/login@v2` — there are no client secrets anywhere, and you should
never create one. Deploys sign in as the `Acme GitHub Actions CI` identity, scoped to the production and
feature resource groups; operations Terraform signs in as the `Acme Terraform` identity, Owner on the
subscription, only in the Deployment workflow's `operations` job, which the `operations` GitHub
environment limits to `main` and, where the repository's plan offers required reviewers, holds for one.

Production needs no separate go-ahead: invoking this skill is the approval, and the run continues
through section 7 without stopping to ask. Stop only when something earlier failed or when the plan
itself is uncertain (an ordering the diff does not settle, a `terraform_operations` apply).

**Worktrees.** Use the checked-in `./infrastructure/cli/_bin/m` from the checkout being tested.
Initialize missing environments with the repository CLI. Image builds use that checkout's working
tree; verify its revision before any authorized deployment.

Before merging, inspect `deployment.auto_demo` in project.json. It defaults to true; false pauses
merge-triggered demo deployment before cloud authentication. Respect a paused environment: do not
silently override it. An explicitly requested manual demo run uses the Deployment workflow's
`environment=demo` input. Manual dispatch defaults to production when the environment is omitted.
A partial manual demo run does not advance the full demo deployment baseline.

## 1. Preflight and commit

- Confirm the branch is not `main` and `git status` is understood. Show the user the diff summary
  (`git diff --stat origin/main...HEAD` plus uncommitted work) before committing anything.
- If it touched `AGENTS.md`, `CLAUDE.md`, `.agents/`, `.claude/`, or `.cursor/`, run
  `m sync-agent-parity` then `m check-agent-parity`.
- Run `m run-code-formatting`, then the narrowest validator from `AGENTS.md` (`m run-checks-frontend`,
  `m run-checks-backend`, or `m run-checks`). CI runs the full suite; catching it locally saves a
  round trip. If the user says skip, skip.
- Commit remaining changes in one commit with a message describing the whole branch's intent.

## 2. Build the deploy plan (before opening the PR)

Derive it from `git diff --name-only origin/main...HEAD`:

| Changed path | Consequence |
| --- | --- |
| `services/<name>/**` | that service deploys |
| `apps/<name>/**` with a `pyproject.toml` | that backend app deploys; demo deploys it on merge, and production names it in the `services` input beside the services |
| `library/**`, `control-plane/**` | **every** service and backend app deploys (after the merge `m deploy-changes` does this on demo; in production name every one in the `services` input) |
| `control-plane/providers/azure/**` | the same — the image installs every provider distribution it finds |
| `apps/web/**` | `web` |
| `apps/mcp/**` | `mcp` (also gates the MCP terraform step) |
| `apps/mobile/**` | separate `mobile-deployment.yaml` dispatch — `deployment.yaml` does not cover mobile |
| `infrastructure/terraform/configurations/operations/**` | `terraform_operations` |
| `backfills/backfills/migrations/<new file>` | a backfill; its name is the `Backfill(name=...)` in the module |

Read the backfill names out of the migration modules themselves, and cross-check them against
`m admin -- backfill list` once admin is deployed (see section 7).

Then decide **order**, which is branch-specific and is the part worth thinking hardest about:

- A schema change whose documents are not yet migrated breaks reads the moment the new code is live,
  so its backfill normally runs **before** the services deploy. It cannot run before the *merge*,
  though: the production `backfills` image is built from `main` only (section 7), so the sequence for a
  required-field change is merge → deploy admin → backfill → deploy the services that read the field.
- **Unless the deployed code rewrites those documents.** A save writes the whole document, so code
  that does not yet know the new field strips it straight back out, and the backfill never converges.
  Ask which collections the running services write on a schedule or in a pipeline (a summary
  sweep, a purge job) as opposed to only on a user action (a note a person edits). For the former,
  deploy first and backfill immediately after, accepting that unmigrated documents fail to load in
  between; say plainly how long that window is and get the user to agree to it.
- The reverse happens too: a backfill that emits events, or one whose job image needs new code, needs
  its service deployed **first**. When a backfill re-fires domain events, the consumers must already
  be on the new code.
- If two surfaces have a contract between them (web calling a service endpoint that gained a required
  body, for example), the tolerant side goes first.

If the ordering is not obvious from the diff, ask the user rather than guessing.

## 3. Push and open the PR

Push the branch, then open a PR whose body ends with this block, filled in. It is the resume
contract — keep the headings verbatim.

```markdown
## Production deployment

Backfills (in order, run with `m admin -- backfill run` by someone whose role can start `admin-j-backfill`):

1. `<backfill-name>` — <one line: what it migrates, and any `--organization-id` narrowing>

Deploy (GitHub Actions → Deployment, workflow_dispatch, ref `main`):

- [ ] services: <space-separated service and backend app names>
- [ ] web
- [ ] mcp
- [ ] admin
- [ ] terraform_operations

Order: <e.g. "backfill `foo` (apply) → deploy notes + web", or "deploy web → backfill `foo` → deploy notes">

Mobile: <"not affected" or "dispatch Mobile Deployment, profile=production, platform=ios">
```

Tick only the boxes the diff requires — they are exactly the `workflow_dispatch` inputs in
`deployment.yaml`, so check that file rather than trusting this list. `services` is a text input
naming the services and backend apps to deploy; every other input is a checkbox. Tick `admin` whenever the
branch adds a backfill: the admin deploy ships the `backfills` image that carries the migration. Omit backfill
entries entirely if there are none — say "None" so a later reader knows it was considered, not
forgotten.

## 4. Wait for checks

`gh pr checks <number> --watch --fail-fast`.

The checks that report are `run-checks`, `vulnerability-scan`, one `launcher` per operating system
and Python version in its matrix, `run-backend-tests`, `validate-schemas`
and `Mobile Version`; read the list from `gh pr checks` rather than counting. `Mobile Version`
reports as `skipping` unless the PR carries `mobile`; a skip is a pass. The org-level workflows (Dependency Graph,
Security Risk Assessment, Dependabot) do not report as PR checks. A `deploy` check appears only
after merge; that is the demo deploy from section 6, not something to wait on here.

**`validate-schemas` validates *demo's* data against this branch's schemas** with `m validate-data`,
as the read-only pull request identity; it passes without doing
anything when no language slot installs a validator, and warns and passes while `PULL_REQUEST_CLIENT_ID`
is unset or demo is not created yet. It runs only for branches of this repository. A branch that adds
a required field will fail it until demo's backfill has run — that is the check working, not
a flake. Read the PR comment it posts: it counts the errors per service and lists the offending
document ids, which is how you tell this from an ordinary failure; each field error is in the job
log. A failure with no comment means demo exists but could not be read: credentials or
settings, not data.

**Nothing in a pull request reads production.** For a branch that changes a stored document, run
`m validate-data` against production by hand before its production deploy (`docs/bootstrap.md`, section 8).

**This one is expected to stay red through the merge, and that is correct.** The backfill needs the
migration in the `backfills` image, which builds from `main` only, so it cannot run before the
merge. `main` carries no branch protection, so `gh pr merge --squash` goes through with that single
check red. Invoking this skill is the go-ahead for that too: say so explicitly to the user and
record the reasoning in the PR body, then merge. Every other check must be green first.

For other failures: report the failing job with its log excerpt, fix if the fix is clearly in scope,
push, and re-watch. Do not merge red for any other reason.

Two failures worth recognising because they are cheap to fix and easy to misread:

- `run-checks` failing on `packages/acme-api/src/api.d.ts` being out of date means `m compile-api`
  was not run. Regenerating may also produce unrelated churn (a pydantic/FastAPI upgrade can collapse
  a `Foo-Input`/`Foo-Output` schema split into one `Foo`); check whether `origin/main` regenerates the
  same way before assuming your branch caused it, and fix the call sites rather than hand-editing the
  generated file.
- Prettier runs over `apps/web`, `apps/mcp` and `apps/mobile` only. Use the pinned version
  (`prettier` in the root `package.json`) — a newer one reformats untouched files.

## 5. Squash merge

`gh pr merge <number> --squash`.

Squash is the only method the repo allows, and for a reason worth knowing: the demo deploy detects
changed services with `get_changed.py --compare-to=previous`, i.e. `HEAD~1`. A merge commit would
make that diff wrong and services would silently not deploy. The branch is deleted automatically.

Write the squash commit message to describe the branch, not to concatenate the commits.

## 6. Watch the demo deploy

If `deployment.auto_demo` is false, the deploy job is intentionally skipped. Report the pause;
do not wait for a deployment or proceed as though demo validation succeeded. A manual demo run
requires an explicit request that overrides the pause, with `environment=demo` and the intended
surface selections. Observe its actual result before proceeding to production.

Merging fires `deployment.yaml` on the `push` to `main`. That run's `displayTitle` is the squash commit's
title and its event is `push`, which distinguishes it from the production dispatches in the
same list:

```bash
gh run list --workflow=deployment.yaml --event=push --limit 3 \
  --json databaseId,displayTitle,status,createdAt
gh run watch <id>
```

The demo leg applies services terraform (and MCP and admin terraform for the surfaces project.json
enables), then runs `m deploy-changes`: only the services and backend apps changed since the last
complete demo deploy, every one when `library/` or `control-plane/` changed, and web or MCP, when
enabled, only when their files changed. It then deploys admin when it is enabled, whether or not it
changed. The workflow's own web and MCP steps run only on a manual dispatch. Report what actually deployed from the run log rather than from the plan.

If the branch has backfills, they have **not** run on demo, and until they do a schema change leaves
demo broken — new code reading unmigrated documents. Ask whether to run them there. From a **current
`main` checkout** (the image is built from the local tree, so pull first):

```bash
FEATURE_ENVIRONMENT=demo m deploy-admin
```

Then run the backfill exactly as in section 7, with `FEATURE_ENVIRONMENT=demo` on both
`m environment-settings` and `m admin` so they address `demoadmin-j-backfill` in the feature resource
group. Dry-run first (drop `--apply`) and read the log it prints — for an LLM-backed backfill that
output is your only review of what it will write.

Confirm demo is up: `https://demoapi.<domain>/rest/<service>/openapi` should serve the spec, and
new routes should appear in it. Browser-level verification needs a signed-in human (see the `verify`
skill).

## 7. Production

Continue here directly once demo is verified; do not ask first. Before dispatching, check the clock
against anything the plan calls out (a cron slot the old code still fires on, such as the
nightly `purge_notes` job) and wait out the window rather than asking about it.

Read the plan back from the PR body (`gh pr view <number> --json body`) rather than from memory —
this step frequently runs in a fresh session.

**Always dispatch from `main`.** The workflow names the environment itself, `demo` or `production`, and
deploys the code of the ref it runs on. The identity that deploys accepts runs from `main` only, so a
dispatch on any other ref fails when it signs in. Pass `--ref main` explicitly.

**Run the backfill with `m admin`, after exporting the environment's settings.** The CLI resolves the
Azure `IJobRunner` and `ILogReader` the admin API uses and writes the same audit record, as your own
Azure identity. Its adapters read `AZURE_SUBSCRIPTION_ID` and `AZURE_RESOURCE_GROUP` to address the job,
`AZURE_LOG_ANALYTICS_WORKSPACE_ID` (the workspace GUID) for the catalogue and the execution's logs, and
`COSMOS_ENDPOINT` and `COSMOS_DATABASE` for the audit record. `m environment-settings` reads them from
the services and admin configurations' `local_environment` outputs and prints them as `export` lines;
it reads Terraform state, so it needs the sign-in `m terraform-*` uses. For production,
from a `main` checkout:

```bash
eval "$(FEATURE_ENVIRONMENT=production m environment-settings)"
FEATURE_ENVIRONMENT=production m admin -- backfill list
FEATURE_ENVIRONMENT=production m admin -- backfill run <backfill-name>
FEATURE_ENVIRONMENT=production m admin -- backfill run <backfill-name> --apply
```

The settings stay in that shell without choosing its environment, so name it on every `m` command; one
that names another environment, or none, is refused there. Close the shell when the backfill is done.

The CLI starts `admin-j-backfill` (`<env>admin-j-backfill` elsewhere) with `run <name> [--apply]
[--organization-id <id>]` as its arguments, polls the execution and prints its Log Analytics output,
which lags the execution by a minute or two. There is no `--confirm production`. Dry run first, read
its output, then re-run with `--apply` — unless the user waives the dry run. A run without
`--organization-id` writes one audit record per organization, listed from Clerk with
`CLERK_SECRET_KEY`: a secret, so `m environment-settings` does not print it; export the environment's
`CLERK-SECRET-KEY` from its Key Vault first.

The job runs as `<env>admin-backfill`, the identity that holds the data role on the environment's
database. Starting it needs the job-operator role on the job, following it needs Log Analytics Reader
on the workspace, and the audit record `m admin` writes needs a data role on admin's container.
Engineers hold all three on the feature resource group but only Reader on production, so a production
backfill is run by someone listed under `production` in `backfill_operators` of the admin
`terraform.tfvars`, which grants exactly those three. If nobody is listed, add the operator's object
id there, deploy admin, then run the backfill.

The job runs the **deployed** `backfills` image, which the admin deploy ships, so admin must have
deployed first — see the two-dispatch ordering below. Add `--organization-id` when the plan narrows
the run. Finish one backfill before starting the next; do not fan them out.

**Deployment.** One dispatch with the ticked boxes:

```bash
gh workflow run deployment.yaml --ref main -f services="<names>" -f web=true
```

**A branch with a backfill needs two dispatches, not one.** Within a single dispatch
`deployment.yaml` runs its steps in file order: every Terraform step first (operations when ticked,
services, MCP, admin), then the services → web → mcp → **admin last**. Ticking `admin` alongside the services therefore deploys the
migration *after* the code that depends on it, which is backwards. Split it:

1. `gh workflow run deployment.yaml --ref main -f admin=true` — the admin and `backfills` images, the
   latter carrying the migration. This also applies services terraform, which is usually what you want first anyway.
2. Run the backfill (see above).
3. `gh workflow run deployment.yaml --ref main -f services="<names>" -f web=true`.

Keep the gap between 2 and 3 short, and say plainly in the plan what can happen inside it: the old
code is still live and can write documents back in the old shape, undoing part of the backfill. Note
too that step 1's terraform apply already destroys the Service Bus queue and the topic subscriptions
of any executor, listener, or job the branch removed, while the pool keeps serving that route until
step 3 redeploys it. So the window is the other way round from what you might expect: the handler is
still there, but nothing can reach it. Messages still sitting in a destroyed queue go with it, and the
old code's attempts to dispatch that command fail loudly — `SERVICE_BUS_QUEUES_JSON` no longer names a
queue for it — rather than being silently dropped.

**Task queues are replaced once when duplicate detection arrives.** Every Service Bus task queue is
created with duplicate detection, which a queue can only get when it is created. The first services
Terraform apply on an environment whose queues predate it destroys and recreates every task queue,
and whatever is in them goes with it. `create_before_destroy` cannot help: the queue names are fixed.
Before that apply, in production and in every live feature environment:

1. List the queues and their counts:
   `az servicebus queue list --resource-group <rg> --namespace-name <namespace> --query "[?starts_with(name, '<env>')].{name:name, deduplicated:requiresDuplicateDetection, active:countDetails.activeMessageCount, scheduled:countDetails.scheduledMessageCount, deadLettered:countDetails.deadLetterMessageCount}" --output table`
   (an empty `<env>` in production). Queues already `deduplicated` are not touched. In the shared
   feature namespace the prefix also lists longer environments' queues (`issue1` lists `issue12`'s);
   the environment's own are the `queues` of `terraform output -json task_entities` in its workspace.
2. Stop new commands: deactivate the active revision of each `<env><service>-p-triggers` pool
   (`az containerapp revision deactivate`). Their `submit_command` triggers leave commands in the
   outbox, undispatched, until they come back.
3. Wait for every `active` count to reach zero as the executor pools drain. `scheduled` messages do not
   drain until they fall due; they are lost, so note what they were. Peek and keep any dead-lettered
   message you still need.
4. Apply services Terraform, then reactivate the trigger pools' revisions
   (`az containerapp revision activate`); the outbox dispatches what accumulated into the new queues.

**Signing roles move from the resource group to each key once.** The first services apply on an
environment created before per-key signing removes every deployable's resource-group Key Vault
Crypto User and grants Crypto User on its own key and Key Vault Reader on the others'; the first
admin apply does the same for admin, on the keys of `impersonated_services`. Terraform may remove
before it grants and Azure RBAC takes minutes to propagate, so service-to-service calls and
impersonation can fail with 403s from Key Vault for those minutes. Apply services, then admin, in a
quiet window, and retry what failed.

Notes that bite:
- Services terraform applies on **every** production dispatch, regardless of inputs. So a dispatch
  you think is a no-op can still apply drift that has accumulated in `main`'s terraform; read the
  plan in the log before assuming nothing changed.
- MCP terraform applies only when `mcp=true`; admin terraform and the admin image deploy only when
  `admin=true`.
- `terraform_operations=true` applies operations terraform — shared infrastructure, and the
  subscription's only Container App Environments, Cosmos DB accounts, Service Bus namespaces,
  registry and DNS zone live in it. Confirm with the user before including it even if the diff
  implies it. It runs in the `operations` job as the subscription-Owner `Acme Terraform` identity, which
  waits for a required reviewer of the `operations` GitHub environment when the environment has one
  (GitHub offers them on public repositories and on Enterprise); the deploy job starts once it has
  applied.
- A branch that makes a deploy configuration assign a role it did not assign before, or that changes
  what operations outputs, needs operations applied first: the CI identity may assign only the roles
  `deploy_assigned_roles` in `modules/permissions` lists, and that list reaches its role condition
  only through an operations apply.
- There is no library checkbox. Library changes mean naming every service in `services`.
- A deploy leaves the previous revision in place, deactivated. Rolling back is
  `az containerapp revision activate --revision <previous> --resource-group <rg>` followed by
  `az containerapp ingress traffic set --name <app> --resource-group <rg> --revision-weight <previous>=100`,
  which is faster than re-running the workflow on an older ref. Pools and jobs carry no ingress, so
  for those roll back with `az containerapp update --image <previous image digest>`.

**Mobile**, if the plan calls for it:

```bash
gh workflow run mobile-deployment.yaml --ref main -f profile=production -f platform=ios -f submit=true
```

**Only this combination ships.** `profile=preview` is `distribution: internal` (ad hoc) in
`apps/mobile/eas.json`, which cannot go to TestFlight at all — the submit fails on an input prompt
with no stdin. And `platform=all` fails at Submit on any profile: the Android leg wants
`./credentials/google-play-service-account.json`, which is gitignored and absent in CI, and it runs
*first*, so iOS never submits even though both builds succeeded. Do not "fix" a failed submit by
re-dispatching the same inputs.

If a build already succeeded and only the submit failed, recover without paying for a rebuild by
submitting the existing artifact from `apps/mobile`:

```bash
pnpm exec eas submit --non-interactive --latest --profile production --platform ios
```

The App Store Connect API key lives on EAS servers, so this needs no local Apple credentials — but
`--latest` picks the newest build **for that profile**, so the profile must match the build you want.

## 8. Report

Close with: PR number and merge commit, what deployed to demo, what ran and deployed in production
(backfills with apply status, services, terraform), and anything left undone. If production did not
ship, say plainly why, that the branch is live on demo only, and point at the PR body.
