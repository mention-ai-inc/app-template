# Add a backend app: the Python backend

A backend app is a deployable that owns no aggregates, such as a chat bot or a push deliverer. It
lives at `apps/<name>/`, beside the TypeScript surfaces, and is built by
`infrastructure/docker/apps/Dockerfile`. A deployable that stores an aggregate is a service
(`docs/add-service.language.md`), never an app.

## 1. The package

Create `apps/<name>/` with `pyproject.toml`, `README.md`, `<name>_app/`, `tests/` and `uv.lock`.

- `pyproject.toml`: project name `<name>-app`, dependencies on `control-plane` (and `library`, when
  the app sends commands or reads the kernel's shared types) through path sources,
  `{ path = "../../control-plane", editable = true }` and `{ path = "../../library", editable = true }`,
  the dev group and pytest settings of a service (`docs/add-service.language.md` section 1), and a
  `[project.scripts]` entry for every component, the same executables contract the services image
  has: `run-server-<server>` for each server, where `<server>` is its key in the app's Terraform
  `servers` map (`run-server-rest` for `rest`), `run-pool-<type>s` (`executors`, `listeners`,
  `triggers`) for each pool, and `run-job-<job>` for each job, where `<job>` is its key in the
  `jobs` map. Terraform writes an underscore in a key as a hyphen in the executable name.
- `README.md` must exist: `pyproject.toml` names it as the readme, so the environment and the image
  build fail without it.
- `<name>_app/` is laid out like a layer-first service (`application/`, `infrastructure/`,
  `presentation/`), with no `domain/aggregates/`: an app keeps no `AGGREGATES` registry, and
  `m validate-data` does not read it.
- A server is `create_server_app(...)` from `control_plane.presentation.api.app`, run with `run` from
  `control_plane.presentation.api.runner`; a pool is `executor_pool`, `listener_pool` or
  `trigger_pool` from the same module, run with `run_pool`. Its routes, executors and listeners
  follow the same rules as a service's (`logging-python`, `presentation-dependency-factories`).
- `tests/` mirrors the package. Follow `python-service-tests`.

`m init` and `m create-venv-<name>` create the environment and install every cloud provider into
it; `m test-app-<name>` runs the suite. The image builds with `uv sync --frozen`, so commit the
lock.

The lock must hold `fastapi` and `starlette` at the versions `library/pyproject.toml` pins;
`library/tests/test_dependency_parity.py` fails it otherwise. An app that depends on `library`
inherits them. An app on `control-plane` alone locks them from the control plane's wider bounds, so
lock it to the library's pins, from `apps/<name>/`:

```
uv lock --upgrade-package "fastapi==<library's fastapi>" --upgrade-package "starlette==<library's starlette>"
```

and run it again whenever the library's pins move.

## 2. The shared kernel

| File | What |
| --- | --- |
| `library/library/domain/commands/<name>.py` | Command payloads the app executes, subclassing `CommandPayload`, each with `HANDLED_BY: ClassVar[Service \| App]` set to the app's member of the `App` enum in `control-plane`. |

## 3. The image

`infrastructure/docker/apps/Dockerfile` builds one app:

- build-arg `APP` names the directory under `apps/`; the package is `<APP>_app`;
- build-arg `FEATURE_ENVIRONMENT` is baked in as the environment variable of the same name;
- `SERVICE` is set to the app's name, which the control plane uses for its routes' prefix
  (`/rest/<name>`), its logs and its audit records;
- the app's `[project.scripts]` are on `PATH`, and the deploy target supplies the command; with none,
  the image runs a placeholder HTTP server on port 8080;
- every provider under `control-plane/providers/*` is installed, so the cloud is selected by what is
  installed.

Build it locally from the repository root with
`docker build -f infrastructure/docker/apps/Dockerfile --build-arg APP=<name> .`.

## 4. Repository tooling

| File | What |
| --- | --- |
| `pyproject.toml` (root) | An `executionEnvironments` entry for `apps/<name>`, with `control-plane`, `library` (when the app depends on it) and each one's `.venv/lib/python3.13/site-packages` on `extraPaths`, then the app's own site-packages. |

The type checker reads the git-ignored `/pyrightconfig.json`, composed from the root
`pyproject.toml` and the slots' `pyright.json` files by `infrastructure/cli/_helpers/pyright_config.py`.
The packages the language ships, `library`, `backfills` and every service, are in
`infrastructure/cli/language/pyright.json`; everything else, `control-plane`, `internal/*` and every
backend app, is in the root `pyproject.toml`.
