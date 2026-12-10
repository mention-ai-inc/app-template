# Add an app

A deployable is one of three kinds, and the kind decides where it lives:

| Kind | Where | When |
| --- | --- | --- |
| Service | `services/<name>` | It owns aggregates: their invariants change only through it, and it stores them. `docs/add-service.md`. |
| App | `apps/<name>` | It is part of the product and owns no aggregates: a chat bot, a push deliverer, a surface. It reads and changes the product only through the services' routes, commands and events. |
| Internal | `internal/<name>` | It is for staff only, never for the product's users: `internal/admin`, the operations API that launches backfills and seeds feature environments. |

`apps/web`, `apps/mobile` and `apps/mcp` are TypeScript apps on every branch and are built and
deployed by their own targets. This file is about a **backend app**: an app written in the backend
language, deployed like a service, that the template does not ship. Today that means Python: a
directory under `apps/` with a `pyproject.toml`. Nothing else under `apps/` is treated as one.

## 1. The package

`apps/<name>/` holds `pyproject.toml`, `README.md`, the package, and `tests/`.

- `pyproject.toml` names its path dependencies under `[tool.uv.sources]`, each editable:
  `control-plane` always, and `library` when the app uses the product kernel's commands and events.
  The servers, pools and jobs are `[project.scripts]` entries named as a service's are, which is the
  command the deployment runs: `run-server-<server>` for each server, where `<server>` is its key in
  the app's Terraform `servers` map (`run-server-rest` for `rest`), `run-pool-<type>s`
  (`executors`, `listeners`, `triggers`) for each pool, and `run-job-<job>` for each job.
- A command the app executes names it as its handler, as a service's command does
  (`docs/add-service.md` section 2).

`m init`, `m run-checks-backend` and `m create-venv-<name>` sync the package and install the cloud
provider into it; no hook or list needs the new name. Commit `uv.lock`: the image builds with
`--frozen`.

## 2. The `App` enum

Add the app to the `App` enum beside `Service` in
`control-plane/control_plane/domain/value_objects/common.py`, with its value equal to the directory
name. The template declares no app, so `App` starts empty.

## 3. The type checker

Add one `executionEnvironments` entry for the package to `[tool.pyright]` in the root
`pyproject.toml`: its root, with `extraPaths` naming each path dependency (`control-plane`, and
`library` when it depends on it), each dependency's own `.venv/lib/python3.13/site-packages`, and its
own. The `internal/admin` entry is the pattern.

`m run-checks-backend` type-checks with the composition of the root `[tool.pyright]` and the slots'
`pyright.json` files (`infrastructure/cli/_helpers/pyright_config.py`), so an entry works in either.
The rule for which one: the packages the language ships, `library`, `backfills` and every service,
are in `infrastructure/cli/language/pyright.json`; everything else, `control-plane`, `internal/*` and
every backend app, is in the root `pyproject.toml`.

## 4. Checks and tests

- `m test-app-<name>` runs the app's suite.
- `infrastructure/cli/_helpers/get_changed.py` lists the app under `python_apps` when a file in it,
  or in any of its `[tool.uv.sources]` path dependencies, changes, and `m run-tests-backend` then
  runs its suite.
- `m run-checks-backend` type-checks, formats and lints it with the rest of the Python code.

## 5. The image

`infrastructure/docker/apps/Dockerfile` comes from the language branch and builds one backend app
from build-arg `APP`, the directory name; its contract is `infrastructure/docker/apps/README.md`.
The app needs nothing there.

## 6. Deployment

Add the app to the `apps` map in
`infrastructure/terraform/configurations/services/terraform.tfvars`, shaped like a service's entry
(`docs/add-service.md` section 4) without triggers or document indexes. `m deploy-<name>` builds and
deploys it once `m terraform-services` has applied the entry. `m doctor` blocks while the app has no
entry; `m check-cloud-onboarding` checks that the entries are well formed, not that every app has
one.

`m deployment-settings` lists the app beside the services (run it outside GitHub to see the list).
After a merge the Deployment workflow deploys it with `m deploy-changes` when its files or the shared
kernel changed, and a manual run takes its name in the `services` input. A name that is both a
service and an app is refused.

## 7. Verify

```
m init
m run-code-formatting
m run-checks-backend
m test-app-<name>
```
