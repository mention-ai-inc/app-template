# Start a new product

Choose a backend language and a cloud, generate an independent repository, and deploy the notes web sample to a demo environment. Ask an agent to use `start-project`, or follow the same steps below yourself. The first milestone is signing in, creating an organization, saving a note, and seeing its summary.

## 1. Standalone beta and creation

Install uv, Git, and either Claude Code or Codex. Use the agent's own installation and
sign-in process; the launcher never collects agent credentials. Supported environments
are macOS and Linux, including WSL. Native Windows shells are not supported.

The beta package and template snapshots are public. Run from any directory:

```sh
uvx mention-template
```

The equivalent form is `uv run --no-project --with mention-template mention-template`.
For a reproducible version, use `uvx --from mention-template==0.1.0b5 mention-template`.
The launcher asks for agent, backend language, cloud, and destination, downloads the pinned
snapshot of that language-and-cloud leaf, creates the independent repository, and opens the agent
in it. You can supply answers as flags:

```sh
uvx --from mention-template==0.1.0b5 mention-template --agent claude --language python --cloud aws --directory ./my-product
uvx --from mention-template==0.1.0b5 mention-template resume ./my-product --agent codex
```

The language decides what the product backend is written in: `library/`, `services/*` and
`backfills/` come in that language, with its own test runner, image recipes and OpenAPI generator.
Python is the only backend language today; a TypeScript backend is planned. The `m` CLI and the
`internal/admin` control plane are Python on every leaf, because they are tooling rather than product, and
the web, mobile and MCP apps are TypeScript on every leaf. The cloud decides the Terraform estate,
the deployment targets and the provider package behind the control plane's ports; the application
code is the same on every cloud.

The destination's directory name becomes the product's slug (`project.json` `slug`, the `packages/<slug>-*` names and every renamed identifier), so it must use lowercase letters, digits and single hyphens, starting with a letter: `north-star-2` is accepted; `north-star 2`, `North-Star-2` and `north_star2` are refused, and the error names the directory. The display name is set separately in `project.json` and may be anything.

Resume preserves configuration and can switch agents. It starts a new conversation that
inspects actual progress. Missing agent installations produce guidance before any project
is created. Sign-in failures or exiting the agent leave the project available for resume.
This beta does not establish successful live cloud onboarding; see `docs/setup-verification.md`.
Contributors can also create projects directly from their checkout using the route below.

### Contributor route from a checkout

Supported developer environments are macOS and Linux, including WSL. Native Windows shells are not supported. Install Git, Python 3.9 or newer, and GNU Make first (on macOS, GNU Make is usually named `gmake`). Configure your Git author identity before your first commit.

Clone this template with its leaf branches available, then run from the template checkout:

```sh
./infrastructure/cli/_bin/m new-project -- --language python --cloud aws --directory ../my-product
```

Choose `python` and one of `gcp`, `aws`, or `azure`; the export comes from the leaf branch `<language>/<cloud>`. The destination must be absent or empty and outside the template checkout. The leaf must exist in the checkout as a local branch `<language>/<cloud>` or as the remote-tracking branch `origin/<language>/<cloud>`; a single-branch clone has neither, so fetch it first with `git fetch origin <language>/<cloud>:<language>/<cloud>`. The same naming rule applies to the destination's directory name. The command exports the selected committed revision, creates a fresh Git repository on `main`, and records its origin, language and cloud in `project.json`. Uncommitted template edits are not included. No remote is configured and nothing is published or deployed.

Continue all subsequent steps inside the new repository. Its `main` contains the selected backend and provider. Edit application and infrastructure files normally; this template's rules for maintaining its language and cloud branches do not apply to your product. Future template changes are adopted selectively, without a promised upstream merge workflow.

## 2. Project identity and local tools

Edit `project.json`: set the slug, display name, domain (for example `product.example.com`), and GitHub `owner/repository`. Provider field descriptions live in `infrastructure/cli/provider/project.json`. Leave values that you do not have yet empty; fill them as the cloud guide produces them. Do not put tokens, passwords, private keys, or secret values in this file.

Install GNU Make and Python 3.9 or newer for repository commands, Node 22 or newer, pnpm 10 (the version is pinned in package.json), uv, and optionally direnv. uv installs the project's Python 3.13 environment. Cloud deployment additionally requires Terraform, jq, Docker with buildx, and your provider CLI; follow the provider guide before using them.

```sh
./infrastructure/cli/_bin/m configure-project
./infrastructure/cli/_bin/m configure-project -- --apply
./infrastructure/cli/_bin/m doctor -- --stage local
```

Preview performs no writes. Apply renames packages and configured references, regenerates dependencies and API clients, formats the Python files it rewrote, and synchronizes agent guidance. Review its diff. Repeat after changing project.json; unchanged inputs are a no-op. If an existing file conflicts, reconcile it rather than discarding product work. An interrupted apply can be retried. The committed `.project-template.json` stores original template text and managed-file hashes for this purpose; it contains no credentials.

Without direnv, keep using the checked-in executable or add `infrastructure/cli/_bin` to PATH. With direnv installed and its shell hook configured, run `direnv allow`. Copy `.env.example` to ignored `.env` only if you need local application credentials. Do not commit `.env`.

Create an empty GitHub repository, review and commit the generated project, add its remote, and push `main`. GitHub publication is a separate user action. The configured repository name must match the repository that will run CI.

To work on the repository from Claude Code in the browser or on a phone, connect it as `docs/cloud-sessions.md` describes. The sessions need no cloud account.

## 3. Cloud foundation

Follow `docs/bootstrap.md` on your selected cloud. It identifies the manual account, billing, initial identity, Terraform state, and DNS steps. Keep external account creation and secret entry in the respective consoles. Credentials are never supplied in a chat transcript.

Run `m doctor -- --stage cloud` as you configure identifiers. It uses read-only provider checks and prints next actions. Missing identifiers, permissions, or tools block only the relevant stage. Some values become available after operations provisioning; return to project.json and apply them then.

The first deployment needs Clerk, Gemini, Vercel, and cloud infrastructure. Sentry, Logfire, admin, MCP, and mobile credentials are unnecessary while those integrations are disabled. Infrastructure still incurs the provider's normal resource charges; inspect the Terraform plan before applying it.

## 4. Clerk and first-user setup

Create a Clerk application with organizations enabled. Start with its development instance for demo. Put its publishable key and full JWKS URL in `clerk.feature` in project.json. Store its secret key as described by the cloud guide. The notes sample does not require a webhook. Production will use separate values later.

The web app requests a JWT template named `main`. Configure that template to supply these claims using Clerk's user and active-organization fields:

```json
{
  "uid": "{{user.id}}",
  "organization_id": "{{org.id}}",
  "clerk_role": "{{org.role}}",
  "organization_public_metadata": "{{org.public_metadata}}"
}
```

Preserve standard token time claims and use the instance's normal signing keys. Organization public metadata must be an object (an empty object is sufficient for the sample). Preview a token in Clerk and verify these claims before testing API requests. `clerk_role` must resolve to `org:admin` or `org:member`.

Enable the sign-in/sign-up method you intend to use. Visit demo, sign in, and create or select an organization using the organization picker. Do not bypass authentication or use an unsigned local token to verify deployment. Configure production DNS and instance keys only when preparing production.

### Run the whole app on one machine

With the development instance set up, `m run-local` runs the web app and the whole backend with nothing deployed, at `http://localhost:3000`. It needs `m init` to have run, `redis-server` and `jq` (`brew install redis jq` on macOS, `sudo apt-get install redis-server jq` on Ubuntu), port 3000 free, and these in `.env` or the shell:

| Variable | Value |
| --- | --- |
| `VITE_CLERK_PUBLISHABLE_KEY`, `CLERK_SECRET_KEY` | The development instance's `pk_test_` and `sk_test_` keys, from [API keys](https://dashboard.clerk.com/~/api-keys) in the Clerk Dashboard. Live keys are refused. |
| `CLERK_JWKS_URL` | The instance's Frontend API URL, on the same page, followed by `/.well-known/jwks.json`. |
| `GEMINI_API_KEY` | A real key; summaries come from Gemini. Use a separate Google project with a low monthly spend cap, set on AI Studio's [Spend page](https://aistudio.google.com/spend). |

The port is fixed, so only one can run on a machine at a time. It lists everything that is missing before it starts anything, and prints `Ready` with the address when the app answers. Each process's output is also in `.local/logs/`. Ctrl-C stops everything, and so does any process that exits. The web app hot-reloads; restart after a backend edit. Everything listens on `127.0.0.1` only.

Data is kept in `.local/state.sqlite3` between runs. The file only grows; `m run-local -- --reset` deletes it and starts empty.

It runs each service's REST server and pools, not admin, MCP, mobile or scheduled jobs. In this template, run it on a leaf branch such as `python/gcp`, because `main` has no backend. `docs/setup-verification.md` records what has been tried.

## 5. Deploy and verify demo

Complete the cloud-specific secret and DNS steps, then preview infrastructure with the provider's `terraform-plan-*` targets. After authorizing deployment:

```sh
FEATURE_ENVIRONMENT=demo m create-feature-environment
m doctor -- --stage demo
```

Creation deploys services and the configured surfaces. Health polling stops after ten minutes with an error; inspect the deployment logs and retry after fixing the cause. Terraform or build failures must stop the sequence.

Open the web URL reported by deployment. Sign in, select an organization, create a note, and wait for a nonempty summary. Reload to verify persistence. Record the revision and actual results in `docs/setup-verification.md`; health checks alone are not a successful walkthrough. Once walk users exist in the development Clerk instance, `FEATURE_ENVIRONMENT=demo m run-walk` repeats the sign-in, note (`W-001`) and summary (`W-002`) paths in a browser; `apps/web/README.md` lists the variables it needs and how to create the users.

For a failed deployment, retain the environment while diagnosing. To remove demo when you are ready:

```sh
FEATURE_ENVIRONMENT=demo m destroy-feature-environment
```

This deletes that environment's data. Shared operations resources and manually created state storage require separate, deliberate cleanup described by the cloud guide.

## 6. Continue building

Fill in the product overview and requirements, use `define-design` for your brand and application design, and build the first real service (`docs/add-service.md`; a deployable that owns no aggregates is an app, `docs/add-app.md`) before removing notes (`docs/remove-sample.md`). Optional surfaces and monitoring are enabled in project.json, followed by configure-project and their documented account/secret setup. Disabling a previously deployed surface does not delete its resources; destroy that surface before disabling it.

PR merges deploy configured surfaces to demo by default. Set `deployment.auto_demo` to `false` in project.json to pause automatic demo deployment; omitted settings preserve the default. The Deployment workflow also accepts an explicit `environment=demo` dispatch while paused. Manual dispatch defaults to production for compatibility. A partial manual demo deployment does not advance the full demo deployment baseline. Production is an explicit workflow dispatch: first configure `clerk.production`, the production secrets and DNS, and any enabled integrations. `EXPO_TOKEN` and store accounts are only needed when enabling mobile distribution. `docs/mobile.md` covers the `mobile` pull-request label, the app version rule, and mobile Sentry.
