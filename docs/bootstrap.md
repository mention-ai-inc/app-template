# Bootstrap on AZURE

Start with `docs/getting-started.md`. Generate a product repository and configure its identity before
following this guide. The selected cloud is already on your product's main branch. Keep project.json
as the nonsecret setup input and use configure-project after each group of new identifiers.

The foundation steps below are manual account setup. They are not performed by new-project or doctor.
A first deployment is demo with web and notes; optional integrations are disabled. New accounts have
provider quotas and resource charges: inspect plans and review them before applying infrastructure.

## 1. Azure, by hand

Terraform cannot create the subscription it runs in, the storage account it keeps its state in, or the
identity it uses to do either. Those come first, manually, exactly once.

Every identifier below is a field of `cloud_values` in `project.json`. `m configure-project -- --apply`
writes it into the Terraform, the `m` targets, the agent guidance and this guide; never type it into
those files yourself (`docs/rename.provider.md`). Until a field is set, the files carry a placeholder
that follows the rules below but names nothing of yours.

1. Create or pick the subscription, and set `subscription_id` and `tenant_id` to its id and its tenant
   id.
2. Choose the resource names and set them, with `region`, before creating anything. Azure names these
   resources globally, so pick names nobody else holds:

   | Field | Names | Rule |
   | --- | --- | --- |
   | `operations_name` | the operations resource group and its Key Vault `<name>-kv` | 3–21 characters |
   | `production_name`, `feature_name` | that environment's resource group, Key Vault `<name>-kv`, Service Bus namespace, Cosmos DB account, Container Apps environment and Front Door profile | 6–21 characters |
   | `operations_compact_name` | the container registry, the operations storage account, and the Terraform state storage account `<name>tf` | 5–22 characters |
   | `production_compact_name`, `feature_compact_name` | that environment's storage account | 3–24 characters |

   The first three take lowercase letters, digits and single hyphens, starting with a letter and
   ending with a letter or digit; the compact ones take lowercase letters and digits, starting with a
   letter. The limits are Azure's: a Key Vault name is at most 24 characters including `-kv`, a
   Service Bus namespace at least 6, a storage account 3 to 24 including `tf`, a registry at least 5.
   `m configure-project` refuses a value outside them. Run `m configure-project -- --apply`; from then on
   this guide shows your names.
3. Register the resource providers section 2 lists (`az provider register --namespace <name>`, then
   wait for `az provider show --namespace <name> --query registrationState` to say `Registered`). A
   new subscription has even `Microsoft.Storage` unregistered, and the next step fails with
   `SubscriptionNotFound` until it is. Then create the operations resource group `operations-0000`
   in the deployment region. It is the only resource group Terraform treats as pre-existing (`data "azurerm_resource_group" "operations"`);
   the production and feature groups are created by the first apply.
4. Create a storage account named `operations0000tf` in that group, with a blob container named
   `terraform-state`. Turn on versioning and blob soft delete, turn off public blob access, and grant
   yourself **Storage Blob Data Contributor** on the `terraform-state` container. The backend is
   configured with `use_azuread_auth = true`, so it reads and writes state as you through the data
   plane and never uses the account key: Owner alone gets `AuthorizationPermissionMismatch`, and
   leaving shared-key access enabled does not help. Disable shared-key access. State locking uses
   blob leases; there is no separate lock table to create. `m doctor -- --stage cloud` reads the
   container's blobs the same way.
5. Grant yourself, for the first apply only, roles that Owner does not imply because they are
   data-plane rather than control-plane: **Key Vault Secrets Officer** and **Key Vault Crypto Officer**
   at the subscription scope. Terraform writes secrets and creates the per-service signing keys through
   the vault's data plane, and an RBAC-authorized vault refuses both to a principal that only holds
   Owner.
6. Set `engineer_email` and `engineer_object_id` to a real engineer's sign-in address and directory
   **object id**. Azure role assignments address principals by object id, and an assignment to one
   that does not exist fails the first apply half way through. The GitHub repository and the domain
   come from `github_repository` and `domain`. Apply the configuration again.
7. Set `github_subject_prefix` in `infrastructure/terraform/configurations/operations/terraform.tfvars`
   to what `m github-subject-prefix` prints: the `sub_claim_prefix` GitHub reports for the repository
   (`gh api repos/<owner>/<repo>/actions/oidc/customization/sub`). Entra matches a federated
   credential's subject exactly, and a new repository issues immutable subjects,
   `repo:<owner>@<owner id>/<repo>@<repo id>`; with the `repo:<owner>/<repo>` configure-project writes
   left in place, every workflow's `azure/login` fails with `AADSTS700213`. It is the one identifier
   you edit by hand, because only GitHub knows it. A repository whose prefix changes needs operations
   applied again from a laptop before CI can sign in.

## 2. Quotas and registrations

Raise or check these before the first real deploy, not after it fails:

- **Resource providers.** A new subscription has most of them unregistered. Register
  `Microsoft.Storage`, `Microsoft.ManagedIdentity`, `Microsoft.App`, `Microsoft.ContainerRegistry`,
  `Microsoft.DocumentDB`, `Microsoft.ServiceBus`, `Microsoft.Cache`, `Microsoft.KeyVault`,
  `Microsoft.OperationalInsights`, `Microsoft.Cdn` and `Microsoft.Network` with
  `az provider register --namespace <name>` before section 1, step 3. Registration is asynchronous,
  and the state account and the first apply fail outright against an unregistered provider.
- **Container Apps cores** in the deployment region. The default is small enough that one feature
  environment plus production exhausts it.
- **Cosmos DB accounts per subscription**, which defaults to 50 but counts the serverless feature
  account as one of them.
- The `containerapp` extension for the CLI. Shell activation does not install it: the deploy scripts
  and the admin and MCP Terraform runs install it when it is missing, CI workflows install it
  explicitly, and `m doctor -- --stage cloud` reports whether it is there. Install it yourself with
  `az extension add --name containerapp` to run other `az containerapp` commands.

## 3. Domain

`operations/dns.tf` creates the DNS zone for `domain_name`. After the first `m terraform-operations`,
point the registrar's NS records at the zone's name servers (`terraform output dns_zone_name_servers`),
or add an NS record in the parent zone if you are delegating a subdomain. Do this **before** anything
asks for a certificate: both Container Apps managed certificates and Front Door custom domains validate
by DNS and will sit in `Pending` forever otherwise.

## 4. Local setup

```
m doctor -- --stage local
direnv allow
az login
az account set --subscription "$AZURE_SUBSCRIPTION_ID"
```

`infrastructure/cli/provider/envrc` sets the region, subscription and tenant, and points Terraform's
`ARM_*` variables at the same values. The `m` targets call `az` without `--subscription`, so they act
on the CLI's default subscription: `az account set` makes it the configured one, and doctor checks that
it is. To leave your default alone, point `AZURE_CONFIG_DIR` at a copy of `~/.azure` for this product.
`az` must be on `PATH` (`PROVIDER_REQUIRED_PACKAGES` warns if it
is not). You also need Docker with `buildx`, because images build locally and push straight to the
container registry.

## 5. Operations configuration

```
m terraform-plan-operations
m terraform-operations
```

This creates the production and feature resource groups, the container registry, the three key vaults,
the three storage accounts and the `static-assets` container, the two Service Bus namespaces, the two
Cosmos DB accounts, the two Log Analytics workspaces and Container App Environments, the two Front Door
profiles, the DNS zone, the engineers' role assignments, the job-operator roles, admin's two Entra ID
applications and their sign-in secrets, and the `Acme GitHub Actions CI` and `Acme Terraform` Entra ID
applications with their GitHub federated credentials and roles. Operations always applies in the
`default` workspace; the target does not take a feature environment.

The apply prints the resource group ids, both Container App Environment ids, the registry login server,
and the `github_actions_client_id` and `terraform_client_id` that CI needs (section 8). Nothing
downstream needs copying by hand — the other configurations read them through `terraform_remote_state`.
`infrastructure/terraform/configurations/operations/README.md` lists both identities' roles, and the
Microsoft Graph steps a tenant administrator takes by hand after this apply: consenting to the
`Acme Terraform` application's `Application.ReadWrite.OwnedBy` and making its service principal an owner
of the four applications operations creates.
List the feature environments whose admin staff sign in to in `admin_feature_environments` of the
operations `terraform.tfvars` (`demo` by default) before enabling admin there.

If a configuration was ever initialised with `-backend=false`, delete its `.terraform` directory before
the first real apply.

## 6. Essential services and secrets

Follow the Clerk JWT-template and organization recipe in `docs/getting-started.md`. Configure the public
feature keys and JWKS URL in project.json, then apply configuration. Create or select a Vercel team,
record its id in project.json, and obtain its Terraform token. Store secret values in the cloud console;
do not put them in project.json or the conversation.

Create `CLERK-SECRET-KEY` and `GEMINI-API-KEY` in the feature vault, and `VERCEL-TERRAFORM-API-KEY`
in the operations vault. Services create their own Redis secret and the confirmation token secret. Before production, create the production
Clerk instance's secret key and Gemini key in the production vault.

Only when enabled, create `LOGFIRE-WRITE-TOKEN` in each deployment vault and `SENTRY-DSN` in operations.
With Sentry enabled the web build also needs `SENTRY-AUTH-TOKEN` in the operations vault and the web
project's `sentry_dsn`, `sentry_org` and `sentry_project` in the web `terraform.tfvars`; the DSN is
public configuration, and the token reaches only the Vercel project, which uploads source maps with it.
Admin's Entra configuration and ingress allowlist are only needed when enabling admin. Preserve the ACR
login helper's all-zero token username; it is a protocol constant, not a subscription placeholder.

The sample has no Clerk webhook handler, so a webhook signing secret is not required. Add webhook
configuration alongside a feature that actually consumes it.

## 7. Demo

After operations exists, copy its returned identifiers into project.json and apply configuration again.
Delegate the DNS zone before requesting certificates. Diagnostic cloud checks may report missing outputs
until that provisioning step is complete; never invent provider-assigned project numbers or object ids.

```sh
m doctor -- --stage cloud
FEATURE_ENVIRONMENT=demo m terraform-plan-services
FEATURE_ENVIRONMENT=demo m create-feature-environment
m doctor -- --stage demo
```

Terraform validates the complete configuration and permissions; doctor checks prerequisites and read-only
access, not every cloud permission. Deploy only after requesting/reviewing the infrastructure changes.
The create command builds every image the registry lacks before Terraform creates the apps that name it,
deploys configured surfaces, stops on failed commands, and prints the API and web addresses. A first
create takes about an hour: Azure Cache for Redis takes about 35 minutes to create, and a new Front Door
endpoint about 20 minutes to serve its routes, so health polling waits up to thirty minutes
(`HEALTH_TIMEOUT_SECONDS`). Running it again after a failure is safe: a Container App whose first
revision failed is left in Azure outside Terraform's state, and the services apply deletes it in a
feature environment before its next attempt (never in production, where it stops and names the app).
Complete the signed-in note walkthrough and record actual results in `docs/setup-verification.md`.

A backend app a product adds under `apps/` goes in the `apps` map of the services `terraform.tfvars`,
beside `services`, before its first `m deploy-<app>`.

## 8. CI and production

CI signs in as three identities, none with a client secret:

- Set the repository variables `AZURE_CLIENT_ID` to `github_actions_client_id`, and `AZURE_TENANT_ID`
  and `AZURE_SUBSCRIPTION_ID`. Every job that deploys signs in as this `Acme GitHub Actions CI` identity, which
  holds roles in the production and feature resource groups and a few narrow ones beside them, and
  nothing on the subscription. Its one federated subject is this repository's `main` branch under
  `github_subject_prefix` (section 1, step 7), so it matches your exact repository and a workflow
  dispatched from another branch cannot sign in.
- Once demo exists (section 7), set `PULL_REQUEST_CLIENT_ID` to `pull_request_client_id`
  (`terraform -chdir=infrastructure/terraform/configurations/operations output -raw pull_request_client_id`).
  The checks of a pull request sign in as this `Acme Pull Request Checks` identity: it reads the feature
  resource group, its Cosmos DB data and, from demo's services apply on, the feature vault's
  `CLERK-SECRET-KEY`; it changes nothing in Azure and has no rights in production. Until the variable is set, or while
  demo does not exist, `validate-schemas` passes with a warning that it checked nothing, so a new
  product's pull requests are not red. Never give a pull request job `AZURE_CLIENT_ID`.
- Create a GitHub environment named `operations` with deployment branches limited to `main` and, where
  the plan allows it, required reviewers, and give it the variable `AZURE_OPERATIONS_CLIENT_ID` set to
  `terraform_client_id`. The `Acme Terraform` identity holds Owner on the subscription and federates
  only that environment; the Deployment workflow's `operations` job, run when a dispatch ticks
  `terraform_operations`, is the only job that uses it. GitHub offers required reviewers on a private
  repository only on GitHub Enterprise (on Free and Team plans it answers `422`), and on any public
  repository. Without them, the branch policy is the only guard: anyone who can merge to `main` or
  dispatch the Deployment workflow from it can run as subscription Owner. Then either keep
  `AZURE_OPERATIONS_CLIENT_ID` unset and apply operations from a laptop, or limit who can push to
  `main` with a branch ruleset.

`validate-schemas` runs `m validate-data` against demo on every pull request of this repository's own
branches, and fails when documents do not parse and when demo's data could not be read. Nothing in a
pull request reads production: before a production deploy that changes a stored document, validate
production yourself with its Clerk key: `eval "$(FEATURE_ENVIRONMENT=production m environment-settings)"`,
then `FEATURE_ENVIRONMENT=production m validate-data`. Backfills do not run as
the CI identity: see `backfill_operators` in `PROVIDER.md`.

Actions are pinned to a commit, with the version after it; raise both together.

The feature-environment workflows read Clerk's secret key from the feature vault's `CLERK-SECRET-KEY`
as the CI identity, so the repository holds no Clerk secret. The repository holds no Gemini key either:
deployables read `GEMINI-API-KEY` from their vault through Key Vault references, a laptop command
loads it with `load_secret` (`infrastructure/cli/provider/helpers/load-secret`), and the backend
tests set a placeholder key of their own. `EXPO_TOKEN` is only needed for enabled
mobile distribution. Keep all secret values out of the repository.

A push to main, which a PR merge is, deploys configured surfaces to demo; the push that creates `main` does not. They do **not** deploy production. Production uses
an explicit Deployment workflow dispatch: configure the production Clerk publishable key/JWKS URL, create
production secrets and DNS, and review the requested surfaces before dispatching. The demo environment
must exist before its first automated update. Operations changes are a separate explicit workflow input.

## 9. Running admin from a laptop

`m admin` starts admin's jobs with your own Azure sign-in and needs settings only Terraform knows: the
resource group and the Log Analytics workspace id. The backfill and seed jobs audit their own runs, so
neither needs a Clerk secret or a data role from you:

```sh
eval "$(FEATURE_ENVIRONMENT=demo m environment-settings)"
FEATURE_ENVIRONMENT=demo m admin -- backfill list
FEATURE_ENVIRONMENT=demo m admin -- backfill run <backfill-name>
```

Name the same environment on every command. The settings stay in that shell, which refuses an `m` command
that names another environment. After `demo`'s settings a command that names none runs on `demo`; after
`production`'s it never runs on production.

Without the settings `m admin` stops with `AZURE_LOG_ANALYTICS_WORKSPACE_ID is not set`. `PROVIDER.md`
lists the roles an operator holds.

## 10. Optional surfaces and cleanup

Enable admin, MCP, mobile, Sentry, or Logfire in project.json when needed, supply their credentials, then
run configure-project and deployment for the enabled surfaces. MCP also needs Clerk OAuth configuration;
mobile needs Expo/EAS and the appropriate store accounts. Keep monitoring disabled until its secrets exist.

Use `FEATURE_ENVIRONMENT=demo m destroy-feature-environment` only when ready to delete demo's data and
resources. If removing an optional surface, destroy it before disabling it in project.json so its state
remains selected for cleanup. Shared operations resources, DNS delegation, and manually created state
storage are not removed by feature cleanup.

To take the whole product down, after production's web, MCP, admin and services configurations and
every feature environment are destroyed:

1. Remove the NS records that delegate `domain` to the operations DNS zone (section 3), at the
   registrar or in the parent zone.
2. `m terraform-plan-destroy-operations` shows the destroy plan. Review it. It lists the `Acme Terraform`
   application, its service principal, federated credential and role assignments, which the next step
   keeps.
3. `CONFIRM_DESTROY_OPERATIONS=<subscription_id> m destroy-operations` takes the Terraform
   identity out of Terraform's state (it stays in Entra ID with Owner on the subscription), then
   destroys everything else operations created. Because that identity and its state role survive, the
   run can always write its state back, whether it runs as that identity or as you; if it stops part
   way, run it again and it resumes. Run as yourself, it needs Owner and the state role of section 1,
   step 4, not the engineers' role on the operations group it deletes. A plain
   `run-terraform -f operations -o destroy` is refused.
4. What Azure keeps after the destroy: the operations and production vaults have purge protection, so
   they stay soft-deleted for 90 days and their names cannot be used again until then
   (`az keyvault list-deleted`); the feature vault is purged on destroy. Deleted Entra applications wait
   30 days in the directory's deleted items (`az ad app list-deleted`), where
   `az rest --method DELETE --url https://graph.microsoft.com/v1.0/directory/deletedItems/<id>` removes
   one for good. Log Analytics workspaces stay recoverable for 14 days.
5. By hand, last: list and delete the Terraform identity's role assignments
   (`az role assignment list --assignee <terraform_client_id> --all`, then `az role assignment delete
   --ids ...`), then the application (`az ad app delete --id <terraform_client_id>`, which deletes its
   service principal and Graph permission with it); the two Key Vault roles you gave yourself on the
   subscription in section 1, step 5; and finally the operations resource group `operations-0000`
   (`az group delete`), which deletes the state storage account `operations0000tf` with every state
   version and the container role you hold on it. Delete the repository's `AZURE_*` variables and the
   `operations` environment in GitHub.

Fresh-account deployment and cleanup on this cloud are unverified until a dated walkthrough is recorded.
