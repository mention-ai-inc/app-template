---
name: deploy-branch
description: Ship the current branch end to end - commit, push, open a PR that records the production deploy plan, wait for checks, squash merge, watch the demo deploy, then run the branch's backfills and dispatch the production deployment.
---

# Deploying a branch

Drives a branch from working tree to demo, then straight on to production. The PR body
is the durable record of the production plan, so a later session can resume at "Production" with
nothing but the PR number.

Deploys run through GitHub Actions; **backfills do not** — there is no Backfill workflow, and on Azure
they run as Container Apps jobs against the deployed `backfills` image (section 7). `gh` is required — no MCP
tool can dispatch a workflow. Preflight `gh auth status`; the token needs the `repo` scope, which covers
both dispatching workflows and reading runs. If it is invalid, stop and ask the user to run
`gh auth login -h github.com` (suggest they type `! gh auth login -h github.com`). Do not attempt to
work around a bad token.

You also need an Azure sign-in that can apply Terraform. `az account show` proves it;
`infrastructure/cli/provider/envrc` sets the subscription and tenant. Everything CI does is Entra
federated credentials through `azure/login@v2` — there are no client secrets anywhere, and you should
never create one.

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
| `apps/<name>/**` with a `pyproject.toml` | that backend app deploys on demo; production cannot deploy it yet (see section 7) |
| `library/**` | **every** service deploys (demo does this automatically; in production name every service in the `services` input) |
| `control-plane/providers/azure/**` | the same — the image installs every provider distribution it finds |
| `apps/web/**` | `web` |
| `apps/mcp/**` | `mcp` (also gates the MCP terraform step) |
| `apps/mobile/**` | separate `mobile-deployment.yaml` dispatch — `deployment.yaml` does not cover mobile |
| `infrastructure/terraform/configurations/operations/**` | `terraform_operations` |
| `backfills/backfills/migrations/<new file>` | a backfill; its name is the `Backfill(name=...)` in the module |

Read the backfill names out of the migration modules themselves.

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

Backfills (in order, run as a Container Apps job execution of `admin-j-backfill` by someone who can start it):

1. `<backfill-name>` — <one line: what it migrates, and any `--organization-id` narrowing>

Deploy (GitHub Actions → Deployment, workflow_dispatch, ref `main`):

- [ ] services: <space-separated service names>
- [ ] web
- [ ] mcp
- [ ] admin
- [ ] terraform_operations

Order: <e.g. "backfill `foo` (apply) → deploy notes + web", or "deploy web → backfill `foo` → deploy notes">

Mobile: <"not affected" or "dispatch Mobile Deployment, profile=production, platform=ios">
```

Tick only the boxes the diff requires — they are exactly the `workflow_dispatch` inputs in
`deployment.yaml`, so check that file rather than trusting this list. `services` is a text input
naming the services to deploy; every other input is a checkbox. Tick `admin` whenever the
branch adds a backfill: the admin deploy ships the `backfills` image that carries the migration. Omit backfill
entries entirely if there are none — say "None" so a later reader knows it was considered, not
forgotten.

## 4. Wait for checks

`gh pr checks <number> --watch --fail-fast`.

Five checks report: `run-checks`, `vulnerability-scan`, `run-backend-tests`, `validate-schemas`, and
`update-feature-environment` — the last reports as `skipping` unless the PR carries the
`needs-feature-environment` label, which is a pass. The org-level workflows (Dependency Graph,
Security Risk Assessment, Dependabot) do not report as PR checks. A `deploy` check appears only
after merge; that is the demo deploy from section 6, not something to wait on here.

**`validate-schemas` validates *production* data against this branch's schemas** with `m validate-data`,
reading Cosmos DB through the GitHub Actions identity's Data Reader role; it passes without doing
anything when no language slot installs a validator. A branch that adds
a required field will fail it until the production backfill has run — that is the check working, not
a flake. Read the PR comment it posts: it names each offending document and field, which is how you
tell this from an ordinary failure.

**This one is expected to stay red through the merge, and that is correct.** The backfill needs the
migration in the production `backfills` image, which builds from `main` only, so it cannot run before the
merge. `main` carries no branch protection, so `gh pr merge --squash` goes through with that single
check red. Say so explicitly to the user, get their go-ahead, and record the reasoning in the PR
body. Every other check must be green first.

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

Merging fires `deployment.yaml` on `pull_request: closed`. That run's `displayTitle` is the PR
title and its event is `pull_request`, which distinguishes it from the production dispatches in the
same list:

```bash
gh run list --workflow=deployment.yaml --event=pull_request --limit 3 \
  --json databaseId,displayTitle,status,createdAt
gh run watch <id>
```

The demo leg applies services and MCP terraform, deploys changed services (all of them if `library/`
changed), and deploys web. Report what actually deployed from the run log rather than from the plan.

If the branch has backfills, they have **not** run on demo, and until they do a schema change leaves
demo broken — new code reading unmigrated documents. Ask whether to run them there. From a **current
`main` checkout** (the image is built from the local tree, so pull first):

```bash
FEATURE_ENVIRONMENT=demo m deploy-admin
```

Then start the backfill job, exactly as in section 7 but against the `demo`-prefixed job
(`demoadmin-j-backfill`) in the feature resource group. Dry-run first (drop `--apply`) and read the
Log Analytics output it writes — for an LLM-backed backfill that output is your only review of what it
will write.

Confirm demo is up: `https://demoapi.<domain>/rest/<service>/openapi` should serve the spec, and
new routes should appear in it. Browser-level verification needs a signed-in human (see the `verify`
skill).

## 7. Production

Continue here directly once demo is verified; do not ask first. Before dispatching, check the clock
against anything the plan calls out (a cron slot the old code still fires on, such as the
nightly `purge_notes` job) and wait out the window rather than asking about it.

Read the plan back from the PR body (`gh pr view <number> --json body`) rather than from memory —
this step frequently runs in a fresh session.

**Always dispatch from `main`.** `.envrc` derives `FEATURE_ENVIRONMENT` from the current branch and
blanks it only on `main`, so a `workflow_dispatch` on any other ref silently becomes a *feature*
deploy: images build into `<branch>services` and `<branch>admin` repositories in the registry that no
Container App points at, while the terraform steps still apply against production. Pass `--ref main`
explicitly.

**Run the backfill as a Container Apps job execution.** That is what the admin API would do once it
had authenticated, minus the audit event, and it runs as the caller's own Azure identity. The job is
`admin-j-backfill` in production (`<env>admin-j-backfill` elsewhere), in the production resource group
(feature environments live in the feature resource group):

```bash
az containerapp job start \
  --name admin-j-backfill \
  --resource-group acme-production-0000 \
  --command backfill \
  --args run <backfill-name> \
  --query name --output tsv
```

Starting it needs `Microsoft.App/jobs/start/action` on the resource group. Engineers hold Contributor
on the feature resource group but only Reader on production, so a production backfill is started by a
subscription Owner (or the Terraform identity), not by an engineer's default roles.

`m admin -- backfill` is not the path on Azure yet. The CLI would resolve the same `IJobRunner`, but
its process lacks what the adapters read: `AZURE_LOG_ANALYTICS_WORKSPACE_ID` (the workspace GUID, which
only Terraform output or an ARM lookup gives) for the catalogue and the execution's logs, and
`COSMOS_ENDPOINT`/`COSMOS_DATABASE` for the audit record it writes. Engineers also have no production
Cosmos DB data role to write that record with.

The job already carries the network, identity, secrets and environment Terraform gave it, so nothing
has to be reconstructed on the command line — which is the main way this differs from the other
clouds. The container command is the bare `backfill` CLI — `run <name> [--apply]
[--organization-id <id>]`. There is no `--confirm production`; that flag was a client-side guard in
`m admin`. Dry run first, read its output, then re-run with `--apply` appended — unless the user
waives the dry run.

`job start` returns as soon as the execution is accepted, so wait for it and then read the log:

```bash
az containerapp job execution show --name admin-j-backfill \
  --resource-group acme-production-0000 --job-execution-name <execution name> \
  --query properties.status --output tsv
az monitor log-analytics query --workspace <workspace id> --analytics-query \
  "ContainerAppConsoleLogs_CL | where ContainerGroupName_s startswith 'admin-j-backfill' | order by TimeGenerated desc | take 200"
```

The job runs the **deployed** `backfills` image, which the admin deploy ships, so admin must have
deployed first — see the two-dispatch ordering below. Add `--organization-id` when the plan narrows
the run. Finish one backfill before starting the next; do not fan them out.

**Deployment.** One dispatch with the ticked boxes:

```bash
gh workflow run deployment.yaml --ref main -f services="<names>" -f web=true
```

**A branch with a backfill needs two dispatches, not one.** Within a single dispatch
`deployment.yaml` runs its steps in file order: services terraform → services → web → admin
terraform → mcp → **admin last**. Ticking `admin` alongside the services therefore deploys the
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

**Apps.** `m deployment-settings` accepts only names under `services/` for the `services` input, so a
backend app under `apps/` reaches demo through the merge's `deploy-changes` but has no production
dispatch yet. Say so in the plan rather than ticking it into `services`.

**Task queues are replaced once when duplicate detection arrives.** Every Service Bus task queue is
created with duplicate detection, which a queue can only get when it is created. The first services
Terraform apply on an environment whose queues predate it destroys and recreates every task queue,
and whatever is in them goes with it. `create_before_destroy` cannot help: the queue names are fixed.
Before that apply, in production and in every live feature environment:

1. List the queues and their counts:
   `az servicebus queue list --resource-group <rg> --namespace-name <namespace> --query "[?starts_with(name, '<env>')].{name:name, deduplicated:requiresDuplicateDetection, active:countDetails.activeMessageCount, scheduled:countDetails.scheduledMessageCount, deadLettered:countDetails.deadLetterMessageCount}" --output table`
   (an empty `<env>` in production). Queues already `deduplicated` are not touched.
2. Stop new commands: deactivate the active revision of each `<env><service>-p-triggers` pool
   (`az containerapp revision deactivate`). Their `submit_command` triggers leave commands in the
   outbox, undispatched, until they come back.
3. Wait for every `active` count to reach zero as the executor pools drain. `scheduled` messages do not
   drain until they fall due; they are lost, so note what they were. Peek and keep any dead-lettered
   message you still need.
4. Apply services Terraform, then reactivate the trigger pools' revisions
   (`az containerapp revision activate`); the outbox dispatches what accumulated into the new queues.

Notes that bite:
- Services terraform applies on **every** production dispatch, regardless of inputs. So a dispatch
  you think is a no-op can still apply drift that has accumulated in `main`'s terraform; read the
  plan in the log before assuming nothing changed.
- MCP terraform applies only when `mcp=true`; admin terraform and the admin image deploy only when
  `admin=true`.
- `terraform_operations=true` applies operations terraform — shared infrastructure, and the
  subscription's only Container App Environments, Cosmos DB accounts, Service Bus namespaces,
  registry and DNS zone live in it. Confirm with the user before including it even if the diff
  implies it.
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
