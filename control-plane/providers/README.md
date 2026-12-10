# Provider slot

`control-plane` declares ports and never imports a cloud. Each cloud's adapters are a distribution
of their own in this directory, depending on `control-plane` and on that cloud's SDKs, so
`control-plane/pyproject.toml` — a `main` file a cloud branch may not edit — stays free of them.

```
control-plane/providers/<cloud>/
  pyproject.toml                    name "control-plane-provider-<cloud>", package control_plane_provider_<cloud>
  control_plane_provider_<cloud>/   the adapters
  tests/                            the distribution's own suite
```

A provider is selected by what is installed, not by configuration. Each distribution registers
itself:

```toml
[project.entry-points."acme.cloud_provider"]
<cloud> = "control_plane_provider_<cloud>.provider:PROVIDER"
```

`control-plane/control_plane/providers/registry.py` resolves that group with `importlib.metadata`.
With nothing installed it falls back to the built-in `local` provider; with exactly one installed it
uses that one; with more than one, `CLOUD_PROVIDER` says which.

Everything that installs a Python environment loops over this directory and installs whatever it
finds — `infrastructure/cli/env-setup/install-cloud-providers` (editable, so provider edits are
live in every dependant), `infrastructure/docker/services/Dockerfile`, and
`infrastructure/docker/admin/Dockerfile`. Every one of those loops is a no-op on `main`, where
this directory holds only this file, and installs exactly one provider on a cloud branch.

Adding a cloud means adding a directory here on that cloud's branch. `docs/ports-and-adapters.md`
section 4 has the full rationale, and the conformance suite under
`control-plane/tests/application/ports/conformance/` is the definition of done.

## What a provider implements

Every port in `control-plane/control_plane/application/ports/`, plus the persistence contracts in
`docs/ports-and-adapters.md` section 9: `IDocumentStore.create` (one atomic create if absent, never
inside a unit of work), `exists(..., uow=...)` recording absent reads so a block's write never
overwrites a document created after it looked (inside a unit of work, create-if-absent is `exists`
then `set`; which racing contender loses is the backend's choice), `query_fields`, the `ttl` field stored
in the backend's native expiry form, and `ITaskQueue.add_task(..., name=...)` de-duplicating named
tasks, delayed or not. The checklist at the end of that section says what each one takes on each cloud.

A provider's own suite runs the shared conformance classes against its `ProviderUnderTest`. The
classes that check the contracts above are `TestCreateIfAbsent`, `TestFieldQuery` and `TestExpiry`
(`test_document_store.py`), `TestAbsentReads` and `TestAfterCommit`
(`test_transactions.py`), and `TestNamedTasks` (`test_task_queue.py`). `TestExpiry` needs the
provider's `ExpiryProbe` and fails without one.
