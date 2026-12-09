# Add a service: the Python backend

Sections 1 to 3 of `docs/add-service.md`, for a backend written in Python. The section numbers
match that file.

## 1. The package

Create `services/<name>/` with `pyproject.toml`, `README.md`, `<name>_service/`, and `tests/`.

- `pyproject.toml`: project name `<name>-service`, dependencies on `control-plane` and `library`
  through the path sources, the dev group and pytest settings from `services/notes/pyproject.toml`,
  and a `[project.scripts]` entry for every server, pool, and job: `run-server-rest`,
  `run-pool-<type>s`, `run-job-<name>`. A service has exactly three pool
  scripts — `run-pool-executors`, `run-pool-listeners`, `run-pool-triggers` — and the trigger one
  points at `library.presentation.service.triggers.pool:main`, which every service runs unchanged.
- `<name>_service/presentation/pools/` holds `executors.py` and `listeners.py`, each mapping the name
  Terraform routes to onto the handler that serves it. The listener pool includes the shared
  `acknowledge_command_result` listener from `library.presentation.service.listeners.acknowledge`;
  every service runs it.
- `README.md` must exist: `pyproject.toml` names it as the readme, so the environment and the image
  build fail without it.
- The package is `<name>_service`, laid out layer-first or module-first (below). The
  `build-feature` skill and its `LANGUAGE.md` fill the layers in.
- `tests/` mirrors the package, with `conftest.py` (which sets `SERVICE` to the directory name)
  and `stubs/`, and an `__init__.py` in every directory. Follow `python-service-tests`.
- Every REST route declares an explicit `summary` and `tags`; `m compile-api` refuses a route
  without them. A route a person or agent calls is a tool: `openapi_extra=tool(name=...,
  description=..., who_may_call=(...), asks_first=...)` from `control_plane.presentation.tools`,
  with `who_may_call` matching the route's auth dependency, as `list_notes` in
  `notes_service/presentation/servers/rest/routers/notes/routes.py` does. A route that removes or
  sends something declares `asks_first=True` and answers through `ConfirmationTokens.ask_first`:
  `remove_note` (`POST /rest/notes/notes/{note_id}/remove`) takes `{"confirmation": null}` and
  answers a preview and a token, then acts when called again with that token. A non-GET tool route honours `Idempotency-Key` without declaring
  it; declare `idempotent(at_most_once=True)` only on a route whose effect reaches outside.
- Every stored aggregate is listed in the `AGGREGATES` registry (where it lives depends on the
  layout, below), and a registry test asserts it equals `defined_aggregates(<name>_service)` from
  `library._testutils.aggregates`. `m validate-data` reads the registry to find the collections it
  parses, so an aggregate missing from it is never checked against stored documents.

### Layer-first

The layout of a small service, and of the `notes` sample:

```
services/<name>/<name>_service/
  domain/  application/  infrastructure/  presentation/
services/<name>/tests/
  domain/  application/  infrastructure/  presentation/  stubs/  conftest.py
```

- `AGGREGATES` is in `<name>_service/domain/aggregates/__init__.py`; the registry test is
  `tests/domain/test_aggregates_registry.py`, as in `notes`.
- No import contracts and no `import-linter` dependency.

### Module-first

The layout of a service past about ten aggregates, or whose use cases fall into subdomains that
rarely touch (the `service-modules` rule):

```
services/<name>/<name>_service/
  shared/                 domain/  application/  infrastructure/
  <module>/               domain/  application/  infrastructure/  presentation/
  presentation/           pools/  servers/rest/  dependencies/  registry/aggregates.py
services/<name>/tests/
  <module>/               domain/  application/  infrastructure/  presentation/
  presentation/registry/test_aggregates.py
  stubs/  conftest.py
```

- `AGGREGATES` is in `<name>_service/presentation/registry/aggregates.py`, the root presentation
  that may import every module; the registry test is `tests/presentation/registry/test_aggregates.py`.
- `[project.scripts]` point at the root `presentation/` for the server and pools; a job may live in
  its module (`<name>_service.<module>.presentation.jobs.<job>:main`).
- `pyproject.toml` adds `"import-linter>=2.17"` to the dev group and declares the module DAG in
  `[tool.importlinter]`: a `layers` contract with every module as a container, a `layers` contract
  ordering the modules, and `forbidden` contracts that keep each module's use cases,
  infrastructure and presentation private. `service-modules-python` has the template.
  `m run-checks-backend` runs `lint-imports` in the service's environment for every service that
  declares `[tool.importlinter]`, and skips the rest.

`m init` loops over `services/*/pyproject.toml`, creates the virtual environment, installs every
cloud provider under `control-plane/providers/*` into it, and writes `uv.lock`.
`infrastructure/docker/services/Dockerfile` builds with `--frozen`, so commit the lock.
`m create-venv-<name>` recreates the environment on its own; `m test-service-<name>` runs the suite
with `SERVICE` set from the directory name.

## 2. The shared kernel

| File | What |
| --- | --- |
| `library/library/domain/value_objects/<name>.py` | ID value objects other services or surfaces will reference. |
| `library/library/domain/events/<name>.py` | Event payloads the service publishes, subclassing `EventPayload`. |
| `library/library/domain/commands/<name>.py` | Command payloads the service executes, subclassing `CommandPayload`, each with `HANDLED_BY: ClassVar[Service \| App]` set to the new member of the `Service` enum in `control-plane` (or of `App`, for a command an app executes). |

The `Service` enum itself and `SERVICE_BUCKETS` are in `control-plane`, as `docs/add-service.md`
section 2 says.

## 3. Repository tooling

| File | What |
| --- | --- |
| `infrastructure/cli/language/pyright.json` | Add an execution environment for `services/<name>` with its `.venv` site-packages on `extraPaths`, copied from the `services/notes` entry. `m init` and the check scripts merge it into the git-ignored `/pyrightconfig.json`. |

Nothing else enumerates services: `infrastructure/cli/language/helpers/packages.sh` discovers them
from `services/*/pyproject.toml`, and the OpenAPI generator, the test runner, the environment
scripts, the module-contract check, `validate-data` and `service-components` all go through it.
None of them reads the layout inside the package, so a module-first service needs nothing more.

`m validate-data -- [--service <name>]... [--organization-id <id>]...` runs
`library.presentation.validate_data` in each service's environment: it loads the service's
`AGGREGATES`, reads every stored document of each aggregate's collection through the cloud
provider's document store, for the organizations named or every organization the identity provider
lists, and prints one JSON line per service. It exits 1 when a document no longer parses against its
aggregate, and 2 when it cannot run.
