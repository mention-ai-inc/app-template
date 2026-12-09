## Services never call each other synchronously

A service never makes a synchronous call to another of our services (REST, gRPC, a generated or hand-rolled client, an import of its package), and never reads another service's storage: its document collections, buckets, cache keys, or vector or graph indexes. Services communicate only through the commands and events in the shared kernel's domain `commands` and `events` packages; the language companion names their paths.

- **Commands** tell another service to do something. The caller saves one through `ICommandDispatcher`; the outbox dispatches it to the owning service's executor, and any outcome comes back as an event, never as a return value.
- **Events** tell everyone that something happened. The publisher saves one through `IEventPublisher`; interested services consume it in a listener and update their own state.

Both are saved in the same unit of work as the aggregate change that caused them, so they are delivered if and only if the change commits.

Calls to external systems (the identity provider, a model provider, a third-party API) are not service-to-service calls and are unaffected. Web, mobile and MCP clients calling service routes are client-to-service traffic and are expected.

### A synchronous need is a boundary signal

When a service seems to need another's data or behaviour while a request waits, the boundary is drawn in the wrong place. The same test applies one level down in `unit-of-work-scope`: two aggregates that must change together are one aggregate. Resolve the need with the first of these that fits:

1. **Background work: command and reply.** Nobody is waiting, so the caller sends a command and reacts to the event that answers it.
2. **Small, slow-changing data: a local projection.** The owning service publishes events; the consumer keeps its own read model of what it needs (names, ownership, access policy), rebuilt from those events. The projection is never a second source of truth and is never written by anything but its event handlers.
3. **Large or fast-changing data on a request path: move the capability.** If a request needs retrieval over another service's index, or a decision over state another service owns, the capability belongs in that service. Do not replicate an index, and do not make a person's request wait on a command-and-reply round trip over the message bus.

If none of these fits, raise it with the user as a boundary question before writing code. Do not add a synchronous call as an exception.

### Clients compose; services do not

A screen or tool that shows data from several services fetches from each service itself. A client calling several services is composition, not coupling. Never add an endpoint to one service that gathers another service's data for a client.

### Claim checks are not shared storage

A message whose body is too large for the bus may carry a reference to an **immutable** object the publisher wrote, for the consumer to read once. Content-addressed or write-once objects only; anything the publisher may later change, or that both services read as live state, is shared storage and is not allowed.

A service's own immutable snapshots of its own state, read by that service's own instances, are not shared storage either: one service reading what it wrote. Another service still never reads them.

### Review checklist

- Does any service construct a client for, import the package of, or call a URL of another of our services?
- Does any infrastructure code open another service's collection, bucket, cache key, or index?
- Does a request path wait on a reply event?
- Does a projection get written by anything other than its event handlers?
- Does a new route exist only for another service to call? It should be an executor, and its caller should send a command.
