# admin

Operational tooling for the two recurring administrative concerns, served as an HTTP control-plane
API at `https://{env}admin.acme.example.com` and driven by a thin CLI:

- **`backfill`** — launch the schema-change backfills that live in the language slot's `backfills`
  image (`list`, `run <name>`). Legitimately targets production.
- **`seed`** — seed a feature environment with an organization, an admin user, and a few notes
  written through the notes REST API (`run`). Feature environments only.

`common/` holds the shared layer: feature-environment resolution and the production guard
(`environment.py`), the `--apply` option and async adapter (`options.py`), and the extended Clerk
client (`clerk.py`). `server/` is the FastAPI control plane, including the backfill catalogue it
reads from the job (`catalogue.py`); `client/` launches jobs for the CLI commands and teaches the
local provider how to run them.

## Architecture

Admin names no cloud. It reaches its control plane through three ports —
`IJobRunner`, `ILogReader` and `IOperatorAuth` in `control-plane/control_plane/application/ports/` — and the
installed provider decides what they mean. Each cloud branch's `PROVIDER.md` says which services
back them there.

The API runs as the `{env}admin-s-rest` component at `{env}admin.acme.example.com`, behind whatever
gate that cloud terminates logins with. The gate hands the application a header naming the caller;
`IOperatorAuth` turns it into an `Operator`, and admin then checks that email against the
`STAFF_ALLOWLIST` environment variable. Admin verifies the header itself rather than trusting the
gate's presence, so a detached gate fails closed rather than open.

Slow operations launch one of two jobs and return an execution id the caller polls via
`GET /runs/{execution_id}`:

| Job | Image | Command | Environments |
| --- | --- | --- | --- |
| `{env}admin-j-backfill` | `backfills` | `backfill` | feature + production |
| `{env}admin-j-seed` | `admin` | `admin seed` | feature only |

Admin does not contain the backfills and does not know their names. `GET /backfills` and
`m admin -- backfill list` launch the job with `list --json`, read the one catalogue line it logs,
and cache the answer for five minutes; `POST /backfills/{name}/runs` validates the name against that
catalogue before launching `run <name> [--apply] [--organization-id <id>]`. The contract the image
honours is in `backfills/README.md`.

The seed job is not created in production at all, so no request — however buggy — can seed
production. Job launches override container *args* only; each job's command is pinned in Terraform.

Every authenticated request publishes audit events (actor = the verified operator email) to the
`{env}admin_audit` collection, fanned out to the `{env}audit_events` topic by the
`{env}admin-t-publish-audit-event` trigger. A backfill or seed run is the exception: the job audits
itself (see below), so its record is written in the cloud as the job's identity, whoever launched it.
Global operations (e.g. a backfill without `--organization-id`) publish one event per organization
sharing the execution id.

### How a job run is audited

Admin launches both jobs with `--requested-by <identity>`: the API passes the operator its gate
verified, the CLI passes `IOperatorAuth.caller_identity()`. Inside the job, before touching any data,
`open_job_audit` (`control_plane.infrastructure.audit.admin_operations`) asks
`IJobRunner.current_execution()` which execution it is and who the cloud attests started it
(`started_by`), then writes `admin_operation.requested`; if that write fails the job exits non-zero
having changed nothing. When the work ends it writes `admin_operation.completed` with `outcome`
`succeeded` or `failed`. Each record carries `execution_id`, `requested_by`, `started_by` and
`requested_by_attested`, which is true only when the cloud attests the same identity the launcher
claimed. The actor is `requested_by`, else `started_by`.

- `backfill.run` (the `backfills` image) also records `backfill` and `apply`, one record per
  organization the run covers. Dry runs are audited the same way.
- `seed.run` (the admin image) records against the organization it seeds: the one given, else the one
  this working tree's seed state recorded. When it has to create one, `requested` names no
  organization and `completed` names the one it created, with `created_organization`; a seed that
  fails before creating one completes with no organization. The feature-only guard refuses production
  before anything is written.

What the cloud attests is in `started_by`: Cloud Run's `creator` on GCP, the execution's
`systemData.createdBy` on Azure when ARM returns it, and nothing on AWS, where ECS records no caller,
so a run there is always recorded as claimed. A run launched through the API is started by admin's own
identity, so its `started_by` is admin and its `requested_by` is the operator admin's gate verified.

## Running

Go through the `m` CLI. The `m` wrapper needs `--` before the Typer arguments.

The CLI does not call the API. Every gate that fronts admin terminates a browser login and admits no
machine, so the CLI resolves the same ports the server uses and launches the job itself, with your
own cloud credentials — then polls the execution and prints its logs. The deployed API is for people
in a browser.

```
m admin -- backfill list
m admin -- backfill run note-word-count
m admin -- backfill run note-word-count --apply
m admin -- backfill run note-word-count --apply --organization-id org_XXXX
m admin -- seed run                                   # org from FEATURE_ENVIRONMENT_SEED_ORGANIZATION_ID, else created
m admin -- seed run --organization-id org_XXXX
```

What `backfill run` and `seed run` do on your machine, in order: start the job with your cloud
credentials, passing `--requested-by` with your `IOperatorAuth.caller_identity()`; then poll the
execution and print the job's logs from the cloud's log store. They write nothing: the job audits the
run and does the work, as the job's identity. So an operator needs:

- the cloud settings the provider's job runner and log reader read: each cloud's `PROVIDER.md` names
  them, and where only Terraform knows them its `m environment-settings` prints them as `export` lines
  (`eval "$(FEATURE_ENVIRONMENT=<env> m environment-settings)"`);
- the roles to start the job and read its execution and logs, which each cloud's `PROVIDER.md` lists.

No Clerk secret and no data role.

The same commands work against production with `FEATURE_ENVIRONMENT=production`: the API at
`admin.acme.example.com` serves only `backfill`, `/organizations`, `/runs`, and `/operations`; the
seed route does not exist there. `GET /organizations` lists every Clerk organization in the
environment (id, name, slug).

Inside the seed job container (`COMPONENT_TYPE=job`, which every cloud's job module sets) the same
command audits the run and executes its worker directly against the stores. The backfill job runs the
`backfills` image, whose `backfill` command does the same for migrations.

Locally there is no container: `client/local_jobs.py` hands the local provider's job runner the same
workers, and the backfill job becomes a subprocess of `BACKFILL_COMMAND` (`m admin` points it at
`backfills/.venv/bin/backfill` when that exists) with its output captured as the execution's logs.
Without a language slot installed, `backfill list` reports an empty catalogue and says why.

`GET /operations` and `m admin -- backfill list` report the deployed image digest and commit sha —
check them before running a backfill you just wrote: a backfill only exists once its image is
deployed.

## Seeding

`seed run` provisions the seed admin (`seed.admin+clerk_test@acme.example.com`) in Clerk, resolves
the organization — `--organization-id`, else `FEATURE_ENVIRONMENT_SEED_ORGANIZATION_ID`, else one it
creates and records under `internal/admin/data/seed/<env>.json` for the next run — makes the admin an
`org:admin` there, mints an impersonation token for the notes service, and writes three notes through
`POST /rest/notes/notes`. It is idempotent: a note whose title already exists is skipped. The job
needs `CLERK_SECRET_KEY`, and its identity must be able to sign JWTs as `{env}notes-s`.

## Deploying

`m deploy-admin` builds the admin and `backfills` images from your working tree and points the
server, the audit trigger, and the seed job at the admin image and the backfill job at the backfills
image (pinned by digest, with `COMMIT_SHA` and `IMAGE_DIGEST` set on the server). Production images build in CI: dispatch the **Deployment** workflow with the `admin`
input checked. Infrastructure lives in its own Terraform stack: `m terraform-admin`.

Some clouds need the edge gate registered by hand before the first `m terraform-admin`. Each branch's
`docs/bootstrap.md` says whether and how.

## Safety

Every backfill route defaults to a **dry run** (`apply: false`) and `backfill run` takes `--apply`.
`seed run` writes by design, and refuses to run against production twice over: its route is absent
from the production API, and the job it launches does not exist in the production project.

## Adding a backfill

Backfills live in `backfills/`, not here; `backfills/README.md` describes the shape. Deploy the image
(`m deploy-admin`, or the Deployment workflow for production) before running one. The job runs the
*deployed* image, so a backfill it does not contain exits non-zero rather than running nothing;
`m admin -- backfill list` reports the deployed digest and the catalogue that image answers with, so
you can check first.
