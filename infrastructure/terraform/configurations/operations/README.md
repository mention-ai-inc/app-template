# Operations

This document outlines the manual steps required to create the Azure operations estate such that its
configuration can be successfully applied with a `terraform apply`.

## Initial creation

1. Create the subscription that every environment lives in, and set every name and id `docs/bootstrap.md`
   section 1 lists in `project.json`, then run `m configure-project -- --apply`.
1. Create a resource group named `operations-0000` (`operations_name`) in `eastus`.
1. Create a storage account named `operations0000tf` (`operations_compact_name` and `tf`) in that resource group.
   - Enable blob versioning, and keep 7 versions.
   - Disable shared key access: the backend authenticates with Entra ID only.
1. Create a blob container in it named `terraform-state`, and grant whoever applies Terraform
   `Storage Blob Data Contributor` on that container. Owner on the subscription does not reach the
   data plane.

Terraform manages everything else, including the production and feature resource groups. The
operations resource group is read as a data source rather than managed, because it holds the state
account that Terraform itself reads from.

## Identities

Operations Terraform creates three federated Entra ID applications. None has a client secret;
`azure/login@v2` exchanges a GitHub OIDC token for each.

| Identity | Federated subjects | Repository variable | Applies |
| --- | --- | --- | --- |
| `Acme GitHub Actions CI` | `<prefix>:ref:refs/heads/main` | `AZURE_CLIENT_ID` (`github_actions_client_id`) | services, admin, MCP and web Terraform; images; feature environments |
| `Acme Pull Request Checks` | `<prefix>:pull_request` | `PULL_REQUEST_CLIENT_ID` (`pull_request_client_id`) | nothing; `validate-schemas` reads demo with it |
| `Acme Terraform` | `<prefix>:environment:operations` | `AZURE_OPERATIONS_CLIENT_ID` (`terraform_client_id`) | operations Terraform only |

`<prefix>` is `github_subject_prefix` in `terraform.tfvars`, the `sub_claim_prefix` GitHub issues for
the repository, which `m github-subject-prefix` prints: `repo:<owner>@<owner id>/<repo>@<repo id>`
for a repository with immutable subject claims (every new repository), `repo:<owner>/<repo>` for
one with the legacy format. Entra matches subjects exactly, so a wrong prefix fails every sign-in
with `AADSTS700213`.

The CI identity holds nothing on the subscription. Its roles (`github_actions_roles` in
`modules/permissions`):

| Scope | Roles |
| --- | --- |
| production and feature resource groups | Contributor, Storage Blob Data Contributor, Role Based Access Control Administrator (conditioned) |
| production and feature key vaults | Key Vault Secrets Officer, Key Vault Crypto Officer |
| operations resource group | Reader, Role Based Access Control Administrator (conditioned) |
| operations key vault | Key Vault Secrets User |
| DNS zone | DNS Zone Contributor, for the records each environment's hosts need |
| container registry | AcrPush |
| `static-assets` container | Role Based Access Control Administrator (conditioned) |
| `terraform-state` container of the state account | Storage Blob Data Contributor |
| feature Cosmos DB account | Cosmos DB Built-in Data Contributor |

The pull request identity holds Reader on the feature resource group and Cosmos DB Built-in Data Reader
on the feature account. Demo's services configuration adds Key Vault Secrets User on the feature
vault's `CLERK-SECRET-KEY`, which does not exist yet when operations is first applied.

Each Role Based Access Control Administrator assignment carries an ABAC condition that lets it
create and delete role assignments only of the roles the deploy configurations assign at that scope:
`deploy_assigned_roles` in `modules/permissions`, plus that environment group's job-operator role.
A role a deploy configuration starts assigning goes into `modules/permissions` first, and operations
Terraform is applied before the configuration that assigns it; the services and admin tests fail
when a configuration assigns a role outside the list.

The Terraform identity holds Owner on the subscription, Key Vault Secrets Officer on the production
and feature key vaults (operations writes admin's sign-in secret there), and Storage Blob Data
Contributor on the `terraform-state` container. Owner implies none of these data-plane roles. It
also needs a Microsoft Graph application permission to update the Entra applications, which
Terraform cannot grant to itself. Operations declares `Application.ReadWrite.OwnedBy` as the
`Acme Terraform` application's required resource access, and two steps stay manual, for a person
who holds Privileged Role Administrator or Global Administrator in the tenant, once, after the
first apply:

1. Consent to the permission by assigning the app role to the Terraform service principal.
   `az ad app permission admin-consent` returned without creating the assignment in a trial, so
   assign it directly:

   ```sh
   TERRAFORM_SP=$(terraform -chdir=infrastructure/terraform/configurations/operations output -raw terraform_service_principal_object_id)
   GRAPH_SP=$(az ad sp show --id 00000003-0000-0000-c000-000000000000 --query id --output tsv)
   az rest --method POST --uri "https://graph.microsoft.com/v1.0/servicePrincipals/$TERRAFORM_SP/appRoleAssignments" \
     --body "{\"principalId\": \"$TERRAFORM_SP\", \"resourceId\": \"$GRAPH_SP\", \"appRoleId\": \"18a4783c-866b-4cc7-a460-3d5e5662c884\"}"
   ```

2. Make the Terraform service principal an owner of the five applications it updates, because
   `Application.ReadWrite.OwnedBy` reaches only applications it owns:
   `az ad app owner add --id <application id> --owner-object-id "$TERRAFORM_SP"` for the
   `Acme GitHub Actions CI`, `Acme Pull Request Checks`, `Acme Terraform`, `Acme Admin` and `Acme Admin (feature)`
   applications (`az ad app list --display-name "<name>" --query "[].appId"`).

Operations ignores changes to the applications' owners, so a later apply, by a person or by the
Terraform identity, keeps them; and because the permission is declared in Terraform, no apply
removes it. Granting `Application.ReadWrite.All` instead would make the owners unnecessary, and
would let the Terraform identity change every application in the tenant.

Its only federated subject is the `operations` GitHub environment. Create that environment in the
repository settings with deployment branches limited to `main`, required reviewers where GitHub
offers them (a public repository, or GitHub Enterprise for a private one; `docs/bootstrap.md`
section 8 says what to do without them), and an environment variable `AZURE_OPERATIONS_CLIENT_ID`
set to `terraform_client_id`. The Deployment
workflow's `operations` job is the only job that declares it, and runs only when a dispatch ticks
`terraform_operations`. A person with Owner on the subscription, Key Vault Secrets Officer on the
vaults and Storage Blob Data Contributor on the state container can still apply operations from a
laptop, signed in as themselves.

## Initial identity setup

1. Grant whoever applies Terraform first `Owner` on the subscription, `Storage Blob Data Contributor`
   on the `terraform-state` container, and the Key Vault roles `docs/bootstrap.md` section 1 lists.
   - `Owner` rather than `Contributor`, because the configuration creates role assignments.
   - Keep it for as long as they apply operations Terraform locally, or create feature environments
     or apply the other configurations from a laptop; `m create-feature-environment` and
     `m terraform-*` sign in as whoever is logged in to `az`.
1. After the first apply, set the repository variable `AZURE_CLIENT_ID` to `github_actions_client_id`,
   create the `operations` environment as above with `AZURE_OPERATIONS_CLIENT_ID` set to
   `terraform_client_id`, and take the two Graph steps above.
1. Once demo exists, set the repository variable `PULL_REQUEST_CLIENT_ID` to `pull_request_client_id`.

## Admin's Entra applications

Operations owns the Entra applications the admin API's built-in auth signs staff in with, so the CI
identity needs no Graph permission: `Acme Admin` for production and `Acme Admin (feature)`, which
every feature environment shares. Each gets a client secret, written as `ADMIN-ENTRA-CLIENT-SECRET`
into its environment group's key vault; the admin configuration reads both through
`admin_client_ids` and `admin_auth_client_secret_ids`. The feature application's redirect URIs are
the admin hosts of the feature environments in `admin_feature_environments`; an admin deployed in a
feature environment that list does not name serves its login page, but Entra refuses the sign-in.
Add the environment and apply operations before relying on its admin. Assign staff to each
application under Enterprise applications, because both require assignment.

The custom `acme-production-job-operator` and `acme-feature-job-operator` roles (start a Container
Apps job and read its executions) are defined here too, assignable only inside their resource
group, because the CI identity cannot create role definitions. Admin assigns them to its own
identity and to `backfill_operators`.

## Upgrading a deployment applied before these identities

Before this change the CI identity held Contributor, Key Vault Secrets User and Storage Blob Data
Contributor on both environment groups, User Access Administrator on the feature group and AcrPush
and Key Vault Secrets User on the operations group; the Terraform identity federated `main` and
`environment:production`; and each admin workspace created its own Entra application, client
secret and job-operator role. In this order:

1. **Operations, as a person, before the change merges.** The admin configuration reads outputs
   only this apply creates, so a merge deploy that applies admin before it fails. From a checkout
   of the change, signed in as someone with Owner, the Key Vault roles and state access, run
   `m terraform-plan-operations`, then `m terraform-operations`. To keep production admin's
   Entra application (its client id and its staff assignments) rather than create a new one, import
   it first:
   `terraform -chdir=infrastructure/terraform/configurations/operations import 'azuread_application.admin["production"]' /applications/<object id>`
   and the same for `'azuread_service_principal.admin["production"]'` with
   `/servicePrincipals/<object id>` (`az ad app list --display-name "Acme Admin"`). Without the
   import, the apply creates a new application and staff must be assigned to it again. The apply
   removes the CI identity's User Access Administrator, its group-scoped Key Vault Secrets User, its
   AcrPush and Key Vault Secrets User on the operations group and its `environment:production`
   subject, adds the roles above, removes the `main` and `environment:production` subjects from the
   Terraform identity, and creates the job-operator roles and admin's applications.
   From here on a workflow signs in only if `AZURE_CLIENT_ID` names the CI identity (step 2).
2. **GitHub.** Create the `operations` environment and its variable, and take the two Graph steps,
   as above. Check that `AZURE_CLIENT_ID` is `github_actions_client_id`; if it was set to
   `terraform_client_id`, change it, or the next deploy runs as subscription Owner.
3. **Admin, in every workspace.** Apply admin Terraform in production (dispatch the Deployment
   workflow with `admin`) and in each feature environment that runs admin
   (`FEATURE_ENVIRONMENT=<env> m terraform-admin`). The CI identity can run this apply. It:
   - forgets the workspace's own Entra application, service principal and password (`removed`
     blocks; nothing is deleted in Entra), deletes its `<env>ADMIN-AUTH-CLIENT-SECRET`, and points
     built-in auth at the operations application and `ADMIN-ENTRA-CLIENT-SECRET`;
   - forgets the workspace's `<env>acme-job-operator` role and its assignment to `<env>admin-s`
     (also `removed` blocks) and assigns the operations job-operator role instead;
   - creates `<env>admin-backfill`, moves the backfill job onto it, and narrows `<env>admin-s`'s
     Cosmos DB data role from the database to admin's container and its trigger's lease container.
     The data role is replaced, not edited, so the admin API and its trigger pool can fail to write
     for the minutes Cosmos DB takes to propagate the new assignment; apply in a quiet window.
4. **Clean up by hand, as a person with Owner and Graph rights**, what step 3 forgot:
   - in every workspace, the old role assignment and definition:
     `az role assignment delete --assignee <admin-s principal id> --role <env>acme-job-operator --resource-group <group>`,
     then `az role definition delete --name <env>acme-job-operator --scope <group id>`;
   - each feature environment's old `<env>Acme Admin` application:
     `az ad app delete --id <application id>`; in production, if you imported the application in
     step 1, delete its old `container-app-built-in-auth` password instead
     (`az ad app credential delete --id <application id> --key-id <key id>`), keeping the one
     operations created.

## Giving a deployed product's pull request checks their own identity

Operations stops accepting `pull_request` for the CI identity, and demo's services configuration reads
`pull_request_service_principal_object_id`, which only that apply creates. In this order:

1. Apply operations from a checkout of the change, before it merges. From then on the checks of an open
   pull request that has the old workflow fail to sign in until its branch takes `main`.
2. If the `Acme Terraform` identity applies operations, make it an owner of `Acme Pull Request Checks`.
3. Merge. The push deploys demo, whose services apply grants the identity the Clerk key.
4. Set `PULL_REQUEST_CLIENT_ID`. Until then `validate-schemas` passes with a warning.

## Register resource providers

Register these resource providers on the subscription before creating the state storage account;
the account and the first apply fail against an unregistered provider:

- Microsoft.App
- Microsoft.Cdn
- Microsoft.ContainerRegistry
- Microsoft.DocumentDB
- Microsoft.KeyVault
- Microsoft.ManagedIdentity
- Microsoft.Network
- Microsoft.OperationalInsights
- Microsoft.ServiceBus
- Microsoft.Storage
- Microsoft.Cache

## Secrets

The configuration creates the three key vaults but not the secrets in them, because their values come
from third parties. Add these by hand before applying `services`, `mcp`, or `admin`:

| Vault | Secret |
| --- | --- |
| operations | `SENTRY-DSN` |
| production, feature | `CLERK-SECRET-KEY`, `CLERK-WEBHOOK-SECRET`, `GEMINI-API-KEY`, `LOGFIRE-WRITE-TOKEN` |
| operations | `VERCEL-TERRAFORM-API-KEY` |

Key Vault secret names admit only letters, digits, and hyphens, so the environment variable names the
application reads are spelled with hyphens here and translated back by the configurations.
