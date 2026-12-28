# Ports and adapters

`docs/cloud-providers.md` splits the repository into a language-free, cloud-free `main`, one branch
per backend language and one per cloud, and names the rule that keeps them mergeable: a branch adds
files, it never edits a file `main` also has. When this document was written the deploy-time slots
already obeyed it. The application code did not.

`library/library/infrastructure/` used to import Firestore, Pub/Sub, and Cloud Tasks from generic
classes that every cloud needs — `repository.py`, `unit_of_work.py`, `outbox.py`, the trigger
modules. Those files are on `main`. A second cloud would have to edit them, which the one rule
forbids. This document is the plan for moving the provider out from under them.

Nothing here is Terraform. This work lands entirely on `main` (except its last step) and merges
outward, and it is the prerequisite for `cloud/aws` and `cloud/azure` being anything but a checklist.

**Status: done.** The ports exist, four providers satisfy them — `local` on `main`, and one on each
cloud branch — the generic classes resolve through a registry rather than naming a cloud, each
provider is a distribution of its own under `control-plane/providers/`, and one behavioural suite
holds them all to the same contract. Stage 6 moved every provider off `main` onto the branch that
deploys it, so `main` now resolves `local` with nothing installed and no configuration.

Admin followed in a pass of its own, so `main` now carries no Google import at all. A later pass
split the language-neutral part of the kernel out of `library` into `control-plane`
(`control-plane/control_plane`): the ports, the domain primitives, the audit model, the FastAPI
scaffolding, the registry and the `local` provider now live there and stay on `main`, while the
rest of `library` — the generic repository, the outbox, the triggers, the LLM slice — moved to the
`lang/python` branch with the services. Paths below that name `library/library/...` for something
in the first group are historical; `docs/cloud-providers.md` is the reference for the result, and
this document records how it was arrived at and why.

## 1. What is coupled

Roughly 3,450 lines. What matters is not the volume but which of three groups a file is in.

| Group | Files | Lines | What to do |
| --- | --- | --- | --- |
| Adapters already | `infrastructure/cloud/*.py`, `persistence/firestore.py`, `persistence/firestorage.py` | ~1,630 | Move to a provider package, satisfy a port. No redesign. |
| Generic code importing concretes | `repository.py`, `outbox.py`, `unit_of_work.py`, `audit/publisher.py`, `persistence/storage.py`, `application/events.py`, `application/triggers.py`, `presentation/service/triggers/*`, `presentation/api/commands.py`, `presentation/auth/{direct,impersonation}.py` | ~1,400 | Invert. This is the work. |
| Admin control plane | `internal/admin/admin/client/api.py`, `internal/admin/admin/common/environment.py`, `internal/admin/admin/server/{auth,dependencies,jobs}.py`, `internal/admin/admin/server/routers/runs.py` | ~420 | Done after stage 6, behind its own three ports. See section 2. |

Three subsystems that look cloud-coupled and are not, and so are out of scope entirely:

- **Redis** (`infrastructure/persistence/cache/`) speaks the Redis wire protocol. Memorystore,
  ElastiCache, and Azure Cache for Redis are interchangeable behind it.
- **Clerk** (`infrastructure/users.py`) is a third-party identity provider, not a cloud service.
- **The LLM layer** (`infrastructure/llm/`) goes through pydantic-ai, which already fronts Vertex,
  Bedrock, and Azure OpenAI.

One asset worth naming before starting: `library/library/_testutils/` already holds
`InMemoryRepository`, `FakeUnitOfWork`, and fake dispatcher, publisher, and cache implementations,
each with its own tests under `library/tests/_testutils/`. A second adapter set already exists, and
it already reproduces the read-before-write lease semantics that `read-after-write.md` enforces. It
becomes the `local` provider in section 5.

## 2. The decisions

These four were settled before any port was written, because each one changes signatures rather than
implementations.

### Transactions are optimistic, not leased

A read returns a version token; a commit is conditional on it. The port does not promise Firestore's
transaction semantics.

Today `unit_of_work()` opens a Firestore transaction holding a read lease and writes the aggregate,
its events, its audit events, and its commands atomically. Note the partition keys: aggregates,
events, and audit records partition by `OrganizationID`, but `CommandDispatcher` partitions by
`CommandID`, so a single unit of work already spans partitions. Firestore allows that and DynamoDB
allows it (`TransactWriteItems`, up to 100 items, across tables). Cosmos DB NoSQL does not: a
transactional batch is one container and one partition key, and it has no read lease at all —
concurrency there is ETag-based.

Optimistic concurrency is the contract all four stores can honour:

| Store | How it satisfies the port |
| --- | --- |
| Firestore | Native transaction |
| DynamoDB | `TransactWriteItems` with condition expressions |
| Cosmos DB NoSQL | ETag plus transactional batch |
| PostgreSQL | Native |

It also preserves the read-before-write discipline the codebase already enforces, so
`read-after-write.md` stays true as written and `FakeTransactionState` keeps catching the same bug.

A stale transaction never commits over a document created again since it read it. When a block has
read a document and someone else deletes (or expiry purges) and re-creates it before the commit, one
of two things happens: the re-creation lands and the block's commit fails with `TRANSACTION_CONFLICT`
exactly as an overwrite would, or the outside write is refused (`TRANSACTION_CONFLICT` or an
`InfrastructureError`) and the block commits. Both landing is never allowed. On an optimistic store
(local, DynamoDB, Cosmos DB) the re-creation lands and the block conflicts, so the version token must
never repeat for a document id: a counter that restarts at re-creation would let the stale commit
through. Cosmos DB's ETag never repeats; the local provider keeps a version per collection and
document id that survives removal and expiry; a DynamoDB adapter whose version attribute starts again
at 1 on create must not. Firestore is lock-based: the block's read locks the document, so the outside
delete waits for the lock, times out, and the block commits. `TestOptimisticConcurrency` holds every
provider to it.

The cost is one schema change on GCP: repartition the `commands` collection by `OrganizationID` so a
unit of work stays within one partition. That is free in a template and a data migration in a live
system — anyone who has already deployed from `cloud/gcp` needs to know that before merging.

### Subcollections stay in the port

`persistence/firestore.py` models nested entities hierarchically: `get_subentity_names()`,
`_subcollection_metadata`, `mode="deep"`, a collection ref per subentity. The port keeps that.

The domain genuinely has nested entities, so flattening would not remove the complexity, only move it
into each adapter and into every aggregate that has subentities. Keeping it means the document-store
port is the widest one in the system and each non-Firestore adapter maps subcollections onto
composite sort keys, with the deep read becoming a query:

| Store | Subentity layout |
| --- | --- |
| Firestore | Native collection references |
| DynamoDB | `PK = document`, `SK = sub#<name>#<id>` |
| Cosmos DB | Same partition key, type discriminator |

The rejected alternative — one document per aggregate — would have inherited per-document size
limits (400KB on DynamoDB, 2MB on Cosmos) and made every subentity write a full parent rewrite.

### The change feed is pumped, not pushed

On GCP the outbox drains through Eventarc, which pushes a CloudEvent over HTTP into the trigger pool.
That shape does not exist on the other two clouds: DynamoDB Streams invokes Lambda, and the Cosmos
change feed is a host-bound pull processor.

Rather than let each cloud drain the outbox its own way, the adapter runs a change-feed pump inside
the existing trigger pool container and calls the same handlers:

```
trigger pool container
  GCP    HTTP push          -> publish_event / submit_command / publish_audit_event
  AWS    pump(streams)      -> the same handlers
  Azure  pump(change feed)  -> the same handlers
```

One component shape across every cloud, comparable Terraform, and
`library/library/presentation/service/triggers/` stays as it is. The cost is a long-running consumer
process on AWS and Azure where a serverless push would have been cheaper.

### Admin is a control plane, not a request path

`CloudRun`, `CloudLogging` and the project-number IAP verification in `internal/admin/admin/server/auth.py`
were deferred through stages 1 to 6, because they are the control plane rather than the request path
and nothing in a service depended on them. They were done afterwards, as their own pass, behind
`IJobRunner`, `ILogReader` and `IOperatorAuth`.

`Compute` turned out not to need a port of its own. It was never an instance lookup: admin used it
once, to resolve the numeric id of the backend service that names the IAP audience, which is one
line inside the GCP operator-auth adapter.

## 3. The ports

They live under `control-plane/control_plane/application/ports/`. `IAsyncCache`, `IUsersClient`, and
`IUnitOfWork` moved in alongside them so the layer has one convention rather than two, and
`ICloudProvider` in `ports/provider.py` is the factory surface that ties the rest together.
Domain ports stay where they are: `IRepository` in
`domain/repositories.py` and `ICommandDispatcher` / `IEventPublisher` in `domain/outbox.py` are
already provider-neutral and do not change.

| Port | Replaces | Notes |
| --- | --- | --- |
| `IDocumentStore` | `Firestore` | The widest. `ArrayUnion`, `ArrayRemove`, and `Increment` become neutral field mutations. The `in` filter's 30-item validator is a Firestore limit currently leaking into `QueryFilter`. |
| `ITransaction` and the unit-of-work factory | `UOW = NewType(firestore.AsyncTransaction)` | Optimistic, per section 2. The `Aborted` / `ServiceUnavailable` / `DeadlineExceeded` mapping to `TRANSACTION_CONFLICT` moves into the adapter; the contract that contention raises `ApplicationError(TRANSACTION_CONFLICT)` stays on `main`. |
| `IEventBus` | `Pubsub` | Publish side, plus the inbound push envelope in `application/events.py`. `delivered_attributes` reads a delivery's attributes for the error handler (section 12). |
| `ITaskQueue` | `Tasks` | Queue naming splits: the conventions stay on `main`, the resolution to a queue path moves to the adapter. |
| `IDocumentChangeFeed` | `FirestoreDocument` in `application/triggers.py` | Parses the after-image out of whatever the provider delivers, and hosts the pump. |
| `IBlobStore` | `Storage` | `ServiceBucket` in `persistence/storage.py` is already close to the port. Presigned URLs go through `IIdentity`. |
| `ISecretStore` | `SecretManager` | Small and uncontroversial. |
| `IIdentity` | `AuthenticatedClient`, `IAM` | Access token for an audience, sign a JWT, resolve a service's identity. Feeds `presentation/auth/impersonation.py`, `presentation/auth/client.py` and blob presigning. |
| `IRuntimeContext` | `get_project_id()`, `REGION`, `PROJECT_NUMBERS_BY_ID`, `scope_resource_name` | Unblocks `presentation/auth/direct.py`, whose `JWK_DOMAINS_BY_PROJECT` is keyed by GCP project id. |

Two renames fall out of this and touch files outside `library/`:

- The neutral types `DocumentID`, `QueryFilter`, `SortBy`, `QueryResult`, `FieldUpdate`, and
  `Primitive` move out of `persistence/firestore.py` into the port module. That changes imports in
  `services/notes/notes_service/infrastructure/persistence/notes.py` and
  `.../infrastructure/queries/notes.py`, and the corresponding section of `docs/add-service.md`.
- `EventPayload.pubsub_event_name()` in `library/library/domain/events/base.py` becomes
  `event_name()`. A domain method should not be named after one cloud's message broker.

`infrastructure/cloud/constants.py` splits. `COMMAND_PATH_PREFIX`, `EVENT_PATH_PREFIX`,
`TRIGGER_PATH_PREFIX`, `DEAD_LETTER_PATH_SUFFIX`, `APP_DOMAIN`, and `DOMAIN` are application
conventions and stay on `main`. The project ids, project numbers, region, and bucket name go behind
`IRuntimeContext`.

## 4. How a provider is selected

`control-plane` must never import a provider, and `control-plane/pyproject.toml` lives on `main`
where a cloud branch cannot edit it to add an SDK dependency. Three mechanisms together satisfy
both:

**Discovery by entry point.** A provider registers itself:

```toml
[project.entry-points."acme.cloud_provider"]
gcp = "control_plane_provider_gcp.provider:PROVIDER"
```

`control-plane/control_plane/providers/registry.py` resolves it with
`importlib.metadata.entry_points(group="acme.cloud_provider")`. Selection
is therefore driven by what is installed, with no environment variable to forget; `CLOUD_PROVIDER`
exists only to disambiguate when more than one provider is present, and to assert the expected one at
startup.

**The provider is its own distribution**, at `control-plane/providers/<cloud>/` (package
`control_plane_provider_<cloud>`), depending on `control-plane` plus that cloud's SDKs, with its own
lock file. The dependency runs provider to control plane, which is the direction ports and adapters
requires, and it keeps the SDKs out of `control-plane/pyproject.toml`.

**Installation hooks on `main`.** `infrastructure/cli/env-setup/install-cloud-providers` and the
`Dockerfile`s loop over `control-plane/providers/*/pyproject.toml`. The hooks stay on `main`; all
are no-ops when only `local` is present. Provider packages are installed editable into dependent
virtual environments, the same way `control-plane` and `library` are.

## 5. The `local` provider

`main` ships a provider of its own. It is **not** the fakes in `library/library/_testutils/`
promoted: `InMemoryRepository` and `FakeUnitOfWork` implement `IRepository` and `IUnitOfWork`, the
seam a service test stubs, which is a layer above the provider seam and could never have satisfied
`IDocumentStore`. The fakes stay where they are (the repository and unit-of-work fakes with the
Python kernel on `lang/python`, the cache and users-client fakes in
`control-plane/control_plane/_testutils/`) and keep doing their job. The `local` provider is a
separate implementation one level down, on the standard library's SQLite, and both are wanted.

It lives at `control-plane/control_plane/providers/local/`, inside the control plane rather than as
a distribution of its own, because `main` must resolve it with nothing installed.

This is what keeps the ports honest. Without it, `main` has ports that nothing implements and no way
to tell whether they are implementable; with it, `main` is runnable rather than merely testable, the
conformance suite in section 6 has a reference implementation, and every future port change is
proved against two adapters before it is merged.

Its state lives in one SQLite database (`state.py`). `LOCAL_STATE_PATH` names the file. Every process
given the same path shares its documents, messages, tasks, blobs and signing keys, and they survive a
restart. Without it the database is private memory: each process has its own and it ends with the
process, which is what keeps test suites apart. `LocalIdentity` generates an RSA key per identity the
first time it signs for or is asked about that identity and signs `RS256` with it, so impersonation
and calls between deployables authenticate locally as they do in the cloud, across every process that
shares the file. The file holds those private keys unencrypted, so only its owner can read it. Secrets
and job executions stay in the process.

A commit checks the versions it read and writes in one SQLite transaction, so two processes contending
for a document end with one winner and one `TRANSACTION_CONFLICT`. Documents are JSON with explicit tags
for `datetime`, `date`, `bytes`, `Decimal` and `set`; any other type is refused by the name of its
field, and so is a set holding a tuple or another container, which could not be read back. The file carries a schema number and there are no migrations: code that reads another schema
refuses the file and says to delete it.

Finished deliveries, messages and tasks are kept, so the file only grows. To reset it, stop every
process that uses it and delete it together with its `-wal` and `-shm` files.

A set or update of a document in a deployable's `events`, `commands` or `audit` collection also queues
a delivery of `publish_event`, `submit_command` or `publish_audit_event` in the same transaction
(`triggers.py`), carrying the document as it was written. The collection id must equal
`{FEATURE_ENVIRONMENT}{deployable}_{collection}`, so an organization's own collection never matches.

With `LOCAL_STATE_PATH` set, `run_pool()` gets a driver (`pools.py`) that reads the file ten times a
second and posts what is due into the app's own routes, up to eight at once. A `/triggers/` route takes
the deliveries queued for it; a `/commands/` route takes the tasks that name it and the deployable
`SERVICE` names, once their scheduled time has passed; an `/events/` route takes the messages its
`MessageParser` accepts, starting from the oldest one stored, and a command's result only when this
deployable sent the command. A handler has 120 seconds. A delivery is leased to one process for 150, so
one whose process died is delivered again after that. A failure is retried after 1, 2, 4 and 8 seconds,
and after the fifth attempt the delivery stays in the file as `dead` and an error is logged. On SIGTERM
or SIGINT a pool takes nothing new and finishes what it holds.

`control-plane/tests/providers/local/` covers it directly, and
`control-plane/tests/application/ports/test_conformance.py` holds both adapter sets to the same
protocols at type-check time; `control-plane/tests/application/ports/conformance/` is the
behavioural suite every provider package imports.

## 6. Sequence

Stages 1 to 5 happen entirely on `main` and merge outward cleanly, because `cloud/gcp` owns none of
these files.

**1. Neutral vocabulary. Done.** Move the shared types out of `persistence/firestore.py`, rename
`pubsub_event_name()`, split `cloud/constants.py`, update the service imports and
`docs/add-service.md`. Still GCP throughout, no behaviour change. Gate: `m run-checks` and
`m run-tests-backend`.

**2. Declare the ports, implement nothing. Done.** Write the protocols and make the existing GCP classes
structurally satisfy them. Gate: pyright proves conformance with no runtime change at all — if a GCP
class cannot satisfy a port, the port is wrong and this is the cheapest possible place to find out.

**3. Invert the generic classes. Done.** `Repository`, `CommandDispatcher`, `EventPublisher`,
`AuditEventPublisher`, `unit_of_work()`, `ServiceBucket`, `MessageParser`, the three trigger modules,
`publish_command_result`, and both auth modules stop importing concretes and resolve through the
registry. Promote `_testutils` to the `local` provider. Gate: the whole backend suite green against
`local`, with the GCP path still green. This is the bulk of the work.

**4. Package split. Done.** GCP adapters move to a provider distribution of their own (today
`control-plane/providers/gcp/`), the Google SDKs come out of the kernel's `pyproject.toml`, and the
virtual-environment and Docker hooks land. Gate: `m run-checks` and `m run-tests-backend` green with
the GCP provider installed.

**5. Conformance suite.** One parametrised suite that every provider must pass. `local` passes it on
`main`. Running it against a real `gcp` needs an emulator, which the repository does not have today
(section 7), so that is its own piece of CI work on the cloud branch. A new cloud is done when it
passes this suite, which is the only definition of done a provider branch gets.

**6. The git move.** The same deletion-in-shared-ancestry ordering that `docs/cloud-providers.md`
describes:

```
commit A   stages 1-5, control-plane/providers/gcp/ present and green
commit B   delete control-plane/providers/gcp/
           git switch cloud/gcp && git merge main        # the deletion lands here
           git checkout A -- control-plane/providers/gcp && git commit
```

The deletion is then in shared ancestry, so every later `git merge main` stays clean. The same
sequence later moved the Python backend from `main` to `lang/python`, and it is the sequence
`docs/cloud-providers.md` prescribes for any file that leaves `main`.

The pyright `executionEnvironments` entry for the provider root ships with the branch, in
`infrastructure/cli/provider/pyright.json`, and `infrastructure/cli/_helpers/pyright_config.py`
merges it into the git-ignored `/pyrightconfig.json`; `main` names no directory it lacks.

## 7. What stages 1 to 3 changed about this plan

**`FieldUpdate` was a union over Firestore's own sentinels.** Any caller typing
`dict[str, FieldUpdate]` therefore depended on the SDK. Nothing outside the two adapter files ever
constructed one, so replacing them with neutral mutation types cost no call site anything.

**GCP reached into the domain layer.** `PresignedURL` refused any URL not containing
`storage.googleapis.com`. It now checks what a domain object can know — that the value is an
absolute https URL — and the host belongs to whichever adapter signed it.

**`FireStorage.query` returned no entities.** Certifying it against `IDocumentStore` surfaced a bug:
it built its result list only when asked to load blobs, so `Repository.get_all` — its only caller —
got accurate counts and an empty list. Nothing in the template sets `use_storage=True`, so the path
had never run.

**The `commands` repartition is not a type annotation.** Only aggregate stores call
`connect_to_partition`; events, commands, and audit records go to flat collections. Changing the
declared partition key moves no data. Doing it properly changes collection layout, which the GCP
branch's Eventarc triggers are keyed on, so it belongs with the Cosmos adapter.

**Provider suites run against emulators where one exists.** `main`'s pull-request checks run
`m init`, the setup, launcher and export tests, `m check-agent-parity`, `m check-api-contract` and
`m run-checks`. Each cloud branch's pull-request checks also run `m run-tests-backend`, which runs
its provider suite: AWS's against a moto server, GCP's Firestore conformance against the Firestore
emulator when one is available; and with a feature environment they create it and run
`m validate-data` against it.

## 8. Risks and follow-ups

**Private Firestore APIs.** `_commit_once` in `unit_of_work.py` drives `client._firestore_api`,
`_write_pbs`, `_database_string`, and `_rpc_metadata` directly. It works, but nothing about it
generalises, and it limits what the commit port can promise. Read it before designing `ITransaction`.

**Stale virtual environments.** Built copies of `control-plane`, `library` and the providers in
dependent environments went stale after every edit, and every symptom looked like a real result.
They are now editable installs, so an edit is live everywhere with no sync step.

**The commands repartition.** Section 2 changes the partition key of the `commands` collection.
Harmless in a fresh template, a migration anywhere it has already been deployed. Not yet done, and
section 7 says why.

**Admin.** Done, after stage 6, behind `IJobRunner`, `ILogReader` and `IOperatorAuth`. Two things
that pass turned up. `library/library/infrastructure/cloud/` had survived only because admin imported
it, so it left `main` with admin; and the CLI's route to a feature environment had to change, because
GCP's answer — impersonate the terraform service account for an IAP token — has no AWS or Azure
equivalent. The CLI now launches jobs through the ports rather than through the API.

## 9. Persistence contracts added after the cut

The product the template was cut from later gained persistence mechanics the first set of ports could
not express: outbox writes that must not duplicate on a re-delivered trigger, "create only if absent"
under concurrency, field-limited reads, de-duplicated task submission, document expiry, and work that
runs only once a unit of work has committed. The ports now carry them. The conformance suite holds
every provider to each one.

### Create if absent

`IDocumentStore.create(*, document_id, document_data) -> bool` writes the document only if no
document with that id exists, and answers whether it wrote it. It is one atomic conditional write and
never joins a unit of work. Of any number of concurrent creators of the same id exactly one gets
`True`; the rest get `False`, and the stored document is the winner's, never overwritten. A model
with subentities is refused with `InfrastructureError(ENVIRONMENT_ERROR)`: a document and its
subcollections are never created in one conditional write on every backend.

Inside a unit of work, create-if-absent is `exists(uow=...)` followed by `set(uow=...)`, which the
absent read below makes safe. There is deliberately no transactional `create`: it would be a second
path to the same guarantee that every adapter would have to implement.

### Absent reads

`IDocumentStore.exists(*, document_id, uow=None)` takes a unit of work like every other read. Inside
one it records what it saw, present or absent, so a write the block makes after seeing a document
absent never overwrites a document someone else created in between. That extends the guarantee
existing reads gave present documents to absent ones, and it is what makes "create it unless it
exists" (`exists` then `set` in one block) safe when it races another block or an outside `create`:
at most one contender writes the document, and what is stored is that contender's document in full.

Which contender loses is the backend's choice. On an optimistic store (local, DynamoDB, Cosmos DB)
the block that commits second fails with `TRANSACTION_CONFLICT`. On a lock-based store (Firestore)
the block holds a lock on the absent document, so the outside writer may be the loser — its `create`
waits and then answers `False`, or fails — and two blocks holding read locks can deadlock so that
both fail with `TRANSACTION_CONFLICT` and nobody has written yet. A block that loses always fails with
`TRANSACTION_CONFLICT`; an outside `create` that loses answers `False` or fails. Retrying the
conflicted contenders, as the request-level retry does, settles on exactly one writer.

### Field updates

`update_fields` calls on one document inside one unit of work compose in call order: a field a later
call names takes its value, and the fields only an earlier call names are kept. An adapter whose
transactional batch allows one operation per item merges them. `mutate_fields` applies each
`Increment` atomically at the store, so concurrent increments lose no update.

Field updates never create a document. `update_fields` of a document that is absent, or that the
same block deleted, raises `ApplicationError(RESOURCE_NOT_FOUND)` and the block writes nothing,
whether the adapter finds out when the call is made or at commit. A `set` earlier in the block makes
the document present for the `update_fields` after it. Outside a unit of work, `field_set` and
`mutate_fields` of an absent document raise the same error and store nothing. `set_merge` is the
write that creates a document from some of its fields.

`ArrayUnion` and `ArrayRemove` lose no concurrent update either. Outside a unit of work,
`mutate_fields` lands every member it adds and every removal it makes however many writers race it;
an adapter that cannot transform an array at the store reads, computes and writes under a version
condition and retries, and a `mutate_fields` that still cannot land raises
`ApplicationError(TRANSACTION_CONFLICT)`. Inside a unit of work, `update_fields` either applies the
array change at commit or pins the version it computed it from, so a concurrent change to the
document aborts the commit with `TRANSACTION_CONFLICT` and a rerun of the block lands it.
`TestUpdateFields` and `TestFieldWrites`.

### Field queries

`IDocumentStore.query_fields(*, fields, filters=None) -> list[dict[str, Any]]` returns one record per
matching document holding only the requested fields. A field a document lacks is left out of its
record. Order is unspecified. It reads outside any unit of work. Values come back in the port's
`Primitive` form, so an adapter converts back whatever it stored natively, `ttl` included. Subentity
fields are not selectable.

### Expiry: the `ttl` field

`EXPIRY_FIELD = "ttl"` in `ports/documents.py` is the expiry contract. A document whose `ttl` field
holds a timezone-aware `datetime` expires at that instant; a document without one, or with `None`,
never does. The adapter owns the stored representation and must store it in exactly the form its
backend's native expiry acts on, and convert it back to the same aware `datetime` on every read path
(`get`, `get_many`, `query`, `query_one`, `query_fields`):

| Store | Stored as | Backend setting |
| --- | --- | --- |
| local | the `datetime` itself | purged on the next access to it or its collection |
| Firestore | `Timestamp` | a TTL policy on field `ttl` for the collection group |
| DynamoDB | `Number`, whole epoch seconds | table TTL enabled on attribute `ttl` |
| Cosmos DB | integer `ttl`, seconds after the item's `_ts` | container default TTL on (`-1`) |

A store that keeps whole seconds rounds the instant up, so a record never expires early and reads back
at most one second later than it was written.

Serialising the `datetime` as an ISO string, the default for a JSON-shaped store, stores something no
backend ever expires. Backends purge on their own schedule — Firestore within about a day, DynamoDB
within a few days — so an expired document may still be read, and still makes `create` answer
`False`, until it is gone. A caller that cares compares `ttl` itself. Cosmos measures `ttl` from the
last write, so its adapter must also keep the absolute instant to give back the same `datetime`.

### Named tasks

`ITaskQueue.add_task(..., name=None)` takes an optional name. Two tasks with the same name for the
same `handled_by` and `task` are delivered once: the second call is accepted and dropped, returns `None`
and raises nothing, because a re-submission is the case it exists for and the caller treats it as
success. A named task with a `scheduled_time` must be both de-duplicated and delivered no earlier
than that time: the outbox submits every delayed command that way (name = command id, schedule =
now plus its delay). An adapter whose queue cannot do both natively keeps the delay and
de-duplicates the name itself; it never drops either. Unnamed tasks are never de-duplicated. A name must match `TASK_NAME_PATTERN`
(`[A-Za-z0-9_-]{1,128}`, the characters and length Cloud Tasks, SQS and Service Bus all accept); any
other is refused with `InfrastructureError(VALIDATION_ERROR)` before anything is sent. The guarantee
holds for at least five minutes after the first submission, the shortest window any backend offers
(SQS FIFO); Cloud Tasks keeps a name for about an hour after the task finishes.

### After-commit callbacks and the active transaction

`control_plane/infrastructure/unit_of_work.py` is provider-neutral and built on
`ICloudProvider.unit_of_work()` and `current_transaction()`; no provider implements anything for it.

- `after_commit(callback)` registers an async callback on the innermost open `unit_of_work()`.
  Callbacks run once that block's transaction has committed, in registration order, outside the
  transaction. A block that raises — the use case's own error or a commit conflict — drops them. A
  retry is a new block, so it runs only the callbacks it registers itself. An inner `unit_of_work()`
  is a transaction of its own and runs its callbacks when it commits, before the outer block's. A
  callback that raises stops the ones after it; the transaction has already committed. Registering
  with no block open raises `InfrastructureError(ENVIRONMENT_ERROR)`.
- `collect_after_commit()` is the collecting half on its own, for a test double that opens no
  transaction.
- `active_uow()` answers the transaction of the innermost open `unit_of_work()`, or `None` outside
  one, for a read that joins a transaction when there is one (`Repository.exists`). It needed no new
  provider method: `unit_of_work()` records what `current_transaction()` returned when it opened.
  Code that opens `provider.unit_of_work()` directly, as the conformance suite does, is not seen by
  it. `get_current_uow()` still raises outside a block.

### Adapter checklist

What each cloud provider must now implement, and the conformance classes that check it:

1. `create` on every `IDocumentStore` (including the blob-backed one), with no `uow` parameter: one
   atomic conditional create (Firestore `create`, DynamoDB `PutItem` with `attribute_not_exists`,
   Cosmos `create_item` catching 409). `TestCreateIfAbsent`.
2. `exists(..., uow=None)`: inside a unit of work it obeys the read-before-write guard and records the
   read; an absent read becomes a commit-time condition that the document is still absent
   (DynamoDB `ConditionCheck` with `attribute_not_exists`, Cosmos a batch operation that fails if the
   item appeared, Firestore a transactional read), and a failed condition raises
   `ApplicationError(TRANSACTION_CONFLICT)`. This is the transactional create-if-absent path. The
   suite asserts safety, not which contender loses: after blocks that all saw the document absent
   race each other, or one races an outside `create`, at most one has written, the stored document is
   that one's in full, every losing block raised `TRANSACTION_CONFLICT`, and an outside loser answered
   `False` or failed; once the conflicted contenders are retried there is exactly one writer. A
   lock-based backend may make the outside writer the loser, or abort every block in a deadlock.
   `TestAbsentReads`.
3. `query_fields`: a projection query (Firestore `select`, DynamoDB `ProjectionExpression`, Cosmos
   `SELECT c.a, c.b`) whose values are converted back to the port's form. `TestFieldQuery`.
4. `ttl`: stored natively as in the table above on every write path (`set`, `create`, `set_merge`,
   `field_set`, `mutate_fields`, `update_fields`), converted back on every read path, and the
   backend's expiry enabled in the provider's Terraform. The provider supplies an `ExpiryProbe` in its
   `ProviderUnderTest`: `read_stored_expiry(collection_id, document_id)` returns the raw stored value
   and `is_native_expiry(raw, expires_at)` says whether it is the backend's native form of that
   instant. A provider without a probe fails, it does not skip. `TestExpiry`.
5. `add_task(..., name=None)`: validate the name, then de-duplicate by `(handled_by, task, name)` — Cloud
   Tasks task name (409 is success), Service Bus `MessageId` with duplicate detection on (window of at
   least five minutes), SQS `MessageDeduplicationId` on a FIFO queue. A named task with a
   `scheduled_time` must honour both. SQS FIFO queues accept no per-message delay, so an AWS adapter
   sends scheduled tasks to a standard queue and de-duplicates the name itself (a conditional write
   on the name before sending). The provider's `RecordedTask` carries the name. `TestNamedTasks`, which
   also sends one name to two handlers (`notes` and `other`), so the harness provisions a queue for
   `other` too.
6. Nothing for `after_commit` or `active_uow`, but `TestAfterCommit` runs against every provider
   through the registry, so a provider whose `unit_of_work()` does not commit before it returns, or
   does not raise on a conflict, fails it.

## 10. Commands handled by apps, and calls between deployables

A deployable that owns no aggregates is an app (`apps/<name>`, the `App` enum beside `Service`), and
it can handle commands. One port change follows.

### The task queue addresses a handler

`ITaskQueue.get_url` and `add_task` take `handled_by` where they took `service`: the `Service` or
`App` value that handles the task. A named task is de-duplicated by `(handled_by, task, name)`. An
adapter resolves the handler's queue, URL and invoking identity from that one value; where a cloud
names an app's resources differently from a service's, it tells them apart with `App.includes(name)`,
never by a list of its own. The `submit_command` trigger passes the command's `handled_by`, the
command id as the task name, and an `x-organization-id` header the executor's error handling reads.

### Calls between deployables

`presentation/auth/client.py` authenticates a request from another of our deployables with the
mechanism impersonation already uses, and adds nothing to the port. `client_token(caller=, called=)`
signs a short-lived JWT with the caller's own identity (`IIdentity.sign_jwt`, `iss` its
`service_identity`, `aud` `audience_of(called)`). `client_of(called, callers=[...])` refuses any
issuer that is not the `service_identity` of one of `callers` before fetching keys, then verifies
the signature against that issuer's `verifying_keys`, the audience and the expiry, and remembers the
caller on the request (`remember_deployable_caller`) so caller-scoped mechanisms such as idempotency
keys tell deployables apart.

`presentation/auth/tokens.verified_identity_claims(token, issuers=, audience=)` is the one
verification both it and `get_impersonated_user` go through, and both arguments are required:

- the issuer must be one of `issuers`, checked before any key is fetched. `client_of` passes its
  `callers`; `get_impersonated_user` passes every deployable of this deployment (`Service` and `App`,
  through `client.deployables_by_identity`), so no other identity that can sign on the cloud — any
  other service account, role or key in the project — can mint a token for a person;
- the `alg` header must be in `SIGNING_ALGORITHMS` (`RS256` only, what all three clouds' identity
  adapters sign with: GCP IAM `signJwt`, AWS KMS `RSASSA_PKCS1_V1_5_SHA_256`, Key Vault `RS256`), so
  `none` and HMAC algorithms are refused before any key is fetched;
- the token must carry `iss`, `aud`, `iat` and `exp`, name `audience`, and not have expired.

An impersonation token (`generate_impersonation_token`) is signed for `IMPERSONATION_AUDIENCE`
(`{DOMAIN}/impersonation`) and lives `IMPERSONATION_TOKEN_LIFETIME` (15 minutes); a client token is
signed for `audience_of(called)` and lives an hour. Neither is accepted as the other.
`get_impersonated_user(request=, token=)` remembers the impersonated person as the request's caller.

### Adapter checklist

1. `ITaskQueue`: rename the `service` parameter of `get_url` and `add_task` to `handled_by`, and the
   `RecordedTask` field the provider fills to `handled_by`. A handler that `App.includes` is routed
   to the app's queue, URL and invoker identity. `TestTaskUrls`, `TestEnqueueing`, `TestNamedTasks`.
2. `IIdentity`: no new method. `service_identity(service=...)` takes any deployable name, an `App`
   value included, and `sign_jwt` and `verifying_keys` must work for that identity as they do for a
   service's; an adapter that derives identities differently for apps does so here.
3. `IIdentity.sign_jwt` signs with `RS256`, puts a `kid` header that is a key of
   `verifying_keys(identity=...)` for the same identity, and keeps the payload's `aud`, `iat` and
   `exp` as given. `TestVerifyingKeys` signs a token and verifies it with `verified_identity_claims`
   against the provider's own `verifying_keys`, so a provider whose keys cannot verify its own
   signatures fails rather than being mocked around.

## 11. Idempotency keys

A route can honour an `Idempotency-Key` header so a client that retries a request it never heard
back from gets the first answer instead of a second effect. It is built on the document store port
and adds nothing to it.

### What a route declares

`presentation/idempotency.idempotent(at_most_once=...)` puts `x-idempotency: {"at_most_once": bool}`
on the route's operation; merge it with `tool(...)` or `withheld_words()` into one `openapi_extra`.
Every non-read tool route (`x-tool` on anything but GET, HEAD, OPTIONS) honours the header without
declaring it, as `at_most_once: false`. A client sends the header on every non-read tool call; the
manifest needs nothing from `x-idempotency`. `ExceptionHandlingRoute` wraps a declaring route's
endpoint, so services do nothing else.

A key identifies a request by `sha256` of the path, the caller and the key. The caller is the
person `caller_of(request)` remembers (organization and user; `get_impersonated_user` and the
library's `get_user` remember one), else the deployable `client_of` remembered, else the unverified
token's organization (`organization_id` or `org_id`) and subject (`sub`, `uid` or `iss`, so every
authenticated caller has one): the same key from another
member, organization or route is a different request. The body is not part of it. A first request
claims the key, and a 2xx answer of at most `IdempotencyKeyPolicy.MAX_KEPT_BYTES` (280 000, so its
base64 fits a DynamoDB item) is kept; a repeat is answered with it and `Idempotent-Replayed: true`
without running the handler. A larger 2xx answer, or one that is streamed rather than held in memory,
is not kept: the key is released, except on an `at_most_once` route, where the answer was given and
so the outcome is left unknown and every repeat answers 410 as below; such a route should answer
small. A repeat while the first runs polls for ten seconds, then answers 409
with `Retry-After` and `Idempotency-Key-Status: in_progress`. A failure we raise (`ApplicationError`,
`DomainError`, `InfrastructureError`, `PresentationError`, `HTTPException`, a validation error)
releases the key. Any other failure releases it too, except on an `at_most_once` route, where it
leaves the outcome unknown and every repeat answers 410 with `Idempotency-Key-Status:
outcome_unknown`; raising `OutcomeUnknownError` does the same on purpose. A claim older than ten
minutes is taken over, except on an `at_most_once` route, where it too answers 410. A withheld route's
response is kept like any other: the record is storage, not a log, and nothing logs it.

`get_request_identity` (in `presentation/dependencies.py`, beside `get_idempotency_keys`) gives a
handler the key, or a per-request id that survives the route's retries on a transaction conflict.

### The stored record

`DocumentIdempotencyKeys` keeps one document per key in collection `idempotency_keys`, unpartitioned,
so a service's adapter sees collection id `{FEATURE_ENVIRONMENT}{SERVICE}_idempotency_keys` and
document id the 64-character hex key id. Its shape is `tests/fixtures/documents/idempotency_key.json`:
`status` (`claimed`, `done`, `outcome_unknown`), `claimed_at`, `response` (`status_code`,
`body_base64`, `media_type`, or `null`) and `ttl`, a week after the record's last write. A first
claim is one `create`; taking over an expired or abandoned claim is a unit of work that reads it with
`exists` and `get` and replaces it with `set`, so of two takers at most one commits and every other
fails with `TRANSACTION_CONFLICT`, which the route's retry absorbs. A record whose `ttl` has passed counts as
absent even before the backend purges it.

### Adapter checklist

1. Nothing new in the port: `create`, `exists`, `get`, `set` and `delete` as section 9 requires.
2. Expiry on `ttl` for the collection `{env}{service}_idempotency_keys` of every service that has
   an idempotent route (on Firestore a TTL policy on the collection group `idempotency_keys`; on
   DynamoDB and Cosmos the table or container setting of section 9). Without it records are never
   purged, though they stop counting after a week. `TestIdempotencyKeys` runs the implementation
   against every provider, its expiry probe included.
3. Room for a record of about 380 KB (a 280 000-byte answer in base64 plus the rest).

## 12. What a delivery carries into the shared code

`presentation/api/error_handling.py` used to read three things straight off a cloud's wire, so on
every cloud but GCP a request lost the context it carried:

| What | Read from | Lost on |
| --- | --- | --- |
| A failing listener's actor, correlation id, causation id and organization id | `body.message.attributes`, the Pub/Sub push envelope | AWS (an SNS notification, `MessageAttributes` of `Type`/`Value`, some `Binary`), Azure and local (a flat `data`/`attributes` body) |
| A command's attempt, published on its command result | `x-cloudtasks-taskretrycount`, a Cloud Tasks header (`presentation/api/commands.py`) | AWS (always attempt 1); Azure sent the Cloud Tasks header itself to keep it |
| A request's trace id, its correlation and request id | `X-Cloud-Trace-Context`, the Google front end's header | AWS and Azure |

Each is now asked of the provider, on the port that already owns that transport, and `main` names no
cloud's wire shape:

- `IEventBus.delivered_attributes(body)` answers the attributes of a message as the bus delivers it
  to a listener: what the listener's own `IMessageParser` reads, parsed by the same model, and `{}`
  for any body that is not one (empty, not JSON, the wrong shape, not UTF-8). It never raises. The
  error handler reads the actor, correlation id and causation id from it, and the organization id
  from its `organization_id`.
- `ITaskQueue.delivery_attempt(headers)` answers which delivery of a task this request is, from 1.
  `publish_command_result` publishes it as the command result's `attempt`.
- `IRuntimeContext.request_trace_id(headers)` answers the trace id the platform in front of the
  deployable put on the request, or `None`. The error handler uses it as the request's correlation
  id and request id; a listener's or executor's own correlation id still wins.

Executors already carried their context portably: `submit_command` puts `x-organization-id`,
`x-audit-actor`, `x-audit-correlation-id` and `x-audit-causation-id` on the task as headers, and
every cloud delivers a task's headers as request headers. Triggers carry no organization, and their
body is already read through `IDocumentChangeFeed`.

### Adapter checklist

1. `IEventBus.delivered_attributes`: parse the body with the model the provider's message parser
   takes, and turn its attributes into the same `dict[str, str]` the parser hands `MessageParser`
   (on AWS, `SnsMessageAttribute.text()`, so `Binary` values come back decoded). The provider's
   `ProviderUnderTest` supplies `delivered_messages`: the request bodies its listeners receive for
   what the suite published. A provider without it fails, it does not skip. `TestDeliveredAttributes`
   publishes a message through the provider's bus, reads it back on the error handler's path, and
   checks the actor, correlation id, causation id and organization id it was published with.
2. `ITaskQueue.delivery_attempt`: Cloud Tasks' `X-CloudTasks-TaskRetryCount` plus one; on SQS the
   message's `ApproximateReceiveCount`, and on Service Bus its `delivery_count` plus one, which the pool
   driver passes to the route as a header of the provider's own.
3. `IRuntimeContext.request_trace_id`: the trace part of `X-Cloud-Trace-Context` (GCP's front end),
   the `Root` of `X-Amzn-Trace-Id` (the ALB), `X-Azure-Ref` (Front Door); `local` answers `None`.
