# Language CLI slot

This directory is a backend language slot. On `main` it holds only this file.

`main` is language-free: the `m` CLI, `internal/admin`, and `control-plane` are Python tooling, but the
product backend (`library/`, `services/*`, `backfills/`) comes from a `lang/*` branch. Every base
script that needs to know about the backend looks here for a hook and does nothing when the hook is
absent, so the public `m` targets behave the same with or without a language installed.

A language branch adds:

| File | Contract |
| --- | --- |
| `project.json` | `{"language": "<l>"}`. |
| `targets.mk` | Language `m` targets (`test-library`, `test-service-%`, `test-backfills`, ...), pulled in by the `-include` at the end of `infrastructure/cli/Makefile`. |
| `envrc` | Sourced by `.envrc`; appends to `LANGUAGE_REQUIRED_PACKAGES` and adds language executables to `PATH`. |
| `init` | Run by `infrastructure/cli/env-setup/init` after the base environments exist; creates the language's environments. |
| `create-virtual-environment <name>` | Receives every name `infrastructure/cli/env-setup/create-virtual-environment` does not own (`main`, `control-plane`, and any `internal/<name>` or `apps/<name>` with a `pyproject.toml`, by path or bare name). Without the hook that script fails with "no backend language installed". |
| `run-checks` | Run by `run-checks` and `run-checks-backend` while environments are prepared, before the base type check, format check and lint. Creates the language's environments and runs any check the base tools do not cover. |
| `run-tests-backend` | Run by `infrastructure/cli/code-quality/run-tests-backend` after the control-plane, provider, `internal/*` and Python `apps/*` suites. Reads the change set as JSON from `CHANGED` (see `infrastructure/cli/_helpers/get_changed.py`) and exits non-zero when a suite fails. |
| `generate-openapi` | Prints the combined raw OpenAPI specification of every service to stdout, with each operation's `x-tool` and `x-withheld-words` extensions and every description intact. With no service under `services/` it prints an OpenAPI document with no paths, `{"openapi": "3.1.0", "info": {"title": "Unified API", "version": "0.1.0"}, "paths": {}}`, and exits 0; `m compile-api` then writes that empty contract and `{"tools": []}`. `m compile-api` runs it once, canonicalizes the output with `infrastructure/cli/_helpers/canonicalize_openapi.py` into `packages/acme-api/openapi.json`, writes the tool manifest `packages/acme-tools/manifest.json` from the same output with `infrastructure/cli/_helpers/generate_tool_manifest.py`, and compiles `packages/acme-api/src/api.d.ts` from `openapi.json`; `m check-api-contract` fails on drift. |
| `validate-data [--service <name>]... [--organization-id <id>]...` | Run by `m validate-data` (`infrastructure/cli/local/validate-data`) with the arguments after `--`, after `infrastructure/cli/_helpers/set-feature-environment` has exported `FEATURE_ENVIRONMENT` (empty is production, which the caller must name as `FEATURE_ENVIRONMENT=production`) and sourced the provider's `feature-environment`. Reads, never writes: loads stored documents through the cloud-neutral document store port (`IDocumentStore`) and parses each against the current schema of the aggregate or projection stored there, for every service (or only those named) and every organization (or only those named); it may sample each organization's collection. Prints one JSON object per service on its own line to stdout and nothing else there: `{"service", "total_collections", "total_records_validated", "errors": [{"service", "table_name", "organization_id", "document_id", "error"}]}`. `error` names what failed to parse (the field path and the kind of failure) and never carries a stored value or any part of the input. Diagnostics go to stderr. Exits 0 when every document read parses, 1 when any does not, 2 when it cannot run (unknown service, store unreachable). The base script passes the report through and ends stdout with one summary line, `{"outcome", "hook_exit_code", "services", "total_collections", "total_records_validated", "total_errors"}` (`infrastructure/cli/_helpers/validation_outcome.py`): `outcome` is `invalid` when the report holds an error, `valid` when the hook exited 0 with none, and `could_not_run` otherwise (exit 2, an exit 1 with no error reported, any other exit, or a line that is not a service report). It exits 0 only when the outcome is `valid`, so through `m` zero means valid and anything else means not valid; a caller tells invalid from could-not-run by the summary line, never by the exit code, which `make` turns into 2 whenever a recipe fails. When the helper refuses the environment, the hook never runs and the summary is `could_not_run`. Without the hook it says on stderr that no backend language is installed and prints a `valid` summary with zero totals. |
| `service-components` | Prints `{"<service>": {"server": [...], "pool": [...], "job": [...]}}` for every service. |
| `run-component <service> <component>` | Run by `m run-local` (`infrastructure/cli/_helpers/run_local.py`) once for each `rest` server and pool that `service-components` lists. The component is an executable name such as `run-server-rest` or `run-pool-triggers`. Fails, naming what is unknown, unless `service-components` lists the service and the component; otherwise replaces itself with that process, in the service's directory, passing its environment on unchanged. It starts nothing that outlives it and creates no environment: the service's must exist from `m init`. |
| `helpers/` | Language-specific helpers used only by these scripts. |
| `pyright.json` | Python only: a partial pyright configuration whose `executionEnvironments` are merged into the git-ignored `/pyrightconfig.json` by `infrastructure/cli/_helpers/pyright_config.py`. |

Outside this directory a language branch also adds the backend itself (`library/`, `services/*`,
`backfills/`, `infrastructure/docker/services/Dockerfile`, `infrastructure/docker/apps/Dockerfile`,
`infrastructure/docker/backfills/Dockerfile` with their `Dockerfile.dockerignore`), its agent guidance (`.agents/rules.language.json` and the
rules it names, `.agents/skills/<skill>/LANGUAGE.md`) and the language sections of the contributor
docs (`docs/add-service.language.md`, `docs/remove-sample.language.md`). `docs/cloud-providers.md`
lists the slots and `m check-branches` enforces them.

The base files a language cannot add to use the same hooks: `pyproject.toml` ruff `src` globs cover
`library`, `services/*` and `backfills`; `pnpm-workspace.yaml` lists the same directories and pnpm
ignores a glob with no `package.json`; `.gitignore`, `.dockerignore` and `osv-scanner.toml` are
nested beside the files they govern instead of edited at the root.

A Python package directly under `internal/` or `apps/` (a directory with a `pyproject.toml`) needs
no hook: `m init`, `m run-checks-backend` and `m create-venv-<name>` sync it and install the cloud
provider into it; `infrastructure/cli/_helpers/get_changed.py` lists it under `internal` or
`python_apps` when it, or any `[tool.uv.sources]` path dependency of it, changes; and
`m run-tests-backend` runs its tests, as `m test-internal-<name>` and `m test-app-<name>` do by hand.
Pyright needs one `executionEnvironments` entry for it in the root `pyproject.toml`: its root, with
`extraPaths` naming each path dependency and its own `.venv/lib/python3.13/site-packages`.
