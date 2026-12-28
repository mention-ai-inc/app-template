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

Deploys run through GitHub Actions; **backfills do not** — there is no Backfill workflow, and on AWS
they run as ECS tasks against the deployed `backfills` image (section 7). `gh` is required — no MCP tool can
dispatch a workflow. Preflight `gh auth status`; the token needs the `repo` scope, which covers both
dispatching workflows and reading runs. If it is invalid, stop and ask the user to run
`gh auth login -h github.com` (suggest they type `! gh auth login -h github.com`). Do not attempt to
work around a bad token.

You also need AWS credentials that can assume the `terraform` role. `aws sts get-caller-identity`
proves them; `AWS_PROFILE` comes from `infrastructure/cli/provider/envrc`. Everything CI does is
GitHub OIDC — there are no access keys anywhere, and you should never create one.

Production needs no separate go-ahead: invoking this skill is the approval, and the run continues
through section 7 without stopping to ask. It stops for the user in exactly these cases, each named
where it arises: something earlier failed; the ordering is one the diff does not settle, including a
deploy-first window in which unmigrated documents fail to load (section 2); and a
`terraform_operations` apply (section 7). Everything else, a red `validate-schemas` at merge and
demo backfills included, is reported and carried on with.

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
| `library/**` | **every** service and backend app deploys (demo does this automatically; production has no library input, so name each one) |
| `control-plane/providers/aws/**` | the same — the image installs every provider distribution it finds |
| `apps/web/**` | `web` |
| `apps/mcp/**` | `mcp` (also gates the MCP terraform step) |
| `apps/<name>/**` for a backend app (`apps/<name>/pyproject.toml`) | that app; demo deploys it on merge, and production takes its name in the `services` input beside the services |
| `apps/mobile/**` | separate `mobile-deployment.yaml` dispatch — `deployment.yaml` does not cover mobile |
| `infrastructure/terraform/configurations/operations/**` | `terraform_operations` |
| `infrastructure/terraform/modules/dynamodb-table/**` | the services terraform apply may rebuild an index in place; see the `gsi1` warning in section 7 and schedule the apply |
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

Backfills (in order, run with `m admin -- backfill run` by an engineer):

1. `<backfill-name>` — <one line: what it migrates, and any `--organization-id` narrowing>

Deploy (GitHub Actions → Deployment, workflow_dispatch, ref `main`):

Services: <space-separated service names, or "none">

- [ ] web
- [ ] mcp
- [ ] admin
- [ ] terraform_operations

Order: <e.g. "backfill `foo` (apply) → deploy notes + web", or "deploy web → backfill `foo` → deploy notes">

Mobile: <"not affected" or "dispatch Mobile Deployment, profile=production, platform=ios">
```

Name only the services and backend apps and tick only the boxes the diff requires — they are exactly the
`workflow_dispatch` inputs in `deployment.yaml` (`services` is one space-separated text input that
takes service and backend app names alike), so
check that file rather than trusting this list. Tick `admin` whenever the
branch adds a backfill: the admin deploy ships the `backfills` image that carries the migration. Omit backfill
entries entirely if there are none — say "None" so a later reader knows it was considered, not
forgotten.

## 4. Wait for checks

`gh pr checks <number> --watch --fail-fast`.

The checks come from three workflows. **Pull Request Checks**: `run-checks`, `vulnerability-scan`,
and `launcher` once per leg of its matrix (Ubuntu and macOS, Python 3.11 and 3.13, so four).
**Pull Request Cloud Checks**: `run-backend-tests` and `validate-schemas` (skipped for a fork).
**Mobile Version**: `Mobile Version`, skipped unless the PR carries the `mobile` label. A skipped
check is a pass. The org-level workflows (Dependency Graph,
Security Risk Assessment, Dependabot) do not report as PR checks. A `deploy` check appears only
after merge; that is the demo deploy from section 6, not something to wait on here.

**`validate-schemas` validates *demo's* data against this branch's schemas.** A branch that adds
a required field will fail it until demo's backfill has run — that is the check working, not
a flake. Read the PR comment it posts: it names each offending document, which is how you
tell this from an ordinary failure. With no comment, demo's data could not be read. It passes with a warning,
having checked nothing, while its `PULL_REQUEST_` variables are unset.

**Nothing in a pull request reads production.** For a branch that changes a stored document, run
`m validate-data` against production by hand before its production deploy (`docs/bootstrap.md`, section 8).

**This one is expected to stay red through the merge, and that is correct.** The backfill needs the
migration in the `backfills` image, which builds from `main` only, so it cannot run before the
merge. `main` carries no branch protection, so `gh pr merge --squash` goes through with that single
check red. Merge without stopping: tell the user it is red for this reason, and record the
reasoning in the PR body. Every other check must be green first.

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

Squash is the only method the repo allows. The demo deploy runs `m deploy-changes` with
`DEPLOY_COMPARE_TO=last-deployed`: it deploys what changed since the commit tagged `demo-deployed`,
which the workflow moves after every complete demo deploy, and since `HEAD~1` when there is no tag.
A failed or paused demo deploy leaves the tag behind, so the next merge deploys that merge's changes
too. The branch is deleted automatically.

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

A merge does not deploy every service. The demo leg, in order: applies services terraform, and
MCP and admin terraform when those surfaces are enabled in `project.json`; runs `m deploy-changes`,
which deploys the services and backend apps changed since `demo-deployed` (every one when `library/`
or `control-plane/` changed), and web or MCP, when enabled, only when their files changed; then
deploys admin when it is enabled, whether or not it changed. The workflow's own web and MCP steps
run only on a manual dispatch.
Report what actually deployed from the run log rather than from the plan.

If the branch has backfills, they have **not** run on demo, and until they do a schema change leaves
demo broken — new code reading unmigrated documents. Run them there. From a **current
`main` checkout** (the image is built from the local tree, so pull first):

```bash
FEATURE_ENVIRONMENT=demo m deploy-admin
```

Then run the backfill exactly as in section 7, with `FEATURE_ENVIRONMENT=demo` on both
`m environment-settings` and `m admin` so they address `demoadmin-j-backfill`. Dry-run first (drop
`--apply`) and read the log it prints — for an LLM-backed backfill that output is your only review of
what it will write.

Confirm demo is up: `https://demoapi.<domain>/rest/<service>/openapi` should serve the spec, and
new routes should appear in it. Browser-level verification needs a signed-in human (see the `verify`
skill).

## 7. Production

> **The first apply that re-keys `gsi1` takes collection reads down until DynamoDB has rebuilt it.**
> An environment whose table was created before `gsi1` was keyed on `_collection` and
> `_document_id` (it was keyed on `gsi1pk`/`gsi1sk`) has its index deleted and created again in place
> by the next services terraform apply — and that apply runs on **every** dispatch, demo's on merge
> included. Until DynamoDB finishes backfilling the new index, `query`, `count`, `query_ids`,
> `query_one` and `query_fields` fail with an `InfrastructureError`; `get`, `get_many`, `exists` and
> every write keep working. The rebuild takes minutes to hours with the table's size. Schedule that
> apply for a quiet window, say so in the PR's production plan, and watch
> `aws dynamodb describe-table --table-name <env>acme --query 'Table.GlobalSecondaryIndexes[0].IndexStatus'`
> until it reads `ACTIVE`. Environments created after the re-key are unaffected.

Continue here directly once demo is verified; do not ask first. Before dispatching, check the clock
against anything the plan calls out (a cron slot the old code still fires on, such as the
nightly `purge_notes` job) and wait out the window rather than asking about it.

Read the plan back from the PR body (`gh pr view <number> --json body`) rather than from memory —
this step frequently runs in a fresh session.

**Always dispatch from `main`.** The workflow names the environment itself, `demo` or `production`, and
deploys the code of the ref it runs on. The identity that deploys accepts runs from `main` only, so a
dispatch on any other ref fails when it signs in. Pass `--ref main` explicitly.

**Run the backfill with `m admin`, after exporting the environment's settings.** On AWS the CLI
resolves the provider's `EcsJobRunner`, which needs `ECS_CLUSTER_ARN`, `ECS_SUBNET_IDS` and
`ECS_SECURITY_GROUP_IDS`, and the document table and topic names the deployed admin carries. They
are ids AWS assigned when Terraform created them, so `m environment-settings` reads them from the
services and admin configurations' `local_environment` outputs and prints them as `export` lines.
It reads Terraform state, so it needs credentials that can assume the `terraform` role. For production,
from a `main` checkout:

```bash
eval "$(FEATURE_ENVIRONMENT=production m environment-settings)"
FEATURE_ENVIRONMENT=production m admin -- backfill list
FEATURE_ENVIRONMENT=production m admin -- backfill run <backfill-name>
FEATURE_ENVIRONMENT=production m admin -- backfill run <backfill-name> --apply
```

The settings stay in that shell without choosing its environment, so name it on every `m` command; one
that names another environment, or none, is refused there. Close the shell when the backfill is done.

The CLI launches `admin-j-backfill` (`<env>admin-j-backfill` elsewhere) as your own AWS identity,
with the network configuration Terraform gave the job, polls it and prints its CloudWatch log. There
is no `--confirm production`. Dry run first, read its output, then re-run with `--apply` — unless the
user waives the dry run. An engineer may pass only the admin task roles to ECS, which is all this
needs.

The task runs the **deployed** `backfills` image, which the admin deploy ships, so admin must have
deployed first — see the two-dispatch ordering below. Add `--organization-id` when the plan narrows
the run. Finish one backfill before starting the next; do not fan them out.

**Deployment.** One dispatch with the named services and ticked boxes:

```bash
gh workflow run deployment.yaml --ref main -f services="notes" -f web=true
```

**A branch with a backfill needs two dispatches, not one.** Within a single dispatch
`deployment.yaml` runs its steps in file order: operations terraform (only with
`terraform_operations`) → services terraform → MCP terraform → admin terraform → services → web →
mcp → **admin last**. Ticking `admin` alongside the services therefore deploys the
migration *after* the code that depends on it, which is backwards. Split it:

1. `gh workflow run deployment.yaml --ref main -f admin=true` — the admin and `backfills` images, the
   latter carrying the migration. This also applies services terraform, which is usually what you want first anyway.
2. Run the backfill (see above).
3. `gh workflow run deployment.yaml --ref main -f services="<names>" -f web=true`.

Keep the gap between 2 and 3 short, and say plainly in the plan what can happen inside it: the old
code is still live and can write documents back in the old shape, undoing part of the backfill. Note
too that step 1's terraform apply already destroys the SQS queue and the SNS subscriptions of any
executor, listener, or job the branch removed, while the pool keeps serving that route until step 3
redeploys it. So the window is the other way round from what you might expect: the handler is still
there, but nothing can reach it. Messages still sitting in a destroyed queue go with it, and the old
code's attempts to dispatch that command fail loudly — `SQS_EXECUTOR_QUEUES_JSON` no longer names a
queue for it — rather than being silently dropped.

Notes that bite:
- Services terraform applies on **every** production dispatch, regardless of inputs. So a dispatch
  you think is a no-op can still apply drift that has accumulated in `main`'s terraform; read the
  plan in the log before assuming nothing changed.
- MCP terraform applies only when `mcp=true`; admin terraform and the admin image deploy only when
  `admin=true`.
- `terraform_operations=true` applies operations terraform — shared infrastructure, and the account's
  only VPC, ECS cluster and hosted zone live in it. Confirm with the user before including it even if
  the diff implies it.
- There is no library input. Library changes mean naming every service and backend app in `services`.
- A deploy leaves the previous task definition revision in place. Rolling back is
  `aws ecs update-service --cluster acme --service <name> --task-definition <family>:<previous revision>`,
  which is faster than re-running the workflow on an older ref.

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
