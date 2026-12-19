# Python test paths and fakes

- A service's suite is `services/<svc>/tests/`, run with `m test-service-<svc>`. In a module-first service the test sits under the owning module's segment, `services/<svc>/tests/<module>/...` (or `<group>/<module>/`), mirroring `services/<svc>/<svc>_service/<module>/...`; a layer-first service such as `notes` has no module segment. `python-service-tests` is the full convention.
- An aggregate's rule: `tests/[<module>/]domain/aggregates/test_<name>.py`, building the aggregate from the stored values with `model_validate`.
- A flow across use cases: `tests/[<module>/]application/<feature>/use_cases/test_<verb>.py`, over `InMemoryRepository` subclasses in `tests/stubs/`, `FakeUnitOfWork`, `FakeCommandDispatcher` and `FakeEventPublisher` from `library/library/_testutils/`, and `FakeUsersClient` from `control-plane/control_plane/_testutils/`. Assert on `repository.published_commands` and `published_events` for the hand-off to the next step.
- A payload from an external system: `tests/[<module>/]infrastructure/services/<name>/`, feeding the payload the product received.
- A route's request or response: `tests/presentation/servers/rest/routers/<feature>/test_routes.py`, or in a module-first service `tests/<module>/presentation/routers/<feature>/test_routes.py`.
- A stored document that no longer parses: `m validate-data -- --service <svc> --organization-id <id>` names the document and the failing field; the test builds the aggregate from that document.
- A kernel step (outbox, repository, auth, triggers): `library/tests/`, run with `m test-library`.
