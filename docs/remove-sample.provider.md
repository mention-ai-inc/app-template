# Remove the sample on AWS

The AWS sections of `docs/remove-sample.md`, under its section numbers. `<new>` is the real service
added with `docs/add-service.md` before you start.

## 3. Infrastructure and workflow

| File | What |
| --- | --- |
| `infrastructure/terraform/configurations/services/terraform.tfvars` | Delete the `notes` entry of `services`: its pool, its `summarize_note` executor, its listeners, its `purge_notes` job, its server and its triggers. `<new>`'s entry is already there (`docs/add-service.md` section 4). The `topics` stay: they are shared, not the sample's. `m doctor` blocks while the map names a service with no directory, through `infrastructure/cli/provider/declared-deployables`. |

No other Terraform, `m` target, onboarding check, helper, build recipe or workflow names `notes`:
they read the services map and the directories under `services/`.

## 4. Provider tests

Nothing to change. The tests under `control-plane/providers/aws/tests/` take their service from
`control_plane._testutils.deployables.a_service()`, the first `Service` member, and
`aws_under_test.py` builds the conformance queue names, signing-key alias and
`CONFORMANCE_BUCKET_NAME` from it. The `Note` models in `test_changefeed.py` and the `summarize_note`
and `index_note` routes in `test_pool_driver.py` are written in the test and read no route of the
sample.

## 7. Environments

`m terraform-services` destroys the notes cache bucket (`<prefix>--<env>notes-cache`, objects
included), its queues, pipes, subscriptions, ECS services, job, task role, signing key and log
groups. It leaves:

- **Its documents.** Every collection lives in the one table, `<env>acme`, so nothing is destroyed
  with the service. Its items have a `_collection` that starts `<env>notes_`;
  `python infrastructure/cli/provider/helpers/list_feature_database_collections.py --service notes`
  lists those collections in a feature environment. Delete them by hand if the environment is kept.
- **Its images**, tagged `notes-main` in the `<env>services` ECR repository.

## 8. Guidance

`.agents/rules/deployment-plan.md` (`m deploy-notes`, `m deploy-notes-pool-standard`) and
`.agents/skills/deploy-branch/SKILL.md` (the plan's example order, the nightly `purge_notes` job,
`-f services="notes"`) name the sample in examples. Name `<new>` instead, then run
`m sync-agent-parity` and `m check-agent-parity`.
