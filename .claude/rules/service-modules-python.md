---
paths:
  - "services/*/*/**/*.py"
  - "services/*/pyproject.toml"
---

## Module-first Python services

The import-contract checker is [import-linter](https://import-linter.readthedocs.io/), and a service's contracts live in `[tool.importlinter]` of `services/<svc>/pyproject.toml`. A layer-first service such as `notes` declares no contracts and does not depend on `import-linter`.

### Declaring the contracts

A module-first service adds `"import-linter>=2.17"` to its `[dependency-groups] dev`, then declares the contracts below, written out for two modules, `<lower>` and `<higher>` (which builds on `<lower>`), plus `shared` and the root `presentation/`:

```toml
[tool.importlinter]
root_package = "<svc>_service"

[[tool.importlinter.contracts]]
name = "Each module is layered: presentation, infrastructure, application, domain"
type = "layers"
layers = ["(presentation)", "(infrastructure)", "(application)", "(domain)"]
containers = ["<svc>_service.shared", "<svc>_service.<lower>", "<svc>_service.<higher>"]

[[tool.importlinter.contracts]]
name = "shared imports no module"
type = "forbidden"
source_modules = ["<svc>_service.shared"]
forbidden_modules = ["<svc>_service.<lower>", "<svc>_service.<higher>", "<svc>_service.presentation"]

[[tool.importlinter.contracts]]
name = "<lower> imports only the modules it builds on"
type = "forbidden"
source_modules = ["<svc>_service.<lower>.domain", "<svc>_service.<lower>.application", "<svc>_service.<lower>.infrastructure"]
forbidden_modules = ["<svc>_service.<higher>", "<svc>_service.presentation"]

[[tool.importlinter.contracts]]
name = "<lower>'s presentation imports only the modules it builds on"
type = "forbidden"
source_modules = ["<svc>_service.<lower>.presentation"]
forbidden_modules = ["<svc>_service.<higher>"]
allow_indirect_imports = true

[[tool.importlinter.contracts]]
name = "<higher> imports only the modules it builds on"
type = "forbidden"
source_modules = ["<svc>_service.<higher>.domain", "<svc>_service.<higher>.application", "<svc>_service.<higher>.infrastructure"]
forbidden_modules = ["<svc>_service.presentation"]

[[tool.importlinter.contracts]]
name = "<higher> reaches other modules only through their public surface"
type = "forbidden"
source_modules = ["<svc>_service.<higher>"]
forbidden_modules = [
    "<svc>_service.<lower>.infrastructure",
    "<svc>_service.<lower>.presentation",
    "<svc>_service.<lower>.application.*.use_cases",
    "<svc>_service.<lower>.application.*.dtos",
]
allow_indirect_imports = true
```

- **Each module is layered**: one `layers` contract with every module and `shared` as containers. Parenthesised layers are optional, so a module may omit a layer it has no code in.
- **`shared` imports no module**: `shared` is forbidden every module and the root `presentation`.
- **A module imports only the modules it builds on**: for every module `M`, a contract whose sources are `M`'s `domain`, `application` and `infrastructure` and whose forbidden modules are every module above or beside `M` in the DAG, and `<svc>_service.presentation`. List only the layers `M` has.
- **A module's presentation imports only the modules it builds on**: for every module `M` with a `presentation/` and a module above or beside it, a contract whose source is `M.presentation` and whose forbidden modules are every module above or beside `M`, with `allow_indirect_imports = true`. The direct import of the root `presentation/` (its dependency factories and request helpers) is allowed, and so is everything the root ring reaches in turn; a direct import of a higher or sibling module is not. The top module of the DAG needs no such contract.
- **A module reaches another only through its public surface**: for every module `M` that builds on another, a contract whose source is all of `M` and whose forbidden modules are, for each module `L` it may import, `L.infrastructure`, `L.presentation`, `L.application.*.use_cases` and `L.application.*.dtos`, with `allow_indirect_imports = true`, since `L`'s application services reach its own use cases. When `L` keeps its use cases directly under `application/`, forbid `L.application.use_cases` as well. `L.domain`, `L.application.services` and `L.application.dtos` stay importable.
- Modules beside each other (neither builds on the other) forbid each other in both directions. When modules are grouped (`<group>/<module>/`), the module paths carry the group segment and a group's modules forbid the groups above or beside it the same way.
- Every source module a contract names must exist as a package, or `lint-imports` fails before checking anything; a forbidden wildcard that matches nothing is fine.
- `allow_indirect_imports` appears on the presentation and public-surface contracts only. Never add `ignore_imports`, and never add `allow_indirect_imports` elsewhere, to get a contract to pass.

### What runs it

`m run-checks-backend` (and `m run-checks`) runs `lint-imports` from the service's directory, in its environment, for every `services/*/pyproject.toml` with a `[tool.importlinter]` section, and fails when any contract is broken. Run it alone with `cd services/<svc> && uv run lint-imports`.

### Registry and root presentation

- `AGGREGATES` lives in `<svc>_service/presentation/registry/aggregates.py`, the composition ring that may import every module; a layer-first service keeps it in `<svc>_service/domain/aggregates/__init__.py`. `m validate-data` reads it from either place.
- `[project.scripts]` point at the root `presentation/`: `run-server-rest` at `<svc>_service.presentation.servers.rest.app:main`, the executor and listener pools at `<svc>_service.presentation.pools.*`. A job may live in its module: `run-job-<name> = "<svc>_service.<module>.presentation.jobs.<name>:main"`.

### Tests

Tests mirror the source, module and group segments included: `services/<svc>/tests/<module>/domain/aggregates/test_<name>.py`, `tests/<module>/application/<feature>/use_cases/test_<verb>.py`. Every test directory has an `__init__.py`, so two modules' `test_routes.py` do not collide. `tests/stubs/` and `conftest.py` stay at the root of `tests/`; the registry test sits at `tests/presentation/registry/test_aggregates.py` and asserts `set(AGGREGATES) == defined_aggregates(<svc>_service)`.
