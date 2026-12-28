# Acme

## Backend languages and cloud providers

In this template (no root `project.json`), `main` is the language-free, cloud-free base. Each backend language lives on its own branch — `lang/python` today — and each cloud on its own — `cloud/gcp`, `cloud/aws`, `cloud/azure`; a leaf such as `python/gcp` merges `main` with one of each, and products are generated from leaves only. A branch only ever adds files that `main` does not have and never edits a file `main` also has; that is what keeps `git merge main` conflict-free. `main` merges outward through `m sync-branches` and nothing merges back; `m check-branches` verifies the topology. Read `docs/cloud-providers.md` before touching anything under `library/`, `services/`, `backfills/`, `infrastructure/cli/language/`, `infrastructure/terraform/`, `infrastructure/cli/provider/`, `infrastructure/docker/`, or `.github/workflows/`.

In a generated product (root `project.json` exists), `main` includes the selected language and provider. Ordinary application and infrastructure edits belong on that main branch; the template-only branch restrictions above do not apply. Read `docs/getting-started.md` and use `start-project` for initial setup.

Deployment targets (`m deploy-*`, `m terraform-*`, the feature-environment targets) exist when provider files are installed, including on a generated product’s main branch. The backend language packages (`library`, `services/*`, `backfills`) and the OpenAPI generator behind `m compile-api` exist when a `lang/*` branch's files are installed. Everything else — checks, tests, `m check-api-contract`, `m run-web`, `m run-mobile` — works on `main`.

## Backend

- `control-plane/` is the language-neutral Python kernel every backend builds on: the ports, domain primitives, audit model, API scaffolding (route-as-tool declarations, confirmation tokens, withheld words, the Idempotency-Key layer), the provider registry and the `local` provider. It is on `main`. `library/` is the product kernel in the backend's language (cross-service commands and events, shared building blocks, test fakes), and comes from the language branch. Read `library/README.md` and `control-plane/README.md` before adding to either: something identical for every language belongs in `control-plane`.
- A deployable that owns aggregates is a service under `services/<name>` (a `Service` enum member); one that owns none is an app under `apps/<name>` (an `App` enum member beside `Service`), never a service. `apps/web`, `apps/mobile` and `apps/mcp` are the TypeScript surfaces; a backend app is a directory under `apps/` with a `pyproject.toml` (`docs/add-app.md`). Staff-only deployables live under `internal/` (`internal/admin`, the operations API that launches backfills and seeds feature environments).
- A service starts layer-first (`services/<svc>/<svc>_service/<layer>/`); a large one is split into modules whose imports form a DAG enforced by import contracts. Place new code and check every import by `.agents/rules/service-modules.md`.
- Where a kind of file lives is settled by the code that already does it. A rule, path scope or skill that disagrees with the code is what gets corrected, not the code. Moving a folder or changing a service's layout needs the user's word before any file moves, review fixes included.
- Services talk to each other only through the commands and events in the shared kernel. Synchronous service-to-service calls and reads of another service's storage are banned (`.agents/rules/service-boundaries.md`).
- Every Python package installs `control-plane`, the cloud provider and, on a Python backend, `library` as editable path dependencies, so an edit to their sources is live in its environment with no sync step. A Python package lists each path dependency, and its own `.venv/lib/python3.13/site-packages`, in its pyright execution environment: the language's packages (`library`, `services/*`, `backfills`) in the language slot's `pyright.json`, every other package in the root `pyproject.toml`; its image keeps `uv sync --frozen --no-editable`.
- MCP tools are never written by hand: a route declared with `openapi_extra=tool(...)` lands in `packages/acme-tools/manifest.json` on `m compile-api`, and `apps/mcp` offers exactly what the manifest lists.
- Production holds real data: a schema change to a stored aggregate needs a backfill (`.agents/rules/no-schema-defaults.md`).

## Starting a new project

`docs/bootstrap.md`, on the cloud branch, takes an empty account to a first deploy; `docs/rename.md` lists every place `m configure-project` writes the product's name, domain, repository and cloud identifiers from `project.json`. `docs/add-service.md` lists every place a new service must be registered, `docs/add-app.md` does the same for a backend app, and `docs/remove-sample.md` retires the `notes` sample once a real service replaces it.

`docs/product/` is where the product itself gets written down: `overview.md` for the thesis, `glossary.md` for the terms every PRD uses, `prds/` for the requirements, and `defects.md` for bugs. All four ship as stubs — fill them in rather than inventing a parallel structure.

`docs/product/design.md` holds the fork's brand and application design decisions. The starter UI is
provisional. Use the `define-design` skill for a guided discussion of the audience, inspiration, and
design direction, then record the agreed brief there.

## Agent guidance parity

Shared guidance is canonical under `.agents/`:

- Before changing code, use `.agents/rules.json` path scopes to read the applicable files in `.agents/rules/`.
- Reusable workflows live in `.agents/skills/` and load only when relevant.
- `.claude/` and `.cursor/` contain native mirrors. Do not edit generated mirrors directly.
- After changing `AGENTS.md`, `CLAUDE.md`, or any agent rule or skill, run `m sync-agent-parity`, then `m check-agent-parity`.

## Product documentation

`docs/product/prds/` holds the product requirements. Every PRD describes the product as it is meant to
be today: a later decision that changes a requirement is folded into the PRD that owns it, never left
as an amendment beside a stale original. Relationships between PRDs live in header fields that bind at
requirement granularity, and half of them are generated. Read `.agents/rules/prd-structure.md` before
writing or changing a PRD, then run `m sync-prd-links` and `m check-prd-links`.

Domain terms are defined once, in `docs/product/glossary.md`; PRDs and code use them and define none (`.agents/rules/glossary.md`). A conversation that continues product work from an earlier one starts with the `resume-project` skill, which reads the handoff in `docs/product/prds/README.md`.

A bug that needs no product decision is not a PRD. It belongs in `docs/product/defects.md`.

Code and `docs/product/` change together: a change that makes a PRD, the glossary, the handoff, the design brief or the defects list untrue updates it in the same commit (`.agents/rules/product-docs.md`).

## Repository commands

Use the `m` CLI for repository tasks. Do not invoke underlying scripts, `make`, `tsc`, a cloud provider CLI, or Terraform directly.

Before checks, run `m run-code-formatting`, then the narrowest matching validator:

| Scope | Check |
| --- | --- |
| `apps/web`, `apps/mobile`, `apps/mcp`, `packages/*` | `m run-checks-frontend` |
| `library`, `services/*`, `backfills` (the backend language packages) | `m run-checks-backend` |
| `control-plane`, `internal/*`, backend apps under `apps/` | `m run-checks-backend` |
| Cross-cutting or pre-merge | `m run-checks` |
| `docs/product/prds` | `m sync-prd-links`, then `m check-prd-links` |

One suite at a time: `m test-control-plane`, `m test-admin`, `m test-internal-<name>`, `m test-app-<name>` (a backend app), and on a branch with the backend language `m test-library`, `m test-service-<name>` and `m test-backfills`. `m run-tests-backend` runs the suites the change touches.

| Task | Target |
| --- | --- |
| Run the web app and the whole backend on one machine, with nothing deployed; needs a backend language installed and development keys (`docs/getting-started.md`) | `m run-local` |
| Walk the web app's user paths against a feature environment, or `local` for a running `m run-local` (`walk-paths`) | `FEATURE_ENVIRONMENT=<env> m run-walk` |
| Parse every stored document against the current schemas, read-only; the last stdout line's `outcome` is `valid`, `invalid` or `could_not_run` (`infrastructure/cli/language/README.md`). Like every `m` target that touches an environment, it takes `FEATURE_ENVIRONMENT`, or without it the branch name when that is a valid name (`issue-12` gives `issue12`), and otherwise refuses; `production` is the only name for production; `CLOUD_PROVIDER=local FEATURE_ENVIRONMENT=local` runs it with no cloud (`docs/cloud-providers.md`, Choosing a provider) | `FEATURE_ENVIRONMENT=<env> m validate-data` |
| Remove merged, idle agent worktrees | `m clean-worktrees` |

When backend API contracts change, run `m compile-api` on a branch that has the backend language installed; never hand-edit `packages/acme-api/openapi.json`, `packages/acme-tools/manifest.json` or the generated clients. `m check-api-contract` fails when any of them is out of date; `docs/cloud-providers.md` describes how the regenerated files reach `main` in this template.

Deployment changes shared infrastructure. Run deployment targets only when the user explicitly asks.

## Cloud sessions

A Claude Code cloud session (`CLAUDE_CODE_REMOTE` is `true`) starts with `m` on the PATH and every dependency installed, by the `SessionStart` hook in `.claude/settings.json`. `docs/cloud-sessions.md` covers setting one up and what works in it.

- If `m` is missing or the hook reported a failure, run `./infrastructure/cli/_bin/m init` and call `m` by that path.
- Use the built-in GitHub tools or `gh api` for issues and pull requests: `gh pr` and `gh issue` fail there, because GitHub's GraphQL API is blocked.
- There is no signed-in browser, iOS Simulator or cloud credential. Do not try to deploy or run Terraform; name the GitHub Actions workflow the user should run.
- In this template, start backend work from a leaf such as `python/gcp`; `main` has no backend. The change still lands on the branch that owns the file.
- A change that has to be tried against its own backend uses the `needs-feature-environment` label on the issue, as it does anywhere else.

## Commits

Commit and push each finished chunk of work as you go, on whatever non-`main` branch is checked out. Never commit or push to `main` directly. In a generated product a merge to `main` deploys the demo environment (unless `deployment.auto_demo` is `false` in `project.json`) and production is an explicit dispatch of the Deployment workflow; in this template `main` is the base every branch merges from (`docs/cloud-providers.md`).

Other agents may be working in the same tree at the same time:

- Commit by path, `git commit -m "..." -- <your files>`, so nothing another agent staged rides along.
- A file that also holds changes you did not make stays uncommitted; say so instead of committing someone else's work.
- On a detached HEAD, do not commit.
- When a push is rejected, `git pull --rebase` and push again. Never force-push.
- A worktree's `.env` is a symlink to the main checkout's, made by the first `m` command there when the main checkout has a `.env` (none is made otherwise); change secrets in the main checkout's `.env`.
- After merging a subagent's worktree branch, run `m clean-worktrees`. It removes agent worktrees under a `.claude/worktrees/` directory that are clean, merged into `main` (or `origin/main`) and idle for an hour, and never touches any other worktree, the main checkout or the one it runs in.
