# Bootstrap on GCP

Start with `docs/getting-started.md`. Generate a product repository and configure its identity before
following this guide. The selected cloud is already on your product's main branch. Keep project.json
as the nonsecret setup input and use configure-project after each group of new identifiers.

The foundation steps below are manual account setup. They are not performed by new-project or doctor.
A first deployment is demo with web and notes; optional integrations are disabled. New accounts have
provider quotas and resource charges: inspect plans and review them before applying infrastructure.

## 1. Google Cloud, by hand

Run `m inspect-cloud-account` to list the configured account, accessible organizations, and open
billing accounts before choosing the product's foundation. This command is read-only and prints no tokens.

Set the foundation inputs in project.json's `cloud_values` first: `engineer_email`,
`organization_id`, `billing_account_id`, `region`, and `operations_project_id`. The operations project
does not exist yet, so choose its id: a new, globally unique Google Cloud project id of 6 to 30
lowercase letters, digits and hyphens, such as `<slug>-operations-<four hex digits>`. Then
`m bootstrap-cloud-foundation` previews the target; it names any input still missing and makes no
cloud call until all are set. After explicitly approving cloud creation and the IAM grants below, run
`m bootstrap-cloud-foundation -- --apply`. It records assigned folder and operations-project numbers
and resumes existing resources in the selected folder, finding them by name rather than by listing,
which lags for minutes after a creation. It retries each IAM grant for up to three minutes while a new
service account propagates, and waits up to five minutes for impersonation to work. It enables bucket versioning without installing
a deletion lifecycle policy; review a seven-version cleanup policy separately before enabling it.

Terraform cannot create the project that holds its own state, so these steps are manual. They
mirror `infrastructure/terraform/configurations/operations/README.md`.

1. Create a folder under the organization for this product.
2. Create the operations project inside it. Record its id and number as
   `cloud_values.operations_project_id` and `operations_project_number` in `project.json`;
   `m configure-project -- --apply` writes them into `targets.mk` and every `terraform.tfvars`.
3. Create a Cloud Storage bucket named `<operations-project-id>--terraform-state` with object
   versioning set to keep 7 versions.
4. Create a service account named `terraform` in the operations project and grant it:
   - Folder level: Folder Admin, Project Creator, Project Deleter, Project IAM Admin,
     Compute Shared VPC Admin.
   - Operations project level: Owner.
   - Billing account: Billing Account Administrator.
   - On itself: Service Account Token Creator.
5. Grant yourself Service Account Token Creator on that service account and keep it for as long
   as you create feature environments or apply Terraform locally: `m create-feature-environment`
   and `m terraform-*` impersonate it. Production ships through GitHub Actions with workload
   identity and does not need it. The grant can take several minutes to propagate; `gcloud auth
   print-access-token --impersonate-service-account=<email>` tells you when it has.
6. Enable these APIs on the operations project: artifactregistry, cloudbilling, cloudbuild,
   cloudresourcemanager, compute, domains, dns, iam, iamcredentials, identitytoolkit,
   pubsub, secretmanager, servicenetworking, storage (all `.googleapis.com`).
7. Record the organization id, folder id and billing account id in `project.json`'s
   `cloud_values` (`bootstrap-cloud-foundation -- --apply` records the folder and operations project
   numbers itself), then run `m configure-project -- --apply`. It writes them into
   `operations/terraform.tfvars`; do not edit the files it writes by hand: it stops on a file it would
   rewrite that was changed by hand.
8. Set `cloud_values.engineer_email` to a real engineer account and apply `m configure-project` again;
   it fills `infrastructure/terraform/modules/permissions/main.tf`. IAM rejects members that do not
   exist, which fails the first apply half way through.

## 2. Domain

`operations/dns.tf` creates a managed zone for `domain_name`. After the first
`m terraform-operations`, point the domain's NS records at the zone's name servers (at the
registrar, or as an NS record in the parent zone if you delegate a subdomain).
Use `m inspect-cloud-dns` to read the zone's assigned name servers.

## 3. Local setup

```
m doctor -- --stage local
direnv allow
gcloud auth login
gcloud auth application-default login
```

## 4. Operations project

```
m terraform-plan-operations
m terraform-operations
```

This creates the production and feature projects, networking, the artifact registry, the
`REDIS_PASSWORD` secret (with a generated value), the feature Firestore database, workload identity
pools for GitHub Actions, the DNS zone, and an empty Secret Manager secret for every value a
provider issues (`configurations/operations/secrets.tf`, see section 6). The workload identity pools bind to `github_repo` in the tfvars, which
`m configure-project` fills from `github_repository` in `project.json`; set that first. If a configuration was ever initialised with `-backend=false`
(the validation gate does that), delete its `.terraform` directory before the first real apply.

The apply prints the new project ids and numbers. Enter them in `project.json`, then run `m configure-project -- --apply`.
`m operations-outputs` reads these nonsecret outputs again after the apply; `m inspect-cloud-projects`
checks the projects currently present in the configured folder.

## 5. Images the cache VM pulls

Cache image versions, Linux architecture, and pinned digests live in
`infrastructure/terraform/modules/compute-engine-redis/cache-images.json`. Terraform defaults and
the publication command both read this manifest. Update it and verify the source digest together.

The Redis VM pulls `redis-stack-server` and `redis_exporter` from the operations project's
`public-images` registry rather than Docker Hub. After `m terraform-operations` created that
registry, inspect both images and confirm Docker is running:

```sh
m inspect-cache-image-sources
m inspect-container-engine
```

After the user requests image publication, run `m publish-cache-images`. It publishes the verified
Linux amd64 digests for `redis-stack-server:7.4.0-v3` and `redis_exporter:v1.67.0` to the configured
operations registry. It uses a separate temporary Docker configuration with the GCP credential helper;
no secret values are written into the repository. Reverify and update the pinned digests if changing
the image manifest.

Publish the images before creating the cache VM so its startup script can pull them successfully.

## 6. Essential services and secrets

Follow the Clerk JWT-template and organization recipe in `docs/getting-started.md`. Configure the public
feature keys and JWKS URL in project.json, then apply configuration. Create or select a Vercel team,
record its id in project.json, and obtain its Terraform token. Store secret values in the cloud console;
do not put them in project.json or the conversation.

After storing the feature `CLERK_SECRET_KEY`, run `m inspect-clerk`. This read-only check uses the
secret in memory to verify the instance and JWT template, and checks public organization and sign-in
settings. It prints no secret values. The signed-in walkthrough is still required after deployment.

Terraform never holds these values. `m terraform-operations` declares each secret once, empty, and
a person adds its value as a version, in the console or with
`gcloud secrets versions add <NAME> --project=<project> --data-file=-`. Cloud Run reads every secret
as a reference to its latest version, so a secret a deployable references must have a version
before the configuration that references it is applied.

| Secret | Project | Value | Needed by |
| --- | --- | --- | --- |
| `CLERK_SECRET_KEY` | feature, production | that environment's Clerk secret key | services, admin, MCP |
| `GEMINI_API_KEY` | feature, production | a Gemini API key | services, admin |
| `LOGFIRE_WRITE_TOKEN` | feature, production | a Logfire write token | services and admin, when Logfire is enabled |
| `ADMIN_IAP_OAUTH_CLIENT_ID`, `ADMIN_IAP_OAUTH_CLIENT_SECRET` | feature, production | the admin IAP OAuth client | admin |
| `SENTRY_DSN` | operations | the backend Sentry project's DSN | services and admin, when Sentry is enabled |
| `SENTRY_AUTH_TOKEN` | operations | a Sentry token that can upload source maps | the web build, when Sentry is enabled |
| `VERCEL_TERRAFORM_API_KEY` | operations | the Vercel team's Terraform token | the web configuration |

Two secrets are generated, never typed: `REDIS_PASSWORD` by operations, and
`<environment>CONFIRMATION_TOKEN_SECRET` by `m terraform-services`, one per environment (empty
prefix in production), referenced by every service and backend app. For production, add the
production Clerk instance's secret key and its Gemini key in the production project.

After storing the Vercel token, run `m inspect-vercel`. This read-only check uses the secret in memory
to verify access to the configured team. It prints no secret values and creates no Vercel resources.

When Sentry is enabled, the web build also reads `sentry_dsn`, `sentry_org` and `sentry_project` from
`infrastructure/terraform/configurations/web/terraform.tfvars`; the DSN is public configuration and is
not a secret. Admin needs its IAP OAuth client only when that surface is enabled. Neither Sentry
nor admin is required for the initial web deployment.

The sample has no Clerk webhook handler, so a webhook signing secret is not required. Add webhook
configuration alongside a feature that actually consumes it.

## 7. Demo

After operations exists, copy its returned identifiers into project.json and apply configuration again.
Delegate the DNS zone before requesting certificates. Diagnostic cloud checks may report missing outputs
until that provisioning step is complete; never invent provider-assigned project numbers or object ids.

Use `m inspect-demo-prerequisites` to read public DNS delegation and list the operations registry's
cached images without publishing images or changing DNS.

After deployment, `m verify-demo-endpoints` checks API health, published notes routes, unauthenticated
request rejection, and web reachability. Use `m inspect-demo-build` for the latest feature build status
and `m inspect-demo-serving` (the first declared service, or `SERVICE=<name>`) for Cloud Run readiness and public TLS/DNS diagnostics. These read-only
checks do not replace the signed-in note and summary walkthrough.

```sh
m doctor -- --stage cloud
FEATURE_ENVIRONMENT=demo m terraform-plan-services
FEATURE_ENVIRONMENT=demo m create-feature-environment
m doctor -- --stage demo
```

Terraform validates the complete configuration and permissions; doctor checks prerequisites and read-only
access, not every cloud permission. Deploy only after requesting/reviewing the infrastructure changes.
The create command deploys configured surfaces, stops on failed commands, limits health polling to ten
minutes, and ends by printing the web app's URL (`https://demoapp.<domain>` for demo). Complete the signed-in note walkthrough and record actual results in `docs/setup-verification.md`.

## 8. CI and production

Set repository variables `TERRAFORM_SERVICE_ACCOUNT` and `TERRAFORM_WORKLOAD_IDENTITY_PROVIDER` to the
`terraform_service_account` and `terraform_workload_identity_provider` values `m operations-outputs`
prints after the operations apply (for example `gh variable set TERRAFORM_SERVICE_ACCOUNT --body
<value>`). The provider value is the full resource name,
`projects/<operations project number>/locations/global/workloadIdentityPools/terraform/providers/terraform`.
The federation trusts your exact repository, and only runs from `main`: a workflow dispatched from another
branch cannot sign in. No cloud service-account key belongs in GitHub secrets.

Then, once demo exists (section 7), set `PULL_REQUEST_WORKLOAD_IDENTITY_PROVIDER` and, last,
`PULL_REQUEST_SERVICE_ACCOUNT`, to the `pull_request_workload_identity_provider` and
`pull_request_service_account` values the same command prints. The checks of a pull request use this
account: it reads the stored data and the `CLERK_SECRET_KEY` of the feature project, changes nothing, and has
no rights in production. Until `PULL_REQUEST_SERVICE_ACCOUNT` is set, `validate-schemas` passes with a warning
that it checked nothing, so a new product's pull requests are not red. Never give a pull request job the
Terraform account.

`GEMINI_API_KEY` is not a repository secret: deployables read it from Secret Manager, and the tests use a
placeholder. `EXPO_TOKEN` is only needed for enabled mobile distribution. Keep all secret values out of the repository.

A PR merged into main deploys to demo: it applies services Terraform (and MCP and admin Terraform
for enabled surfaces), runs `m deploy-changes`, which deploys only the services and backend apps
changed since the last complete demo deploy (tag `demo-deployed`, or the previous commit when there
is none) and every one when `library/` or `control-plane/` changed, and web and MCP when they are
enabled and their files changed; admin deploys whenever it is enabled. It does **not** deploy
production. Production uses
an explicit Deployment workflow dispatch: configure the production Clerk publishable key/JWKS URL, create
production secrets and DNS, and review the requested surfaces before dispatching. The demo environment
must exist before its first automated update. Operations changes are a separate explicit workflow input.
`m terraform-services`, which the workflow runs, tries the apply up to three times, as
`m create-feature-environment` does: in a new project, Google's service agents (Eventarc's among them)
can still be propagating when the first apply needs them.

Pull Request Cloud Checks' `validate-schemas` job runs `m validate-data` against demo on every pull request.
It fails when documents do not parse and when demo's data could not be read; an empty demo passes. It runs the
pull request's own code, so anyone who can push a branch here, and any package that code installs, can read
what its account can read: the stored data of demo and every feature environment, and the feature Clerk
key, which can also change the development Clerk instance. Keep real customers out of both. A pull request from a fork skips
the job. The report and the comment carry counts and document ids, never stored values. The backend tests
have no cloud access. Nothing in a pull request reads production: before a production deploy that changes a
stored document, run `FEATURE_ENVIRONMENT=production m validate-data` yourself with production's Clerk key.

Actions are pinned to a commit, with the version after it; raise both together.

To bring a deployed product to this setup: merge the change, run `m terraform-operations` from `main`, then set
the two `PULL_REQUEST_` variables. From the apply on, a pull request whose branch still has the old workflow
fails to sign in until it takes `main`.

## 9. Optional surfaces and cleanup

Enable admin, MCP, mobile, Sentry, or Logfire in project.json when needed, supply their credentials, then
run configure-project and deployment for the enabled surfaces. MCP also needs Clerk OAuth configuration;
mobile needs Expo/EAS and the appropriate store accounts. Keep monitoring disabled until its secrets exist.

Use `FEATURE_ENVIRONMENT=demo m destroy-feature-environment` only when ready to delete demo's data and
resources. Its `CONFIRMATION_TOKEN_SECRET` goes with it. It clears the environment's Clerk metadata
first with the feature `CLERK_SECRET_KEY`, which it reads from Secret Manager the same way locally and
in the Destroy Feature Environment workflow (a value already in the environment, such as one in `.env`,
is used instead); no repository secret holds it. If removing an optional surface, destroy it before disabling it in project.json so its state
remains selected for cleanup. Shared operations resources, DNS delegation, and manually created state
storage are not removed by feature cleanup.

To take the whole product down, after its feature environments are destroyed:

1. Remove the NS records that delegate `domain` to the operations zone (section 2), at the registrar or
   in the parent zone.
2. In this checkout, set `prevent_destroy = false` on the provider-issued secrets in
   `infrastructure/terraform/configurations/operations/secrets.tf`; it stops an ordinary apply from
   deleting typed secret values. Do not commit the change.
3. `m terraform-plan-destroy-operations` shows the destroy plan. Review it.
4. `CONFIRM_DESTROY_OPERATIONS=<operations project id> m destroy-operations` first lets Terraform delete
   the production and feature projects (they are created with deletion prevented), then destroys
   everything operations created, production's data included. If it stops because
   `cloud-run-subnet` is still in use, Cloud Run's Direct VPC egress addresses from destroyed services
   are not released yet; Google Cloud releases them within a few hours. Rerun the command then; it
   resumes.
5. Delete the operations project in the console or with `gcloud projects delete`; the Terraform state
   bucket and service account go with it. Delete the product folder once Google Cloud has purged the
   deleted projects.

Fresh-account deployment and cleanup on this cloud are unverified until a dated walkthrough is recorded.

## Summary diagnostics and recovery

`m inspect-project-routing` compares configured project identifiers with generated runtime constants.
Cloud and demo doctor additionally compare project numbers with Google Cloud. Fix a mismatch with
assigned outputs and `m configure-project -- --apply`, then refresh local dependencies.

`m inspect-demo-summary-errors` (the first declared service, or `SERVICE=<name>`) reports pool request timestamps, service names, severity, and HTTP status;
it omits payloads and note content. `m inspect-demo-summary-queue` reports delivery metadata.
`m demo-note -- --organization-id <id> --note-id <id>` reports stored status, summary presence,
and command processing metadata. It defaults to demo; `--environment <feature>` selects another
feature environment and rejects production. After fixing the cause and obtaining a request for
recovery, add `--retry` to redispatch exactly one eligible command through its existing trigger.
The operation rechecks state transactionally and never writes a summary directly.

## Deployment controls and verification

Automatic demo deployment on merge defaults to enabled. Set `deployment.auto_demo` to false to
pause it before cloud authentication. An explicitly requested manual Deployment workflow run with
`environment=demo` remains available; omitted environment inputs retain production behavior.
Partial demo runs do not advance the complete demo deployment baseline.

Update the compact setup checkpoint after the real sign-in, organization, note, summary, and reload
walkthrough. For enabled Sentry and Logfire, verify an actual event and trace in their consoles;
doctor's secret checks do not establish delivery. Do not copy logs, tokens, note text, or a setup diary
into the checkpoint.

## Updating an environment deployed before secrets became references

An environment applied before `operations/secrets.tf` existed has hand-made secrets and secret values
in Terraform state. Bring it over in this order. Done this way, no stateful resource is destroyed or
replaced: secrets are imported, Cloud Run services, jobs and the cache VM change in place, secret
access moves from project-wide to per-secret IAM grants, and the Firestore TTL policies move to their
new addresses. Only stateless worker instance groups are
destroyed (below).

1. List the secrets that already exist: `gcloud secrets list --project=<operations, feature and
   production project ids>`. Put each one `secrets.tf` declares into
   `existing_provider_issued_secrets` in `operations/terraform.tfvars` as `<scope>/<NAME>`, for
   example `"operations/VERCEL_TERRAFORM_API_KEY"`, `"feature/CLERK_SECRET_KEY"`,
   `"feature/GEMINI_API_KEY"`. Without this the apply fails creating a secret that exists.
2. `m terraform-plan-operations` must show those secrets as imports and the rest as creates, then
   `m terraform-operations`. Empty the list again afterwards.
3. Add a value to every secret the enabled surfaces reference that has none (the table in section 6).
4. The TTL policies on each service's `events`, `commands` and `audit` collection groups were
   `google_firestore_field.event-ttl`, `command-ttl` and `audit-ttl`, keyed by service; they are now
   `google_firestore_field.ttl["<service>_<collection>"]`. `services/moved.tf` moves them for
   `notes`. Add the same three `moved` blocks for every other service in `services` before the
   apply. A service left out has its old policy destroyed and a new one created on the same field
   in no fixed order, which can leave the field with no TTL; the plan must show those fields as
   moved, never as destroyed. The `idempotency_keys` policies are new and are created.
5. `FEATURE_ENVIRONMENT=<env> m terraform-services` (then `terraform-admin` and `terraform-mcp` for
   enabled surfaces). It creates the environment's `CONFIRMATION_TOKEN_SECRET` and the `apps`
   artifact registry, and updates each Cloud Run service and job in place to read secrets by
   reference; the old values leave Terraform state. The cache VM's startup script changes in place
   to read `REDIS_PASSWORD` from Secret Manager at boot. The VM is not restarted and the password
   is the same, so Redis keeps running. Secret access narrows, IAM only: every service, app, admin
   and MCP service account loses `roles/secretmanager.secretAccessor` on the host and operations
   projects and gains it on each secret its configuration references, before its Cloud Run
   services and jobs update.
6. `m deploy-web` drops `CLERK_SECRET_KEY` from the Vercel project, which the web app never read.

Compute Engine workers are gone. A product whose `services` entries in `services/terraform.tfvars`
declared `workers` must first move each worker's loop into a pool, a job, or a backend app and
deploy that, then delete the `workers` key. Terraform now ignores the key, and the first services
apply after this update destroys every worker's instance group, template and autoscaler.
