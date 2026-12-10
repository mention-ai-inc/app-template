# control-plane-provider-azure

The Microsoft Azure data plane behind the ports in
`control-plane/control_plane/application/ports/`: Cosmos DB for NoSQL as the document store and
transaction, Service Bus as the event bus and task queue, Blob Storage as the blob store, Key Vault
for secrets and signing keys, and a pool driver that turns a pull-based estate back into the
push-based one the handlers expect.

Installing this distribution is what selects Azure — it registers `azure` in the
`acme.cloud_provider` entry-point group, and `control_plane.providers.registry` picks it up. Nothing
in `control-plane` imports it.

Run its suite with `m test-provider-azure`.

## How the Azure model differs from the Firestore one

**One container per service.** Firestore names a collection per service and partition; Cosmos DB
gets one container per service, named after the service, inside the database named by
`COSMOS_DATABASE`. What Firestore expresses as a collection id, Cosmos expresses as the
`documentType` field, so `{feature_environment}{service}_{collection}` becomes a discriminator
rather than a path. A subcollection is `{collection_id}|{document_id}|{subentity_name}` in the same
field, stored in the same logical partition as its parent.

Because a container is shared, the Cosmos item id has to carry the discriminator too:
`{documentType}:{documentId}`. The entity's own identity is kept beside it in `entityId`, in
whatever JSON shape it dumps to, because an integer or composite identity does not survive being
squeezed into the item id.

**The partition key is a field, not a path.** `partitionKey` is the partition the store was
connected to, or the document's own `organization_id` when it was not, or the document id when it
carries neither. That is what lets an aggregate and the command it dispatches — different
`documentType`s, one organization — land in one transactional batch.

**A unit of work is a transactional batch.** One container, one logical partition, at most 100
operations, and no server-side read set. Reads taken inside the block record the item's `_etag`,
and the writes that follow carry it as `if_match_etag`, so a document that changed underneath the
block aborts the commit with `ApplicationError(TRANSACTION_CONFLICT)`. A unit of work that spans
two logical partitions raises rather than writing non-atomically.

An absent read is recorded too. A document that `get`, `get_many` or `exists` found missing inside
the block is written as a batch `create` rather than an `upsert`, so if another writer created it in
the meantime the batch fails with 409 and the commit raises `TRANSACTION_CONFLICT` instead of
overwriting it. As with present reads, the condition rides on the write: a read the block never
writes back is not re-checked at commit.

**Create if absent is `create_item`.** `create` sends one `create_item` and answers `False` on the
409 Cosmos returns when the item id already exists in its logical partition. It never joins a unit
of work.

**Expiry is Cosmos's own `ttl`, plus the instant.** Cosmos reads an integer `ttl` on an item as
seconds after its last write (`_ts`), and only when the container has a default TTL; every container
the Terraform creates sets `default_ttl = -1`, which turns per-item expiry on without expiring
anything by default. The port's `ttl` is an absolute `datetime`, so the adapter stores both: `ttl` as
whole seconds from now to that instant (at least 1; `-1`, never, for `None`) and `expiresAt` as the
instant in UTC ISO form. Every read path gives back `expiresAt` as the `ttl` the caller wrote. Because
any write restarts the clock, every write path recomputes the seconds from `expiresAt`: an upsert
rebuilds the item, and a patch (`update_fields`, `field_set`, `mutate_fields`) reads the item first
and adds only what expiry needs: `/ttl` and `/expiresAt` when it sets `ttl` itself, `/ttl` alone
when the item has an expiry it leaves alone, and nothing when the item never expires. Cosmos takes at
most 10 operations per patch, so a longer one is split into parts of 10 sent as one transactional
batch on the item (inside a unit of work they join its batch, and count towards its 100 operations);
the Linux emulator does not enforce the 10. A patch that finds the item gone raises
`RESOURCE_NOT_FOUND`, and any other refusal is translated as a commit's is. `Increment` is Cosmos's own `incr`
operation, so concurrent increments all land. Cosmos has no patch that adds a value only when it is
absent or removes one by value, so `ArrayUnion` and `ArrayRemove` are computed from the item as read,
comparing the caller's values in the form they are stored in (a `datetime` as its ISO string), and
the array is set whole under the item's `_etag`. A patch that carries `/ttl` or `/expiresAt` depends
on the read too, because the seconds it sets come from the `expiresAt` it read, and a writer that
moved or cleared the expiry in between would otherwise have its `ttl` replaced by the stale one and
the item purged early; so it is sent under the item's `_etag` as well. A patch of an item that never
expires and holds no array update (an `Increment` of it, say) stays unconditional. `mutate_fields`
sends a conditional patch with `if-match` and, on 412, reads the item again and recomputes, up to 10
attempts; a writer that fails one attempt lost it to another writer's success, so 10 writers racing
on one item all land, and one that loses all 10 raises `TRANSACTION_CONFLICT` with nothing written.
Inside a unit of work a conditional `update_fields`
records the `_etag` it read as the block's read of the item (unless the block read it first, whose
etag stands), so the batch carries it and a change underneath aborts the commit with
`TRANSACTION_CONFLICT`, for the block to be run again, as any read the block writes back does. Several
writes to one document in one unit of work compose in order:
each `update_fields` is computed against the item as the earlier writes in the block leave it, and its
operations join the earlier patch (a later `set` of a field wins, and the composed patch keeps the
first etag either carried) or are applied to an earlier upsert's body. A patch cannot create an item,
so `update_fields` of a document that is absent, or that the block itself deleted, raises
`RESOURCE_NOT_FOUND` and the block writes nothing, as a Firestore commit that updates a deleted
document fails (the `local` and AWS adapters instead recreate it holding only the updated fields). A filter, sort or cursor on `ttl` is translated to
`expiresAt`. An item written before this, with `ttl` as an ISO string, reads back as that instant and
is converted to the native form the next time it is written; until then Cosmos does not expire it.

**Field queries are projections.** `query_fields` runs `SELECT c.a, c.b` over the collection's
`documentType`, mapping `id` to `entityId` and `ttl` to `expiresAt`, and leaves a field out of a
record when the item lacks it. Items hold the entity's JSON dump, so each selected field the entity
declares is validated against its annotation and dumped back in Python form: a `datetime` stored as
an ISO string comes back as the `datetime`, as the local provider returns it. A field the entity does
not declare comes back as stored.

**Idempotency keys share the service's container.** `DocumentIdempotencyKeys` writes collection
`idempotency_keys`, so its records are `documentType` `{feature_environment}{service}_idempotency_keys`
in the container named after the service (the admin API's in its own `admin` container). Every such
container already has `default_ttl = -1`, so the record's `ttl` expires it with nothing further, and
a 280 000-byte answer in base64 stays well under Cosmos's 2 MB item limit.

**Named tasks are Service Bus duplicate detection.** Every task queue has
`requires_duplicate_detection` on, with a one-hour window (`duplicate_detection_window` on the
`service-bus-queue` module), the hour Cloud Tasks keeps a task name. A named task is sent with its
name as the `MessageId`; unnamed tasks get a random one. Each queue belongs to one handler and one
command, so the name alone de-duplicates per `(handled_by, task, name)`. Service Bus applies duplicate detection to scheduled messages as well, so a
named, delayed task keeps its `scheduled_enqueue_time_utc` and is still sent once. A name outside
`TASK_NAME_PATTERN` is refused before anything is sent. Duplicate detection can only be set when a
queue is created, so turning it on replaces every existing queue.

**An app is addressed exactly as a service is.** Nothing in the adapter tells an `App` from a
`Service`; every resource is derived from the deployable's name, so an app called `<name>` needs:

- for each command it handles, a Service Bus queue `{feature_environment}<name>-<command>` (underscores
  in the command become hyphens) from the `service-bus-queue` module, and the entry
  `"<name>:<command>": "<queue>"` in `SERVICE_BUS_QUEUES_JSON` of every deployable that submits it;
- a user-assigned managed identity `{feature_environment}<name>-s`, which `service_identity` answers
  and which a caller's `client_of` admits as the token's `iss`;
- an RSA 2048 Key Vault key `{feature_environment}<name>-s-signing` with `sign` and `verify`, the
  identity holding `Key Vault Crypto User` on that key alone to sign with it. `sign_jwt` names the key
  version in `kid` and `verifying_keys(identity=iss)` reads the enabled versions of that same key
  (`Microsoft.KeyVault/vaults/keys/read`), so every other deployable of the environment holds
  `Key Vault Reader` on the key, which reads its public half and signs nothing.

**Pools consume instead of being pushed.** Service Bus has no push delivery, so `pool_driver()`
returns a driver that receives from the queue or subscription, then replays the push that never
arrived into the same FastAPI app in-process over `httpx.ASGITransport`. Handlers, dependencies,
`publish_command_result` and the exception wrapping all run unchanged.

**A failed command or event waits before it is retried.** Service Bus redelivers an abandoned message
at once, and `abandon_message` in the pinned `azure-servicebus` (7.15) takes no delay, so the driver
holds a failed message before abandoning it: 2 seconds after attempt 1, doubling per attempt to at
most 60 (2, 4, 8, 16, 32 seconds across the default 5 attempts), the attempt being the message's
`delivery_count` plus one, as the route was told. Throughout, the message stays locked: the
`AutoLockRenewer` it was registered with at receive renews its lock (queue locks are at most the
300 seconds Service Bus allows, a listener's subscription lock is its `timeout_seconds`), well
inside the renewer's one-hour ceiling. Nothing is re-sent and nothing is deferred, so
`delivery_count` and the queue's or subscription's `max_delivery_count` keep counting real
deliveries and the last attempt still dead-letters. If the process dies during the delay its lock
expires and Service Bus redelivers the message with its count raised, as it does for a crash in the
handler; a pool that is told to stop abandons a waiting message at once. A waiting message keeps its
place among the pool's 8 concurrent deliveries, so an outage slows receiving rather than piling
locked messages up. An abandon or completion that Service Bus refuses (its lock already lost) is
logged, and the message comes back when its lock expires.

**A trigger delivers its change feed in order, one page at a time.** The pool reads the feed in pages
of 100 with `by_page()` and posts each item of the trigger's `documentType` to the trigger route.
Once every item of a page is delivered it records that page's continuation token (the page
iterator's `continuation_token`) in the lease, so progress is durable from the first page. A post
that fails stops the batch: the pool logs an error naming the trigger, the item id and how many times
in a row that item has failed, waits (twice the poll interval of 2 seconds per consecutive failure,
at most 60 seconds, back to 2 once an item is delivered), and reads again from the last recorded
page, so the items of the failed page that were delivered before it are sent again. The route is
told no attempt: a trigger reads only the item, through `IDocumentChangeFeed`.

**A change that keeps failing is parked.** After `max_delivery_attempts` consecutive failed posts of
one version of one item (the trigger's routing entry; 5 unless the trigger sets it in the services
`terraform.tfvars`, the budget `max_task_attempts` and `max_delivery_attempts` give executors and
listeners), the pool upserts a parked record into the trigger's own lease container, logs an error
naming the trigger, the item and the record, and reads the page again, skipping that version, so the
items after it are delivered. The record's id is `parked-` and the SHA-256 of the item's `id` and
`_lsn`, so parking the same version twice writes one record, and a later version of the item is
delivered as usual. It holds `trigger`, `itemId`, `item` (the change as the feed delivered it),
`failures`, `reason` (the last status or exception) and `parkedAt`. The upsert completes before the
page's continuation is recorded; if Cosmos refuses it, the pool logs that it could not park the item,
backs off, and keeps retrying the item without moving the continuation. The versions skipped are
held in memory until that continuation is recorded, so a replica that restarts or takes the lease
over in between delivers the item again, up to the budget, and parks it again onto the same record.

The lease container needs no Terraform of its own for this: it already exists for every trigger
(`modules/cosmos-change-feed-trigger`), every identity that runs the trigger already holds the data
role on it, and clearing a feature environment empties it with every other container of the
environment's database (`helpers/delete_feature_database.py`), as destroying the environment removes
it. To find parked changes, open the lease container (`<service>-<trigger>-leases`, underscores as
hyphens) in the portal's Data Explorer and run

```
SELECT * FROM c WHERE IS_DEFINED(c.parkedAt)
```

There is no replay tool. Once the handler is fixed, open the item named by `itemId` in the service's
container and save it unchanged (Data Explorer's Update, or an upsert of the same body): the write
puts it at the end of the change feed and the trigger delivers it again. If the item has been written
since `parkedAt` (its `_lsn` is past the one in `item`), the trigger has already delivered the later
version and there is nothing to replay. Then delete the parked record.

While a batch is being delivered the pool renews the lease every 10 seconds, under its etag, so a
handler that runs longer than the lease's 30-second expiry does not let another replica take over.
Renewals and recorded continuations share one lock, so neither sends a stale etag. Before each item
the pool checks that it still holds the lease and that it is not stopping; a replica that lost the
lease, or is stopping, delivers nothing after the item in flight and records nothing for the
unfinished page.

A handler that raises rather than answering counts as a failed post. Any other error reading the
feed or the lease (a Cosmos DB refusal other than the 412 and 404 that mean the lease was lost, a
dropped connection) is logged with its count of consecutive errors and retried with the same backoff;
none of them ends the pool, which stops only when it is told to.

**A delivery's context is read back by the provider** (`docs/ports-and-adapters.md`, section 12).
A listener's post is the flat `data`/`attributes`/`message_id`/`publish_time` body the driver builds;
`ServiceBusEventBus.delivered_attributes` reads it with `ServiceBusMessageBody`, the model
`ServiceBusMessageParser` takes, so the shared error handler keeps a failing listener's actor,
correlation id, causation id and organization id. A command's post carries its attempt as
`x-servicebus-delivery-count`, which `ServiceBusTaskQueue.delivery_attempt` reads back. The Python
SDK's `delivery_count` is the AMQP header's count of earlier deliveries, 0 on the first, so the
driver sends it plus one: the first delivery is attempt 1 and the Nth is attempt N, the count Service
Bus compares with the queue's `max_delivery_count` (`max_task_attempts`) before it dead-letters. The
driver used to send Cloud Tasks' `x-cloudtasks-taskretrycount` instead.
`AzureRuntimeContext.request_trace_id` answers Front Door's `X-Azure-Ref`.
`tests/test_conformance_delivered_attributes.py` runs `TestDeliveredAttributes` with no namespace:
it captures what `ServiceBusEventBus.publish` sends and turns each message into the listener's post
with the pool driver's own `to_request`.

## Running the suite without a subscription

`m test-provider-azure` runs the unit tests and skips every behavioural conformance module whose
estate is absent. Two emulators cover the two ports that have one, and each module is gated on its
own environment rather than on the estate as a whole, so either can be run alone.

Cosmos DB, which covers `test_document_store.py` and `test_transactions.py` in full:

```
docker run -d --name cosmos-emulator -p 8081:8081 -e PROTOCOL=https \
  mcr.microsoft.com/cosmosdb/linux/azure-cosmos-emulator:vnext-preview
```

with `COSMOS_ENDPOINT=https://localhost:8081`, `COSMOS_DATABASE=acme`, `COSMOS_TLS_VERIFY=false`
and `COSMOS_KEY` set to the emulator's well-known key. With `COSMOS_KEY` set the tests create the
database and one container per `Service` member when they are missing; in a real environment, where
no key is set, the estate's Terraform creates them and the tests create nothing.

Azurite, which covers `test_blob_store.py` apart from signing:

```
docker run -d --name azurite -p 10000:10000 \
  mcr.microsoft.com/azure-storage/azurite:latest azurite-blob --blobHost 0.0.0.0 --skipApiVersionCheck
```

`--skipApiVersionCheck` is needed because Azurite refuses a storage API version newer than its own,
and the Azure SDK the adapter pins sends one. Set `BLOB_ACCOUNT_URL=http://127.0.0.1:10000/devstoreaccount1`
and `BLOB_ACCOUNT_KEY` to the emulator's well-known key. With `BLOB_ACCOUNT_KEY` set the tests create
the blob container of every service bucket in `SERVICE_BUCKETS` when it is missing; in a real
environment the estate's Terraform creates them and the tests create nothing. `BLOB_ACCOUNT_KEY` and
`COSMOS_KEY` exist for exactly this: the deployed estate disables local authentication, so in a real
environment neither is set and both clients authenticate as the container's managed identity. A user-delegation SAS needs Entra ID, which
Azurite does not have, so the presigned-URL tests declare themselves unsupported and skip.

The vNext Cosmos emulator expires an item for point reads once its `ttl` has passed, but its
queries keep returning the item; a real account hides it from both.

Key Vault has no emulator. Without `AZURE_KEY_VAULT_URI`, `test_identity.py` runs against
`tests/local_key_vault.py`, which replaces only the Key Vault key client and its cryptography client:
each signing key is a real RSA key held in memory, so the round trip the suite checks (`sign_jwt`,
then `verifying_keys`, then `verified_identity_claims` with `RS256`, `iss`, `aud`, `iat` and `exp`)
exercises the adapter's own header, digest, key id and PEM conversion. `id_token` is the one call it
does not reach: the Entra credential is replaced by one that returns a locally signed token in place of an Entra one.
`test_operator_auth.py` runs the same way, with a minted `X-MS-CLIENT-PRINCIPAL` header and that
credential standing in for the caller's own token.

Service Bus has an emulator (`mcr.microsoft.com/azure-messaging/servicebus-emulator`, which needs a
SQL container beside it and acceptance of Microsoft's licence), but the suite is not wired to it.
`test_event_bus.py`, `test_task_queue.py` and `test_secret_store.py` skip unless
`SERVICE_BUS_NAMESPACE` and `AZURE_KEY_VAULT_URI` point at a real namespace and vault. The task-queue
module routes `<service>:reindex`, `<service>:summarize` and `other:reindex` to queues `<service>-reindex`,
`<service>-summarize` and `other-reindex`, `<service>` being the first `Service` member, which that
namespace must hold with duplicate detection on;
the delivery half of `TestNamedTasks` skips even then, because the provider cannot read back what a
queue delivered, and `test_messaging.py` covers the message the adapter builds. The job-runner and
log-reader modules need a Container Apps job and a Log Analytics workspace; `tests/test_conformance.py`
lists them as not applicable with that reason, and fails when main's suite gains a test this provider
neither registers nor declares.
