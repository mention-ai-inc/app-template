---
paths:
  - "services/*/*/**/*.py"
  - "services/*/pyproject.toml"
---

## A large service is split into modules that import one way

A service starts layer-first: `services/<svc>/<svc>_service/<layer>/…`, with the onion layers (`presentation > infrastructure > application > domain`) at the top of the package. The `notes` sample is laid out this way, and a small service stays so.

When a service grows past about ten aggregates, or its use cases fall into subdomains that rarely touch, lay it out module-first: one folder per subdomain, the layers inside each, and imports between modules forming one directed acyclic graph (a DAG) that an import-contract checker enforces.

```
services/<svc>/<svc>_service/
  shared/              what every module may use: projections of other services' data, value types several modules use, commands sent up the DAG
  <module>/            domain/  application/  infrastructure/  presentation/
  <group>/<module>/    the same, when modules are grouped one level up
  presentation/        the composition ring: pools, the REST app, the router index, dependency factories
```

Each module is itself layered, and every layer rule (`layer-responsibilities`, `unit-of-work-scope`, `read-models`, …) applies inside it exactly as it does in a layer-first service. Modules may be grouped one level up (`<group>/<module>/`) when the groups themselves form layers; the contracts then enforce the groups as well as the modules.

### What a module may import

- **The shared kernel**: the control plane and the library, as any service may.
- **`shared`**, which imports no module.
- **The modules below it in the DAG**, and what those may import in turn. Never a module above it or beside it.

The service's import contracts list the modules in DAG order and say which each may import. They live with the service's dependency manifest; the language companion names the checker and the manifest section, and the backend checks run it for every service that declares contracts. A layer-first service declares none.

### Rules

- **A module imports another only through its public surface**: its `domain/`, its application services, and its application DTOs. Its use cases, its feature DTOs, its `infrastructure/` and its `presentation/` are private. A use case that needs another module's orchestration depends on that module's application service. Everything in `shared` is public.
- **`shared` imports no module.** Something a lower module and a higher one both need moves down to the lowest module that owns it, or to `shared` when no module does. `shared` holds no aggregate that one module's invariants change.
- **A command lives in the module that executes it**, next to its executor, unless a lower module sends it: a command sent up the DAG lives in `shared/domain/`, with the value objects it carries, and its executor stays in its module. The lower module names the command and nothing else of the higher module: never its aggregate, repository or other value objects.
- **A use case that changes aggregates of two modules lives in the higher one**, with its executors and listeners.
- **A lower module that must read a higher module's records defines the shape it reads and an interface for it**, and the higher module implements it; the root `presentation/` wires them.
- **Module presentation registers on the root.** A module's executors, listeners and routes are defined in `<module>/presentation/` and registered in the root `presentation/` pools and router index, under the same bare names Terraform routes to.
- **No exemptions in the contracts.** A needed upward import is a design problem: redesign it by one of the rules above, or raise it with the user. Never add an ignore entry to make the checker pass.
- **Tests sit outside the contracts** and mirror the source, group and module segments included: `services/<svc>/tests/<module>/domain/aggregates/…`.

Moving code between modules changes no stored data or queue: commands, events and collections are keyed by class name, and Terraform keys executors and listeners by bare name. Keep class names unchanged when moving.

### Choosing a module for new code

1. **Code that changes an aggregate** goes in the module that owns that aggregate.
2. **A new aggregate** goes in the module whose existing aggregates it changes with, provided every module that reads it or that it must react to stays on the right side of the DAG.
3. **A read that spans modules** lives in the highest module it reads, or is composed in the root `presentation/` when it serves one client screen.
4. **Every reaction the change adds** is checked against the DAG: down is a command in the receiving module, up is a command in `shared`.
5. **When no module fits**, or the obvious one would need an upward import, raise it with the user before writing code. Put nothing in `shared` to escape the DAG but a command sent up and what it carries.

### Adding a module

1. Create `<module>/` with the layers it needs, and its tests under the same segments in `tests/`.
2. Add it to the service's import contracts at its place in the DAG, naming what it may import.
3. Register its executors, listeners and routes in the root `presentation/`.
4. Run the backend checks; the contracts must pass with no ignore entries.

Splitting a layer-first service into modules is its own change: move code without renaming classes, add the contracts, and change nothing else in the same commit.

### Review checklist

- Does each new file sit in the module that owns the aggregate it changes?
- Does any import reach a module the importing module may not import, or another module's private use cases, infrastructure or presentation?
- Does a lower module import a type from a higher module, other than a command in `shared`?
- Does the change add or widen an ignore entry in the contracts?
- Did something move into `shared` only to get past the DAG?
- Does a module's executor, listener or route reach the root pools and router index?
