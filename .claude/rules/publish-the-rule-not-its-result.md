---
paths:
  - "control-plane/control_plane/**/*.py"
  - "library/library/**/*.py"
  - "services/*/*/**/*.py"
---

## Publish the rule, not its result

State that many aggregates depend on, such as who may see a shared folder, which team a member belongs to, or how an integration is restricted, lives only in the aggregate that owns it. When it changes, that aggregate publishes its whole new state as one event, and every reader works the result out when it reads.

Never copy a result computed from such state onto each aggregate it affects. A copied result turns one change into a rewrite of everything it covers: restricting a folder rewrites every note in it, and every record derived from them in each service that copied it again. It also goes stale the moment the state it was computed from changes in a way nobody re-ran the copy for.

### The shape

- **The owner publishes its state, whole.** When a folder's access changes, the folder adds one event carrying its full access and when it changed, so a consumer that receives two out of order keeps the newer.
- **Each dependent carries only what is its own.** A note carries where it sits and its own restriction, never who may see it.
- **Readers evaluate.** One function in the shared kernel decides, so the owning service and every consumer agree. A consumer keeps a projection of the owners' events and evaluates against it.
- **A preview counts; it does not write.** "How many notes does this widen" is computed by evaluating before and after, not by rewriting anything.

### When copying is right

A value that changes only when the aggregate holding it changes is not a copy: a note's own restriction. Copy across aggregates only when the result is immutable once computed, such as a content-addressed claim check.

### Review checklist

- Does a change to one aggregate trigger a command or loop that rewrites many others with a value derived from it? Publish the owner's state instead.
- Does an event carry a result (who may see, a resolved member set) where it could carry the inputs?
- Does a consumer store that result per item, where it could project the owner's state and evaluate?
