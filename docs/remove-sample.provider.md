# Remove the sample on Azure

The Azure sections of `docs/remove-sample.md`, under its section numbers. Sections not listed here
need nothing on Azure.

## 3. Infrastructure and workflow

| File | What |
| --- | --- |
| `infrastructure/terraform/configurations/services/terraform.tfvars` | Delete the `notes` entry of `services`. The new service's entry is already there (`docs/add-service.md` section 4); `m doctor` blocks while either is out of step with `services/`. |
| `infrastructure/terraform/configurations/admin/terraform.tfvars` | Set `impersonated_services` to `["<new>"]`, the service `internal/admin/admin/seed/auth.py` signs as once section 2 is done. Admin holds sign on the keys of exactly the services listed, so list the one the seed uses, not every service. |

The `m` targets, their scripts and helpers, the image recipes and the workflows name no service: they
read the deployables from Terraform output and from `m deployment-settings`.

## 4. Shared kernel

Nothing. The provider tests take their service from `control_plane._testutils.deployables` and
follow the `Service` enum.

## 7. Environments

On Azure the service's storage is declared, so the first `m terraform-services` without the entry
deletes it with everything in it: the `notes` container of the environment's Cosmos DB database, with
every note, outbox and audit document; its change-feed lease containers (`notes-*-leases`); its blob
container `<environment>notes-cache`; and its signing key `<environment>notes-s-signing`, which Key
Vault keeps soft-deleted for the vault's retention period. Back up any of that before applying if the
environment's notes matter.

Two things stay behind:

- The images, in the registry repository `<environment>services/notes`. Delete it with
  `az acr repository delete --name <operations_compact_name> --repository <environment>services/notes`.
- The `notes` rows the Log Analytics workspace already holds, which age out with its retention.

## 8. Guidance that names notes

`docs/bootstrap.md` (the demo walkthrough), the `deployment-plan` rule (`m deploy-notes`,
`m deploy-notes-pool-standard`), the `deploy-branch` skill (its plan example and the nightly
`purge_notes` job) and the `investigate-systems` skill's `references/azure-access.md` (its container
and log queries) name `notes` as the example service. Point them at the new service, then run
`m sync-agent-parity` and `m check-agent-parity`.
