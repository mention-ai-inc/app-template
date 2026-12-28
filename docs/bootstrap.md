# Bootstrap on AWS

Start with `docs/getting-started.md`. Generate a product repository and configure its identity before
following this guide. The selected cloud is already on your product's main branch. Keep project.json
as the nonsecret setup input and use configure-project after each group of new identifiers.

The foundation steps below are manual account setup. They are not performed by new-project or doctor.
A first deployment is demo with web and every service; optional integrations are disabled. New accounts have
provider quotas and resource charges: inspect plans and review them before applying infrastructure.

## 1. AWS, by hand

Terraform cannot create the account it runs in, the bucket it keeps its state in, or the role it
assumes to do either. Those come first, manually, exactly once. This section is the one list of them;
`infrastructure/terraform/configurations/operations/README.md` points here.

1. Create the AWS account, or pick the existing one. Record its id as `account_id` in project.json;
   configure-project writes it into the Terraform and `infrastructure/cli/provider/targets.mk`.
2. Choose a globally unique `bucket_prefix`, record it in project.json, and create an S3 bucket named
   `acme-operations-0000--terraform-state` (the prefix plus `--terraform-state`) in `us-east-1`, with
   versioning on and public access blocked. State locking uses the bucket's own lock files
   (`use_lockfile`), so there is no DynamoDB lock table to create. Every configuration's `base.tf`
   names this bucket.
3. Create an IAM role named `terraform` with `AdministratorAccess`, trusted by the account root so an
   engineer can assume it. The first `m terraform-operations` adopts it (an `import` block in
   `operations/iam.tf`) and from then on manages its trust policy, including the GitHub trust that
   lets CI assume it. Nothing else bootstrap makes by hand is managed by Terraform: the state bucket
   and the secrets in section 6 stay yours.
4. `engineer_email` in project.json is the engineer admin lets in (its staff allowlist) and the
   address production's alarms are sent to. It is not an IAM identity, so it needs no AWS account.
5. Fill `infrastructure/terraform/configurations/operations/terraform.tfvars` with the account id,
   the bucket name prefix, the GitHub repository, the region, and the domain. Set
   `github_subject_prefix` to what `m github-subject-prefix` prints: the `sub_claim_prefix` GitHub
   reports for the repository (`gh api repos/<owner>/<repo>/actions/oidc/customization/sub`). A new
   repository issues immutable subjects, `repo:<owner>@<owner id>/<repo>@<repo id>`, and CI's roles
   trust only this prefix; with the default `repo:<owner>/<repo>` left in place, every workflow fails
   with `Not authorized to perform sts:AssumeRoleWithWebIdentity`.

## 2. Service quotas

Raise these before the first real deploy, not after it fails:

- **Fargate On-Demand vCPU** in the deployment region. The default is small enough that one feature
  environment plus production exhausts it.
- **Rules per Application Load Balancer listener**, if you expect more than a handful of services:
  the API load balancer routes one rule per service.
- **VPCs per region**, if the account already holds others.

## 3. Domain

`operations/dns.tf` creates the hosted zone for `domain_name`. After the first `m terraform-operations`,
point the registrar's NS records at the zone's name servers (or add an NS record in the parent zone if
you are delegating a subdomain). Do this **before** anything asks for a certificate: ACM validates by
DNS and `aws_acm_certificate_validation` will wait forever otherwise.

## 4. Local setup

```
m doctor -- --stage local
direnv allow
aws configure sso --profile acme
aws sso login --profile acme
```

`infrastructure/cli/provider/envrc` sets `AWS_REGION`, and sets `AWS_PROFILE` to `acme`, the product's
slug, unless `AWS_PROFILE`, `AWS_ACCESS_KEY_ID` or `AWS_ROLE_ARN` is already set. Name the SSO profile
`acme` as above, or export `AWS_PROFILE` with the name of yours. `m` does not read the envrc: without
direnv, export `AWS_PROFILE` (and `AWS_REGION`) in your shell, or every `aws` call uses the default
profile. A blocked doctor check prints the `aws` CLI's own error after its remedy, such as
`The config profile (acme) could not be found`. `aws` must be on `PATH` (`PROVIDER_REQUIRED_PACKAGES`
warns if it is not). You also need Docker with `buildx`, because images build locally and push
straight to ECR.

## 5. Operations configuration

```
m terraform-plan-operations
m terraform-operations
```

This creates the VPC and its subnets, the ECS cluster, the hosted zone, the shared `docker-cache` and
`public-images` ECR repositories, the static-asset and load-balancer-log buckets, the `REDIS_PASSWORD`
secret, the GitHub OIDC provider, and the `github-actions` and `terraform` roles. Operations always
applies in the `default` workspace; the target does not take a feature environment.

The apply prints the account id, the VPC id, the subnet ids, and both role ARNs; `m operations-outputs`
prints the ones you need later (the `terraform` role ARN for CI, the hosted zone's name servers for
section 3). Nothing goes back into project.json: the other configurations read the outputs through
`terraform_remote_state`.

If a configuration was ever initialised with `-backend=false`, delete its `.terraform` directory before
the first real apply.

## 6. Essential services and secrets

Follow the Clerk JWT-template and organization recipe in `docs/getting-started.md`. Configure the public
feature keys and JWKS URL in project.json, then apply configuration. Create or select a Vercel team,
record its id in project.json, and obtain its Terraform token. Store secret values in the cloud console;
do not put them in project.json or the conversation.

Create `feature/CLERK_SECRET_KEY`, `GEMINI_API_KEY`, and `VERCEL_TERRAFORM_API_KEY` in Secrets Manager.
`REDIS_PASSWORD` is created by operations. `<env>CONFIRMATION_TOKEN_SECRET` is generated by the
services configuration for each environment, so there is nothing to create; a local run reads it from
`.env`, where any random string will do. The services configuration needs Terraform 1.11 or later. Before production, create `production/CLERK_SECRET_KEY` from
the production Clerk instance. The two Clerk secret names are distinct even though the account is shared.

Only when enabled, create `LOGFIRE_WRITE_TOKEN` for Logfire and `SENTRY_DSN` for Sentry. Sentry for
the web app also needs `SENTRY_AUTH_TOKEN`, which only the web build reads to upload source maps, and
`sentry_dsn`, `sentry_org` and `sentry_project` in the web configuration's `terraform.tfvars`. Admin additionally
requires `ADMIN_OIDC_CLIENT_ID` and `ADMIN_OIDC_CLIENT_SECRET`, with its configured identity-provider
endpoints and `https://admin.<domain>/oauth2/idpresponse` callback. Admin is not part of first deployment.

The sample has no Clerk webhook handler, so a webhook signing secret is not required. Add webhook
configuration alongside a feature that actually consumes it.

## 7. Demo

After operations exists, delegate the DNS zone (section 3) before anything requests a certificate.

```sh
m doctor -- --stage cloud
FEATURE_ENVIRONMENT=demo m terraform-plan-services
FEATURE_ENVIRONMENT=demo m create-feature-environment
m doctor -- --stage demo
```

Terraform validates the complete configuration and permissions; doctor checks prerequisites and read-only
access, not every cloud permission. Deploy only after requesting/reviewing the infrastructure changes.
The create command deploys configured surfaces, stops on failed commands, limits health polling to ten
minutes, and prints the web app's URL. Run the demo doctor after it, not before: a lookup of the API's
name before its record exists can stay in your resolver's negative cache for up to the zone's 15
minutes, and the health poll waits that out. Complete the signed-in note walkthrough and record actual
results in `docs/setup-verification.md`.

## 8. CI and production

Set repository variables `TERRAFORM_ROLE_ARN` to the `terraform_role_arn` that `m operations-outputs`
prints after the operations apply, and `AWS_REGION` to the deployment region (for example
`gh variable set TERRAFORM_ROLE_ARN --body <value>`). The role trusts the `github_subject_prefix` set
in section 1, step 5. No AWS access keys are required, and no Clerk secret belongs in GitHub: the
workflows read `feature/CLERK_SECRET_KEY` from Secrets Manager with their role, as a laptop does. GitHub can
assume the Terraform role only in a run for `main`: a workflow dispatched from another branch cannot sign in.

Then, once demo exists (section 7), set `PULL_REQUEST_ROLE_ARN` to the `pull_request_role_arn` the same command
prints. The checks of a pull request use this role: it reads demo's table and `feature/CLERK_SECRET_KEY`,
changes nothing in AWS, and has no rights in production. Until the variable is set, or while demo does not exist,
`validate-schemas` passes with a warning that it checked nothing, so a new product's pull requests are not
red. Never give a pull request job the Terraform role.

`validate-schemas` runs `m validate-data` against demo on every pull request, and fails when documents do not
parse and when demo's data could not be read. Nothing in a pull request reads production: before a production
deploy that changes a stored document, validate production yourself with its Clerk key:
`eval "$(FEATURE_ENVIRONMENT=production m environment-settings)"`, then
`FEATURE_ENVIRONMENT=production m validate-data`.

Actions are pinned to a commit, with the version after it; raise both together.

To bring a deployed product to this setup: merge the change, run `m terraform-operations` from `main`, then set
`PULL_REQUEST_ROLE_ARN`. From the apply on, a pull request whose branch still has the old workflow fails to
sign in until it takes `main`.

Production's first services apply subscribes `engineer_email` to its `engineering-alarms` topic, and
AWS emails that address a link to confirm the subscription. Feature environments raise the same alarms
on their own topics and email no one.

`GEMINI_API_KEY` is not a repository secret: deployables read it from Secrets Manager, and the tests use a
placeholder. `EXPO_TOKEN` is only needed for enabled mobile distribution. Keep all secret values out of the repository.

PR merges into main deploy configured surfaces to demo. They do **not** deploy production. Production uses
an explicit Deployment workflow dispatch: configure the production Clerk publishable key/JWKS URL, create
production secrets and DNS, and review the requested surfaces before dispatching. The demo environment
must exist before its first automated update. Operations changes are a separate explicit workflow input.

## 9. Backend apps

A backend app at `apps/<name>` (one with a `pyproject.toml`) deploys like a service. Add it to the
`apps` map in `infrastructure/terraform/configurations/services/terraform.tfvars` with the same keys a
service takes, less `triggers`:

```hcl
apps = {
  push_deliverer = {
    executor_pools = { standard = { timeout_seconds = 600 } },
    executors      = { deliver_push = { pool = "standard", max_task_attempts = 30 } },
  }
}
```

Then `m terraform-services` and `m deploy-<name>`.

## 10. Running admin from a laptop

`m admin` launches admin's jobs with your own credentials, and needs the environment's cluster,
subnets, security group, table and topics, which only Terraform knows. A backfill job audits its own
run, so `backfill run` needs no Clerk secret and no data access from you:

```sh
eval "$(FEATURE_ENVIRONMENT=demo m environment-settings)"
FEATURE_ENVIRONMENT=demo m admin -- backfill list
```

Name the same environment on every command. The settings stay in that shell, which refuses an `m` command
that names another environment. After `demo`'s settings a command that names none runs on `demo`; after
`production`'s it never runs on production.

## 11. Optional surfaces and cleanup

Enable admin, MCP, mobile, Sentry, or Logfire in project.json when needed, supply their credentials, then
run configure-project and deployment for the enabled surfaces. MCP also needs Clerk OAuth configuration;
mobile needs Expo/EAS and the appropriate store accounts. Keep monitoring disabled until its secrets exist.

Use `FEATURE_ENVIRONMENT=demo m destroy-feature-environment` only when ready to delete demo's data and
resources. It clears the environment's Clerk metadata first with the feature `CLERK_SECRET_KEY`, which
it reads from `feature/CLERK_SECRET_KEY` in Secrets Manager the same way locally and in the Destroy
Feature Environment workflow (a value already in the environment, such as one in `.env`, is used
instead). Clerk keeps each environment's metadata under the environment's own key, and clearing
removes only that key from every organization and membership; the organizations and test users
themselves are shared by every feature environment in the development instance, so they stay. If
removing an optional surface, destroy it before disabling it in project.json so its state
remains selected for cleanup. Shared operations resources, DNS delegation, and manually created state
storage are not removed by feature cleanup.

To take the whole product down, after production and every feature environment are destroyed:

1. Remove the NS records that delegate `domain` to the operations hosted zone (section 3), at the
   registrar or in the parent zone.
2. `m terraform-plan-destroy-operations` shows the destroy plan. Review it. It lists the `terraform`
   role and its policy attachment, which the next step keeps.
3. `CONFIRM_DESTROY_OPERATIONS=<account id> m destroy-operations` lets Terraform delete the
   static-assets and load-balancer-logs buckets with their objects, takes the `terraform` role it runs
   as out of Terraform's state (the role stays in the account, with `AdministratorAccess`), then
   destroys everything else operations created. Because the role survives, the run can always write
   its state back; if it stops part way, run it again and it resumes. `m terraform-operations` would
   adopt the role again through the import block in `operations/iam.tf`. A plain
   `run-terraform -f operations -o destroy` is refused: it would delete the role mid-run and strand
   the state.
4. By hand, last: delete the secrets you created in section 6 (`aws secretsmanager delete-secret
   --force-delete-without-recovery`); the ECS Container Insights log group
   `/aws/ecs/containerinsights/acme/performance`, which AWS creates and Terraform never manages;
   the `terraform` role (detach `AdministratorAccess`, then delete it); and finally the state bucket
   `acme-operations-0000--terraform-state`, after deleting every object version in it. KMS signing
   keys from destroyed environments wait out their deletion window on their own.

Fresh-account deployment and cleanup on this cloud are unverified until a dated walkthrough is recorded.
