# control-plane-provider-aws

The Amazon Web Services data plane behind the ports in `control-plane/control_plane/application/ports/`:
DynamoDB as the document store and transaction, SNS as the event bus, SQS as the task queue, S3 as
the blob store, Secrets Manager, KMS-backed identity, DynamoDB Streams as the document change feed,
and an SQS long-polling pool driver.

Installing this distribution is what selects AWS — it registers `aws` in the `acme.cloud_provider`
entry-point group, and `control_plane.providers.registry` picks it up. Nothing in `control-plane` imports it.

Run its suite with `m test-provider-aws`. It needs no AWS credentials: the tests stand up a
[moto](https://github.com/getmoto/moto) server and point the adapters at it with `AWS_ENDPOINT_URL`.

`tests/test_conformance_suite.py` runs the shared behavioural suite in
`control-plane/tests/application/ports/conformance/` against these adapters. It imports the suite's test
classes and its `tests/conftest.py` re-exports the suite's fixtures, overriding only
`provider_under_test` so the entry in `tests/aws_under_test.py` is the one under test. That is a
detour: `PROVIDERS_UNDER_TEST` lives in a file `main` owns, and a cloud branch may not edit it, so
the registry cannot yet accept a provider from a branch. `tests/` deliberately has no `__init__.py`
and the manifest sets `pythonpath = ["../.."]`, which is what lets `tests.application.ports...`
resolve to the suite in `control-plane/tests/` rather than to this directory.

## How the document store is laid out

One DynamoDB table holds every collection.

| | |
| --- | --- |
| `pk` | `<feature environment><service>_<collection>#<document id>` |
| `sk` | `root` for the document, `sub#<subentity name>#<subdocument id>` for a subentity |
| `_collection` | the collection id, on root items only — the hash key of the collection GSI (`gsi1`) |
| `_document_id` | the document id — the range key of that GSI |
| `_version` | the optimistic-concurrency token: a fresh random token on every write, so it never repeats for a document id |
| `_subcollection_metadata` | subdocument ids per subentity name, as on the other providers |
| `ttl` | the port's `EXPIRY_FIELD`, as a Number of whole epoch seconds; the table's TTL attribute |

A document and its subentities share one partition key, so reading a document deeply is one `Query`
and writing it is one transaction. Collection-wide reads (`query`, `count`, `query_ids`) go through
the sparse collection GSI, which only root items enter.

A unit of work buffers its writes and commits them with one `TransactWriteItems`. Every document
read inside the block is pinned: a write to that document carries `ConditionExpression
_version = <the token that was read>`, and a document that was only read gets a `ConditionCheck`.
DynamoDB cancels the transaction if any condition fails, and the adapter turns that into
`ApplicationError(TRANSACTION_CONFLICT)`.

An `Update` never creates an item: it carries `attribute_exists(pk)` beside any version condition and
asks for `ReturnValuesOnConditionCheckFailure: ALL_OLD`. When the cancellation reasons show that every
failed condition belongs to an `Update` whose item came back absent, the adapter raises
`ApplicationError(RESOURCE_NOT_FOUND)`; a failed condition that returned the item (its version moved),
a failed `ConditionCheck`, a `TransactionConflict`, or a failure on any `Put` or `Delete` keeps it
`TRANSACTION_CONFLICT`. Either way the transaction wrote nothing.

`TransactWriteItems` allows one operation per item, so the writes a block makes to one document
compose into one as they are buffered, in call order: two `update_fields` keep every field either
names, the later value of a field both name, and the sum of two `Increment`s; an `update_fields`
after a `set` is applied to the item being put; a `delete` replaces whatever came before it. An
`update_fields` after a `delete`, or one whose `ArrayUnion` or `ArrayRemove` finds the document
absent when it reads it, raises `RESOURCE_NOT_FOUND` when it is called. `ArrayUnion` and
`ArrayRemove` are resolved against the document as the earlier writes leave it. The composed write
carries the one version condition for that document.

Every write (`set`, `create`, `set_merge`, `field_set`, `mutate_fields`, `update_fields`) stores a new
random token rather than incrementing the old one. A counter would start again when a document is
deleted and created again, so a block that read the first life of a document could commit over the
second; a random token cannot repeat, so that commit conflicts as an overwrite would.

Items written before the tokens hold `_version` as a Number. Nothing rewrites them: a read pins that
Number, the condition compares it as a Number, and the item's next write replaces it with a token.
An item with no `_version` at all is pinned as `attribute_exists(pk) AND attribute_not_exists(_version)`.

`exists(..., uow=...)` pins what it saw the same way. A document seen absent is pinned as absent,
which becomes `attribute_not_exists(pk)` on the write or on a `ConditionCheck`, so two blocks that
both see a document absent and both `set` it end with one commit and one conflict.

`create` is a single `PutItem` with `attribute_not_exists(pk)` outside any unit of work; a failed
condition answers `False`. A model with subentities is refused, because its subdocuments are
separate items that one conditional put cannot cover.

`query_fields` reads the collection GSI with a `ProjectionExpression` naming the requested fields
and the filtered ones, filters in the adapter, and returns only the requested fields.

### Expiry

`to_item`, `from_item` and the update expressions treat the `ttl` field specially: an aware
`datetime` is written as a Number of epoch seconds, rounded up so a document never expires before
the instant it was given, and a Number is read back as the aware `datetime`. The change feed
converts it back too. The table's TTL is enabled on `ttl` in
`infrastructure/terraform/modules/dynamodb-table/`. DynamoDB deletes an expired item within a few
days, not at the instant, so an expired document may still be read until then.

Items written before this conversion hold `ttl` as an ISO string. They read back as the same aware
`datetime`, but DynamoDB never expires them; they expire once something rewrites their `ttl`.

## Named tasks

`SqsTaskQueue.add_task(..., name=...)` sends to the same standard queue as an unnamed task, so a
named task keeps its delay. Before sending it claims the name with a conditional `PutItem` in the
document table, at `pk = <feature environment>task-name#<handled_by>#<task>#<name>`, `sk = root`,
written with `sent = false`; once `SendMessage` has succeeded it sets `sent = true`. The item has no
`_collection`, so it stays out of the collection GSI, and no trigger's partition prefix matches it.

A claim marked sent means the task was already submitted: the call returns without sending. A claim
still marked unsent means an earlier call claimed the name and then crashed or failed before its
send was confirmed, so the call takes the claim over and sends. A named task is therefore never
lost, and at worst delivered twice: when the first call's send landed but its mark did not, or when
two calls race while the claim is unsent. Executors already tolerate a repeat delivery. Claims
written before the `sent` attribute existed carry none and are treated as sent.

A claim holds its name for one hour after the later of submission and the task's scheduled time.
It carries that instant as its `ttl`, so DynamoDB removes it, and the claim condition
(`attribute_not_exists(pk) OR ttl < now`) treats a claim past it as gone even before DynamoDB has
deleted it. An hour covers the port's five-minute floor and every outbox re-submission of a
delayed command up to its delivery, and matches what Cloud Tasks keeps a name for.

The pool driver honours a scheduled time beyond the 15-minute `DelaySeconds` ceiling: a command
received before its `scheduled_time` is sent back to its queue with the remaining delay, up to 15
minutes at a time, and the received copy is deleted after the new one is sent. It is not delivered
early, and the deferral does not count against the queue's receive limit. The re-send is
at-least-once: a crash after the send and before the delete delivers the command twice.

## Configuration

| Variable | Meaning |
| --- | --- |
| `AWS_REGION` | Region for every client. |
| `AWS_ACCOUNT_ID` | Deployment id; looked up with STS when absent. |
| `AWS_ENDPOINT_URL` | Points every client at a local emulator. Presigning ignores it. |
| `DYNAMODB_TABLE_NAME` | The one document table, which also holds named-task claims; required. Terraform sets it to `{env}acme` on every deployable. |
| `DYNAMODB_COLLECTION_INDEX` | The collection GSI; `gsi1` by default. |
| `EVENT_TOPIC_ARNS_JSON` | Topic name as `topics` in the services configuration declares it, without the environment prefix, to topic ARN, for the event bus. Publishers pass the environment's own name (`demodomain_events`); the bus looks it up without the prefix. |
| `SQS_EXECUTOR_QUEUES_JSON` | `"<service>:<command>"` to queue URL. |
| `SQS_LISTENER_QUEUES_JSON` | `"<service>:<listener>"` to the list of queue URLs. |
| `SQS_TRIGGER_QUEUES_JSON` | `"<service>:<trigger>"` to queue URL. |
| `EXECUTOR_POOLS_JSON` | `"<service>:<command>"` to pool name, for `ITaskQueue.get_url`. |
| `CONTAINER_CONCURRENCY` | Messages a pool handles at once. |
| `HANDLER_TIMEOUT` | Seconds a pool gives one handler. |
| `S3_PRESIGN_ENDPOINT_URL` | Overrides the endpoint presigned URLs point at. |

## The pool driver

Every other cloud pushes work at a pool over HTTP. SQS cannot push, so `AwsProvider.pool_driver()`
returns an `SqsPoolDriver` that replays the push that never arrived: it long-polls the queues named
for the routes the pool serves, and dispatches each message into the same FastAPI app in process,
over `httpx.ASGITransport`, at the path the cloud would have called.

- A command message is an envelope from `SqsTaskQueue.add_task`, so the driver unwraps it and
  restores the body, query parameters, and headers the executor route expects, and adds the
  message's `ApproximateReceiveCount` as `x-sqs-approximate-receive-count`, which
  `SqsTaskQueue.delivery_attempt` reads as the command's attempt. A command whose `scheduled_time`
  has not arrived goes back on its queue delayed instead (see Named tasks), which starts its count
  again.
- A listener message is the SNS notification, posted through unchanged for `SnsMessageParser`.
  `SnsEventBus.delivered_attributes` reads the same notification with `SnsNotification` for the
  shared error handler, `Binary` attributes decoded by `SnsMessageAttribute.text()` as the parser
  decodes them (`docs/ports-and-adapters.md`, section 12). A body it cannot read, including a
  `Binary` attribute that is not base64 of UTF-8 text, answers no attributes rather than raising.
- A trigger message is an EventBridge Pipes batch of DynamoDB stream records, so the driver posts
  each record separately and keeps the message until every one of them is accepted.

A request through the ALB carries `X-Amzn-Trace-Id`; `AwsRuntimeContext.request_trace_id` answers its
`Root`.

A message is deleted only after the route answers 2xx; anything else leaves it for redrive to the
dead-letter queue the Terraform provisions. `CONTAINER_CONCURRENCY` bounds how many messages are in
flight.

From the moment a message is received until its handler finishes, the driver keeps it invisible:
every third of the queue's `VisibilityTimeout` (read once per queue with `GetQueueAttributes`) it
calls `ChangeMessageVisibility` to push the timeout out again. So a message waiting for one of the
`CONTAINER_CONCURRENCY` slots, or a handler that runs longer than the queue's timeout, is never
received a second time while the first run is still going, and never climbs towards the queue's
`maxReceiveCount` while it waits. The extensions stop when the handler finishes; a message that
was not deleted then reappears within one visibility timeout, as before. SQS caps a message's total
invisibility at twelve hours from its first receipt.

`HANDLER_TIMEOUT` is enforced by the driver, not by HTTP: `httpx.ASGITransport` applies no timeout,
so each attempt runs under `asyncio.timeout(HANDLER_TIMEOUT)`. A handler that overruns is cancelled
and its message left for redelivery. Cancellation reaches an `async def` route; a plain `def` route
runs in a worker thread, which the driver stops waiting for but cannot stop.

`SIGTERM` stops the pollers so ECS can drain a task. A poller does not abandon a long poll that is
already waiting: SQS may hand messages to a request whose caller has gone, and those would stay
hidden for a visibility timeout and use up a receive. It lets the receive return, within the
20-second wait, handles what it returned, and then exits. The pool module gives a stopping task 120 seconds, the
most Fargate allows, before ECS kills it; a handler still running then is cut off and its message
delivered again.

An SQS call that fails never stops the pool. A failed receive is logged and that queue's poller
pauses, from one second doubling up to twenty, before it receives again; the other queues carry on.
A failed delete is logged and the message is delivered again once its visibility runs out, which
executors and listeners already tolerate.

## Where AWS cannot keep the port's promise

- **Collection queries read the whole collection.** DynamoDB has no ad-hoc query planner, so
  filters, sorting, and cursors are applied in the adapter after the GSI hands back the collection.
  Everything correct, nothing pushed down; a collection that outgrows a page of results wants its
  own GSI.
- **Collection queries are eventually consistent.** A GSI cannot be read consistently, so `query`,
  `count`, `query_ids`, and `query_one` may not see a write that has just committed. `get`,
  `get_many`, and `exists` read the base table consistently and always do.
- **A unit of work may touch at most 100 documents.** That is the `TransactWriteItems` limit,
  counting condition checks on documents that were only read.
- **`ArrayUnion` and `ArrayRemove` cost a read.** DynamoDB cannot deduplicate a list server side, so
  the adapter reads the document, computes the new list, and writes it back under a version
  condition. Outside a unit of work `mutate_fields` rereads and retries when the condition fails,
  up to `MUTATE_ATTEMPTS` (10) times, and then raises `ApplicationError(TRANSACTION_CONFLICT)`;
  inside one the read is pinned, so a concurrent change aborts the commit with `TRANSACTION_CONFLICT`.
  `Increment` and plain assignments are native `ADD` and `SET` and cost nothing extra.
- **A task scheduled further out than 15 minutes costs a round trip per 15 minutes.**
  `DelaySeconds` caps there, so the pool driver re-sends an early command with the remaining delay
  until its time arrives.
- **Named-task de-duplication is the adapter's, not SQS's.** SQS FIFO de-duplicates but takes no
  per-message delay, so names are claimed in DynamoDB and the queue stays standard. A second call
  with a name whose send was confirmed is dropped; one whose send was not confirmed sends again, so
  a crash between claim and send costs at worst a duplicate, never the task. SQS standard also
  delivers at least once, so an executor must tolerate a repeat delivery.
- **A long-delayed command is re-sent at least once.** The pool driver sends the deferred copy and
  then deletes the copy it received. A crash between the two leaves both on the queue, so the
  command is delivered twice. Deleting first would turn the same crash into a lost command.
- **`ITaskQueue.get_url` names a pool that does not listen.** An ECS pool has no inbound address at
  all — it polls. The URL identifies the pool and the command, and is the path the driver replays.
- **`IIdentity.id_token` is a KMS-signed JWT.** AWS has no equivalent of GCP's minted ID token; a
  caller that wants AWS-native authentication wants SigV4.
- **Every deployable signs with its own KMS key.** A service's or app's identity is its task role,
  `{env}<name>-s`, and `KmsIdentity` signs with the key aliased `alias/{env}<name>-s`. The services
  Terraform creates one RSA_2048 `SIGN_VERIFY` key per service and app (`identity.tf`); each role may
  `kms:Sign` and `kms:DescribeKey` with its own key and `kms:GetPublicKey` on every deployable's key,
  because an impersonation token is verified against whichever issuer signed it. Admin has no key
  of its own: it mints impersonation tokens as a service, so its role may sign with the services'
  keys.
- **Secret versions are stages.** Secrets Manager has no integer version sequence: `latest` maps to
  `AWSCURRENT`, a UUID maps to `VersionId`, and anything else is treated as a version stage label.
- **`get_saved_at` is recorded by the adapter.** S3's `LastModified` only has whole-second
  resolution, so `insert` stamps `x-amz-meta-saved-at` and `get_saved_at` prefers it, falling back
  to `LastModified` for objects written by a presigned upload.
