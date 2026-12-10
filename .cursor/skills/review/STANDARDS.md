# Review standards

Use this checklist selectively. Applicable project rules are authoritative.

## Application

- Use cases do not depend on other use cases.
- All reads precede writes inside `unit_of_work()`, including across loop iterations.
- External calls stay outside a unit of work where possible.
- Services never call each other synchronously. Cross-service work uses commands (`ICommandDispatcher`) and events (`IEventPublisher`) only; any REST, gRPC, or client call from one service to another is a must-fix, wherever it appears.
- Webhooks acknowledge quickly; LLM and retrieval work runs asynchronously.
- `add_log_context` records guard reasons, outcomes, identifiers once, and aggregate counts once. It never logs secrets, raw PII, LLM payloads, or per-item loop state.
- Extract an application service only when multiple callers need it.
- A unit of work loads, changes, and saves one aggregate; other aggregates change through events or commands. Model calls and external calls happen outside the block, and the block re-reads the aggregate before applying their result (`unit-of-work-scope`).
- Every listener and executor is safe to run twice with the same message; a listener that loops over a growing set of aggregates should be a command.
- A use case never raises a rule the aggregate could state, and never computes a decision from one aggregate's fields (`layer-responsibilities`).
- In a module-first service, each file sits in the module that owns the aggregate it changes, and no import reaches a higher module or another module's private use cases, infrastructure or presentation; the import contracts gain no ignore entries (`service-modules`).

## Domain

- Use a bare `status` enum for a simple lifecycle. Use a `state` value object only when status, timestamp, and error form one async-workflow snapshot.
- Aggregate, entity, event, and command fields have no schema defaults for backward compatibility; migrate stored data instead.
- Domain side effects use aggregate events and commands.
- An aggregate saved on a request path or a schedule carries no vector, payload, progress, or settled list it does not need on every write (`hot-aggregates-stay-light`).
- State many aggregates depend on is published whole by its owner; no command or loop copies a result derived from it onto each dependent (`publish-the-rule-not-its-result`).
- A field holding an ID ends in `_id`; the aggregate's own identity is `id` (`id-field-names`).
- Aggregates, value objects, events, commands, and fields use the terms in `docs/product/glossary.md`, never synonyms (`glossary`).

## Infrastructure and presentation

- LLM response models emit domain value objects directly and normalize through validators.
- `quick_get` is a deliberate non-transactional escape hatch, not a convenience.
- HTTP clients serve external APIs and OAuth, not internal orchestration.
- Routes, executors, listeners, and jobs stay thin and delegate to one use case.
- New executors, listeners, and triggers are registered in their pool module under `presentation/pools/`, under the name Terraform routes to.
- User-scoped cross-service calls use the established impersonation-token flow.
- No infrastructure code opens another service's collection, bucket, cache key, or index (`service-boundaries`).
- A new or changed query that needs a declared index ships with the declaration (`query-indexes`).
- Every dependency an entry point receives is built by a factory returning an interface; `LANGUAGE.md` names the framework trap.
- Read DTOs carry only what a screen or tool acts on: no pipeline state enums, error strings, or unprojected domain value objects (`read-models`).

## Tests

- Query stubs do not share repository state, which would make tests tautological.
- Unit-of-work loops are tested with at least two aggregates.
- Assert state, events, commands, and fake calls as appropriate.
- Language-specific layout and typing conventions are in `LANGUAGE.md` when it exists beside this file.

## Frontend

- Use project aliases, generated API types, and existing query or mutation hooks.
- Keep page-only components local and reusable components at the project component root.
- Do not add ad hoc query logic to pages.
- Review presentation against the agreed decisions in `docs/product/design.md`; do not enforce the scaffold's appearance or feedback patterns as product requirements.
- Check loading, empty, error, pending, disabled, and responsive states.
- Backend API changes regenerate clients with `m compile-api`.
- Clients render only what the DTO carries; a label map or chip for a value the user cannot act on means the field should not have travelled (`read-models`).
- Every user-visible string states a fact or an action the user needs on that screen (`ui-copy`).
- Mobile changes also follow the `mobile-frontend` skill.
- Web changes also follow the `web-frontend` skill.

## Reporting

- A change that works around a shared helper, kernel function, or false premise instead of fixing it there is named as such, with what it leaves broken (`no-silent-workarounds`).
- A pull request that changes what the mobile app ships carries the `mobile` label and raises `expo.version`; work that needs its own backend before merge has an issue labelled `needs-feature-environment` (`pull-request-labels`).

## Comments

- Do not add explanatory or narrating code comments. Allow only required tool directives, shebangs, and equivalent machine-readable pragmas.

## Common severity

| Finding | Severity |
| --- | --- |
| Read-after-write, use-case dependency, unsafe synchronous handler work | Must fix |
| Synchronous service-to-service call (REST, gRPC, imported client) instead of a command or event | Must fix |
| Missing executor/listener pool registration or broken API contract | Must fix |
| Transaction spanning aggregate types, slow call inside a unit of work, read of another service's storage, class passed as a dependency | Must fix |
| Upward import between modules, or a new ignore entry in a service's import contracts | Must fix |
| A workaround built beside a shared mechanism without the user choosing it | Must fix |
| Missing migration, missing index declaration, risky test gap, tautological stub, DTO leaking pipeline state | Should fix |
| Redundant value-object conversion or minor naming drift | Nit |
