## Service boundaries in Python services

`CommandPayload` subclasses live in `library/library/domain/commands/` and `EventPayload` subclasses in `library/library/domain/events/`; a service saves them through `ICommandDispatcher` and `IEventPublisher` from `library.domain.outbox`, inside the unit of work that changes the aggregate. A command names the deployable that executes it in `HANDLED_BY: ClassVar[Service | App]`.

A local projection of another service's data is an aggregate under the consuming service's `domain/projections/` (in a module-first service, `shared/domain/projections/`), written only by that service's listeners for the owning service's events.

A claim check carries the path of an immutable object the publisher wrote through its own `IBlobStore`; the consumer reads that one object and never lists the publisher's bucket.

Red flags, never correct:

- `httpx`, `requests`, or `aiohttp` imported anywhere under `services/<svc>/` outside an `infrastructure/services/<name>/` third-party client.
- A factory in `presentation/dependencies/` that builds a client for another service.
- `from users_service...` inside `notes_service`, or any other import of another service's package.
- A document store, blob store, or cache opened through the cloud provider with `service=` naming another service, or on a collection, prefix, or key another service writes.
- A route's use case that waits for a reply event.
- A projection saved by anything but a listener.
