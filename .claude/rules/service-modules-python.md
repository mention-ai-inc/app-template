---
paths:
  - "services/*/*/**/*.py"
  - "services/*/pyproject.toml"
---

## Module-first Python services

The import-contract checker is [import-linter](https://import-linter.readthedocs.io/), and a service's contracts live in `[tool.importlinter]` of `services/<svc>/pyproject.toml`. A layer-first service such as `notes` declares no contracts and does not depend on `import-linter`.

### Declaring the contracts

A module-first service adds `"import-linter>=2.17"` to its `[dependency-groups] dev`, then declares:

```toml
[tool.importlinter]
root_package = "<svc>_service"

[[tool.importlinter.contracts]]
name = "Each module is layered: presentation, infrastructure, application, domain"
type = "layers"
layers = ["(presentation)", "(infrastructure)", "(application)", "(domain)"]
containers = [
    "<svc>_service.shared",
    "<svc>_service.<lowest module>",
    "<svc>_service.<higher module>",
]

[[tool.importlinter.contracts]]
name = "Modules import down the DAG"
type = "layers"
layers = [
    "<svc>_service.presentation",
    "<svc>_service.<higher module>",
    "<svc>_service.<lowest module>",
    "<svc>_service.shared",
]

[[tool.importlinter.contracts]]
name = "A module reaches another only through its domain, application services and DTOs"
type = "forbidden"
source_modules = ["<svc>_service.<higher module>"]
forbidden_modules = [
    "<svc>_service.<lowest module>.application.<feature>.use_cases",
    "<svc>_service.<lowest module>.infrastructure",
    "<svc>_service.<lowest module>.presentation",
]
```

- The first contract lists every module (and `shared`) as a container; parenthesised layers are optional, so a module may omit a layer it has no code in.
- The second lists the root `presentation/` first, then the modules from the top of the DAG down, `shared` last. Modules that may not import each other sit on one line separated by ` | `; when modules are grouped (`<group>/<module>/`), add a layers contract for the groups and one per group for its modules.
- A `forbidden` contract per pair that needs one keeps a module's use cases, infrastructure and presentation private. Every module a contract names must exist as a package, or `lint-imports` fails before checking anything.
- Never add `ignore_imports` or `allow_indirect_imports` to get a contract to pass.

### What runs it

`m run-checks-backend` (and `m run-checks`) runs `lint-imports` from the service's directory, in its environment, for every `services/*/pyproject.toml` with a `[tool.importlinter]` section, and fails when any contract is broken. Run it alone with `cd services/<svc> && uv run lint-imports`.

### Registry and root presentation

- `AGGREGATES` lives in `<svc>_service/presentation/registry/aggregates.py`, the composition ring that may import every module; a layer-first service keeps it in `<svc>_service/domain/aggregates/__init__.py`. `m validate-data` reads it from either place.
- `[project.scripts]` point at the root `presentation/`: `run-server-rest` at `<svc>_service.presentation.servers.rest.app:main`, the executor and listener pools at `<svc>_service.presentation.pools.*`. A job may live in its module: `run-job-<name> = "<svc>_service.<module>.presentation.jobs.<name>:main"`.

### Tests

Tests mirror the source, module and group segments included: `services/<svc>/tests/<module>/domain/aggregates/test_<name>.py`, `tests/<module>/application/<feature>/use_cases/test_<verb>.py`. Every test directory has an `__init__.py`, so two modules' `test_routes.py` do not collide. `tests/stubs/` and `conftest.py` stay at the root of `tests/`; the registry test sits at `tests/presentation/registry/test_aggregates.py` and asserts `set(AGGREGATES) == defined_aggregates(<svc>_service)`.
