# Remove the sample: Google Cloud

Sections 3, 4, 7 and 8 of `docs/remove-sample.md`, for a product on Google Cloud. The section
numbers match that file. Everything not listed here reads the services and apps the product declares
and needs nothing: the deploy scripts, `m doctor`'s `declared-deployables` hook, the Cloud Build
recipes, `m inspect-demo-serving` and `m inspect-demo-summary-errors` (the first declared service, or
`SERVICE=<name>`).

## 3. Infrastructure and workflow

| File | What |
| --- | --- |
| `infrastructure/terraform/configurations/services/terraform.tfvars` | Remove the `notes` entry from `services`. The new service's entry is already there (section 0 of `docs/remove-sample.md`); listeners of other services or apps that subscribe with `source_service_name = "notes"` go with it. `m check-cloud-onboarding` plans this file against mocked providers and fails on an executor whose pool its entry does not declare; `m doctor` blocks while a service directory and the `services` map disagree. |
| `infrastructure/terraform/configurations/services/moved.tf` | Delete the three `moved` blocks whose `from` is `google_firestore_field.event-ttl["notes"]`, `command-ttl["notes"]` and `audit-ttl["notes"]`. They carry the template's own TTL policies to their current addresses; no environment of the product holds the old ones. Keep the three module `moved` blocks above them. |
| `infrastructure/cli/provider/onboarding.mk` | `verify-demo-endpoints` checks the notes REST routes, `inspect-demo-summary-queue` the `summarize_note` command queue, and `demo-note` a stored note and its `SummarizeNote` command. They test the sample by design: point them at the new service's health route, a route it publishes and one of its command queues, or delete them, with their names in the `.PHONY` line and `docs/bootstrap.md` section 7. |
| `infrastructure/cli/provider/helpers/demo_note.py` | Reads a note from `<env>notes_<organization>_note` and retries its `SummarizeNote` command from `<env>notes_commands`. Delete it with `demo-note`, or rewrite it for one of the new service's aggregates and commands. |
| `docs/bootstrap.md` | Its opening paragraph, section 7 and "Summary diagnostics and recovery" describe the first deploy as the notes walkthrough with `verify-demo-endpoints` and `demo-note`; describe the new service's instead. Step 4 of "Updating an environment deployed before secrets became references" names the notes TTL `moved` blocks; drop the step with them. |

## 4. Shared kernel

The provider tests need nothing. `control-plane/providers/gcp/tests/` runs against
`control_plane._testutils.deployables.a_service()`, the first `Service` member, and the FireStorage
tests give that service the cache bucket themselves, so they pass whatever `SERVICE_BUCKETS` holds.
The deploy, health-wait, index-adoption, deployable-names and `declared-deployables` tests name an
invented service and read no route.

`infrastructure/cli/provider/tests/test_onboarding.py` tests `demo_note.py`: delete or rewrite those
tests with the helper (section 3).

## 7. Environments

Applying `m terraform-services` removes the notes Cloud Run services and jobs, Cloud Tasks queues,
Pub/Sub subscriptions, Eventarc triggers, Cloud Scheduler job, document indexes, cache bucket, service
account and the TTL policies on its collections. It leaves, in each environment's Firestore database
(`(default)` in the feature or production project):

- `<env>notes_<organization id>_note`, one collection per organization that made a note;
- `<env>notes_events`, `<env>notes_commands`, `<env>notes_audit` and `<env>notes_idempotency_keys`.

`<env>` is the feature environment's prefix, `demo` for the demo, and empty in production. Delete
them in the Firestore console, or with
`gcloud firestore bulk-delete --collection-ids=<ids> --project=<project>` (it asks before
deleting). The `notes` images are under `<env>services/notes` in the project's Artifact
Registry; delete them with `gcloud artifacts docker images delete`.

## 8. Guidance that names notes

`.agents/rules/deployment-plan.md` and `.agents/skills/deploy-branch/SKILL.md` name `notes` as the
scaffold's service in their examples (`m deploy-notes`, `-f services="notes"`); name the new service
instead. `.agents/rules/firestore-indexes.md` declares indexes on a `note` collection as an
illustration and stays valid. Then `m sync-agent-parity` and `m check-agent-parity`.
