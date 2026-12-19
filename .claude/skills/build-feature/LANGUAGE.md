# Python backend

The backend is Python. `library/` is the kernel distribution (import root `library`) on top of the control plane (`control-plane/control_plane`); each service is `services/<svc>/` with package `<svc>_service`; migrations live in `backfills/`. Beside the layer-neutral rules, `aggregate-public-api`, `python-service-tests`, `llm-value-objects`, `presentation-dependency-factories` and the `*-python` companion rules apply.

## Where a path starts

The paths below are relative to the package root of the layer they name. In a layer-first service such as `notes` that is `services/<svc>/<svc>_service/`, and tests sit under `services/<svc>/tests/`. In a module-first service it is the owning module, `services/<svc>/<svc>_service/<module>/` (or `<group>/<module>/`), and tests sit under `services/<svc>/tests/<module>/`; place the code by `service-modules` and declare the module's imports by `service-modules-python`. The root `presentation/` (pools, the REST app, the router index, dependency factories that wire modules together) stays at `<svc>_service/presentation/`.

## Domain

- Aggregates at `domain/aggregates/<name>/aggregate.py`, extending `Aggregate` from `library.domain.aggregates`, with `value_objects.py` beside them. Follow `aggregate-public-api`.
- Every stored aggregate is listed in `AGGREGATES`: in `<svc>_service/domain/aggregates/__init__.py` in a layer-first service, in `<svc>_service/presentation/registry/aggregates.py` in a module-first one. A registry test asserts it equals `defined_aggregates(<svc>_service)` from `library._testutils.aggregates` (`tests/domain/test_aggregates_registry.py` in `notes`), and `m validate-data` reads it.
- Cross-service identifiers, events, and commands in `library/library/domain/value_objects/`, `events/`, and `commands/`. A command's `HANDLED_BY` names the `Service` or `App` member that executes it.
- Domain services (stateless logic over several aggregates) in `domain/services/`; projections of another service's data in `domain/projections/` (`shared/domain/projections/` in a module-first service).
- `DomainError` comes from `control_plane.domain.errors`.
- Domain tests at `tests/[<module>/]domain/aggregates/test_<name>.py`.

## Domain interfaces

- Repository protocols in `domain/repositories.py`, extending `IRepository` from `library.domain.repositories`; `quick_get` is the non-transactional read for the hoisted-call shape in `unit-of-work-scope-python`.
- Capability protocols in `domain/interfaces/<name>.py`, one `Protocol` per capability, taking and returning domain value objects.

## Application

- Use cases at `application/<feature>/use_cases/<verb>.py`. DTOs in `application/<feature>/dtos.py`, the query service protocol in `queries.py`, application services under `application/<feature>/services/`.
- `add_log_context` from `control_plane.logs`, and nothing else, reports a field about the request (`logging-python`).
- Tests at `tests/[<module>/]application/<feature>/use_cases/test_<verb>.py`, using stubs from `tests/stubs/` and the fakes in `library/library/_testutils/` and `control-plane/control_plane/_testutils/`. Follow `python-service-tests`.

## Infrastructure and presentation

- Persistence at `infrastructure/persistence/<name>.py`. Query services at `infrastructure/queries/<name>.py`.
- External services at `infrastructure/services/<name>/` with `service.py` and `models.py`. LLM-backed ones follow `llm-value-objects`.
- Dependency wiring in `presentation/dependencies/`: `repositories.py`, `queries.py`, `infrastructure_services.py`, and `use_cases/<feature>.py` with one `get_<verb>_use_case` per use case. Every factory returns the interface, never the class (`presentation-dependency-factories`).
- REST routes in `presentation/servers/rest/routers/<feature>/routes.py`, or in a module-first service `<module>/presentation/routers/<feature>/routes.py` (a module has no `servers/`: the REST app is the root ring's), with their models beside them; a route a person or agent calls declares `openapi_extra=tool(...)` from `control_plane.presentation.tools`, with `who_may_call` matching its auth dependency, as `list_notes` does, and `asks_first=True` with `ConfirmationTokens.ask_first` when it removes or sends something, as `remove_note` does. A route whose words no log may keep merges in `withheld_words()` and takes those words in its body; an entrypoint does the same with `withholding_words(...)` (`logging-python`). Listeners in `presentation/listeners/`, executors in `presentation/executors/`, jobs in `presentation/jobs/`. In a module-first service each module's routers, executors and listeners are registered in the root `presentation/` pools and router index.
- Commands are `[project.scripts]` entries in `services/<svc>/pyproject.toml`: `run-server-rest`, `run-pool-<name>`, `run-job-<name>`.
- Route tests at `tests/presentation/servers/rest/routers/<feature>/test_routes.py`, or in a module-first service `tests/<module>/presentation/routers/<feature>/test_routes.py`.

## Checks

- `m test-service-<svc>` and `m test-library` run the suites; `m run-checks-backend` runs pyright, ruff, and `lint-imports` for every service with import contracts. Pyright must report 0 errors on every package touched, pre-existing ones included.
