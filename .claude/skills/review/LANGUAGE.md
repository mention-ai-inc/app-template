# Python review standards

## Tests

- Test paths mirror source paths, module and group segments included in a module-first service (`services/<svc>/tests/<module>/application/...`); tests use `async def` without a decorator.
- Helpers and builders use double-underscore names and live at the bottom.
- Call records use `NamedTuple`; avoid `object`, broad `Any`, and dictionary-shaped records.
- Cross-service fakes live in `library/library/_testutils` and `control-plane/control_plane/_testutils`; service-specific stubs live in `tests/stubs`.
- Do not add type-ignore directives merely to make a test pass.
- `python-service-tests` is the full convention.

## Rules

- `aggregate-public-api`, `llm-value-objects`, `python-service-tests`, `presentation-dependency-factories`, and the `*-python` companions of the layer-neutral rules (`unit-of-work-scope-python`, `read-models-python`, `service-boundaries-python`, `service-modules-python` among them) apply alongside them.
- A class passed to `Depends(...)` is a must-fix: FastAPI reads its `__init__` and the route fails with a 422 at runtime.
- In a module-first service, an import that `lint-imports` would reject, a new or widened `ignore_imports` entry in `[tool.importlinter]`, or a new module missing from the contracts is a must-fix.
- A stored aggregate missing from `AGGREGATES` is a must-fix: its registry test fails and `m validate-data` never reads its documents.
- A field reported with `logfire` beside `add_log_context`, or words a withheld route takes in its path or query, is a must-fix (`logging-python`).

## Verification

- `m test-service-<svc>`, `m test-library`, `m test-backfills` as the diff requires, then `m run-checks-backend` (pyright, ruff, and `lint-imports` for every service with import contracts).
