---
paths:
  - "services/*/*/**/domain/aggregates/**/*.py"
  - "services/*/*/**/domain/projections/**/*.py"
  - "services/*/*/**/application/**/*.py"
---

## A hot aggregate carries only what every write needs

Each aggregate is one document in the document store, rewritten whole on every save. An aggregate saved while a person waits, or many times per minute (on every model step, on every push, on every scheduled sync), pays for every byte it carries on every write. A field that serves a rare path (a search, an admin view, a preview, a history) or that nothing reads after a phase ends does not belong on it.

### What to keep off a hot aggregate

- **Vectors.** An embedding serves a search that runs rarely. It lives on a write-once aggregate that names the hot one by id, so the search runs over those, never over the hot aggregate.
- **Payloads nothing reads later.** A model's or a tool's raw output is needed only while the step waits; once the step ends, keep the result the domain needs and drop the rest.
- **Progress of background work.** Progress lives on the aggregate the work is for, and is read when it is shown, so a long-running job never rewrites the aggregate a person is editing.
- **Settled items in an unbounded list.** Delivered pushes, closed requests, finished runs: drop them when they settle, or move them to their own document, so the list stays bounded by what is open.

### What stays

A field read on most of the paths that write the aggregate: an open step's pending work, a status while it is open, an embedding that is the aggregate's main search key when the aggregate itself is written rarely.

### Before saving, ask

- Is this aggregate rewritten on a request path a person waits on, or on a schedule?
- Does any heavy field on it serve a path that runs less often than the aggregate is written?
- Does any list on it grow without bound, or keep items nothing reads once settled?
- Does the scheduled or per-step save change anything, or could it be skipped when nothing changed?

### Review checklist

- A vector field on an aggregate saved more often than it is searched.
- A string or blob kept past the phase that reads it.
- A collection of per-member, per-step, or per-item records that is never pruned.
- A save in a loop that runs when the aggregate is unchanged.
