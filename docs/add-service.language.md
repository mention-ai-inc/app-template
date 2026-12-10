# Add a service: the Python backend

Sections 1 to 3 of `docs/add-service.md`, for a backend written in Python. The section numbers
match that file.

## 1. The package

Create `services/<name>/` with `pyproject.toml`, `README.md`, `<name>_service/`, `tests/` and
`uv.lock`. The smallest service that builds, deploys and passes its checks:

```
services/<name>/
  pyproject.toml
  README.md
  <name>_service/
    __init__.py
    domain/__init__.py
    domain/aggregates/__init__.py
    presentation/__init__.py
    presentation/pools/__init__.py
    presentation/pools/executors.py
    presentation/pools/listeners.py
    presentation/servers/__init__.py
    presentation/servers/rest/__init__.py
    presentation/servers/rest/app.py
  tests/
    __init__.py
    conftest.py
    domain/__init__.py
    domain/test_aggregates_registry.py
```

`pyproject.toml`, with the path dependencies editable:

```toml
[project]
name = "<name>-service"
version = "0.0.0"
description = "<What the service owns, in one sentence.>"
readme = "README.md"
requires-python = "==3.13.*"
dependencies = [
    "control-plane",
    "library",
]

[tool.uv.sources]
library = { path = "../../library", editable = true }
control-plane = { path = "../../control-plane", editable = true }

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[dependency-groups]
dev = [
    "pytest>=9.0.2",
    "pytest-asyncio>=0.25.3",
    "pytest-mock>=3.14.0",
]

[tool.pytest.ini_options]
filterwarnings = [
    "ignore::DeprecationWarning",
    "ignore::SyntaxWarning",
    "ignore:pkg_resources is deprecated:UserWarning",
]
testpaths = ["tests"]
asyncio_mode = "auto"

[project.scripts]
run-server-rest = "<name>_service.presentation.servers.rest.app:main"
run-pool-executors = "<name>_service.presentation.pools.executors:main"
run-pool-listeners = "<name>_service.presentation.pools.listeners:main"
run-pool-triggers = "library.presentation.service.triggers.pool:main"
```

Add `run-job-<job> = "<name>_service.presentation.jobs.<job>:main"` for each job, with `<job>` its
key in the service's Terraform `jobs` map, underscores written as hyphens. A service has exactly
these three pools; the trigger pool is the library's, run unchanged.

`<name>_service/domain/aggregates/__init__.py`, the registry, empty until the first aggregate:

```python
from typing import Any

from library.domain.aggregates import Aggregate

AGGREGATES: list[type[Aggregate[Any, Any, Any]]] = []
```

`<name>_service/presentation/servers/rest/app.py`:

```python
from control_plane.presentation.api.app import create_server_app
from control_plane.presentation.api.runner import run

with open("README.md") as f:
    readme = f.read().strip()

app = create_server_app(description=readme, routers=[])


def main() -> None:
    run(app=app)
```

`<name>_service/presentation/pools/executors.py`:

```python
from control_plane.presentation.api.app import Entrypoint, executor_pool
from control_plane.presentation.api.runner import run_pool

ENTRYPOINTS: dict[str, Entrypoint] = {}

app = executor_pool(ENTRYPOINTS)


def main() -> None:
    run_pool(app=app)
```

`<name>_service/presentation/pools/listeners.py`, with the shared listener every service runs:

```python
from control_plane.presentation.api.app import listener_pool
from control_plane.presentation.api.runner import run_pool
from library.presentation.service.listeners.acknowledge import acknowledge_command_result

ENTRYPOINTS = {
    "acknowledge_command_result": acknowledge_command_result,
}

app = listener_pool(ENTRYPOINTS)


def main() -> None:
    run_pool(app=app)
```

Each pool maps the name Terraform routes to onto the handler that serves it; add an entry for every
executor and listener the service declares there.

`tests/conftest.py`:

```python
import pytest


@pytest.fixture(autouse=True)
def _set_service_env(monkeypatch: pytest.MonkeyPatch) -> None:  # pyright: ignore[reportUnusedFunction]
    monkeypatch.setenv("SERVICE", "<name>")
```

`tests/domain/test_aggregates_registry.py`:

```python
import <name>_service
from <name>_service.domain.aggregates import AGGREGATES
from library._testutils.aggregates import defined_aggregates


def test_every_aggregate_the_service_defines_is_registered() -> None:
    assert defined_aggregates(<name>_service) == set(AGGREGATES)
```

Every other `__init__.py` is empty, and `README.md` holds at least one line: `pyproject.toml` names
it as the readme and the REST app serves it as its description, so the environment, the image build
and the server fail without it.

Then run `m init`: it creates the environment, installs every cloud provider into it and writes
`uv.lock`. Commit the lock; `infrastructure/docker/services/Dockerfile` builds with `--frozen`.

**FastAPI and Starlette.** `library/pyproject.toml` pins `fastapi` and `starlette` to exact versions,
so a service that depends on `library` locks them at exactly the versions the library is tested
with; there is nothing to pin in the service. `library/tests/test_dependency_parity.py` fails for
any lock under `services/*` or `apps/*` that holds other versions. To move the web framework, change
both pins in `library/pyproject.toml` (inside `control-plane/pyproject.toml`'s bounds), then run
`uv lock` in `library`, every `services/<name>` and `backfills`, and every `apps/<name>` as
`docs/add-app.language.md` says.

As the service grows:

- The package is laid out layer-first or module-first (below). The `build-feature` skill and its
  `LANGUAGE.md` fill the layers in.
- `tests/` mirrors the package, with `stubs/` beside `conftest.py`, and an `__init__.py` in every
  directory. Follow `python-service-tests`.
- Every REST route declares an explicit `summary` and `tags`; `m compile-api` refuses a route
  without them. A route a person or agent calls is a tool: `openapi_extra=tool(name=...,
  description=..., who_may_call=(...), asks_first=...)` from `control_plane.presentation.tools`,
  with `who_may_call` matching the route's auth dependency. A route that removes or sends something
  declares `asks_first=True` and answers through `ConfirmationTokens.ask_first`: called with
  `{"confirmation": null}` it answers a preview and a token, then acts when called again with that
  token. A non-GET tool route honours `Idempotency-Key` without declaring it; declare
  `idempotent(at_most_once=True)` only on a route whose effect reaches outside. Pass each router to
  `create_server_app(routers=[...])`.
- Every stored aggregate is listed in `AGGREGATES` (where it lives depends on the layout, below),
  and the registry test holds it equal to `defined_aggregates(<name>_service)`. `m validate-data`
  reads the registry to find the collections it parses, so an aggregate missing from it is never
  checked against stored documents.

### Layer-first

The layout of a small service, and of the skeleton above:

```
services/<name>/<name>_service/
  domain/  application/  infrastructure/  presentation/
services/<name>/tests/
  domain/  application/  infrastructure/  presentation/  stubs/  conftest.py
```

- `AGGREGATES` is in `<name>_service/domain/aggregates/__init__.py`; the registry test is
  `tests/domain/test_aggregates_registry.py`.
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
  `[tool.importlinter]`: a `layers` contract with every module as a container, and per module
  `forbidden` contracts that keep it off the modules above and beside it and off the private parts
  of the modules below it. `service-modules-python` has the recipe.
  `m run-checks-backend` runs `lint-imports` in the service's environment for every service that
  declares `[tool.importlinter]`, and skips the rest.

`m init` loops over `services/*/pyproject.toml`. `m create-venv-<name>` recreates the environment
on its own; `m test-service-<name>` runs the suite with `SERVICE` set from the directory name.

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
| `infrastructure/cli/language/pyright.json` | Add an execution environment for the service: `{ "root": "services/<name>", "extraPaths": ["control-plane", "control-plane/.venv/lib/python3.13/site-packages", "library", "library/.venv/lib/python3.13/site-packages", "services/<name>/.venv/lib/python3.13/site-packages"] }`. |

The type checker reads the git-ignored `/pyrightconfig.json`, which `infrastructure/cli/_helpers/pyright_config.py`
composes from the root `pyproject.toml`'s `[tool.pyright]` and the slots' `pyright.json` files
whenever `m init` or the checks run. The rule for which file an entry goes in: the packages the
language ships, `library`, `backfills` and every service, are in
`infrastructure/cli/language/pyright.json`; everything else, `control-plane`, `internal/*` and every
backend app, is in the root `pyproject.toml`.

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
