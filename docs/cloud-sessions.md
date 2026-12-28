# Cloud sessions

A Claude Code cloud session works on this repository in a fresh virtual machine, started from
[claude.ai/code](https://claude.ai/code), the Claude mobile app or the desktop app. It can take a change
from edit to pull request without a laptop. Nothing has to be installed by hand: when the session starts
or resumes, the `SessionStart` hook in `.claude/settings.json` runs
`infrastructure/cli/env-setup/start-cloud-session`, which puts `m` on the PATH and runs `m init`. The
hook does nothing on your own computer.

Anthropic's documentation covers the rest:
[cloud environments](https://code.claude.com/docs/en/cloud-environments).

## Connect the repository

Install the [Claude GitHub App](https://github.com/apps/claude) on the repository, or on the
organization with access to it. Then open [claude.ai/code](https://claude.ai/code) and pick the
repository for a new session.

## Create an environment

The environment a new account starts with is enough for code, checks and tests. Create one of your own
when a session should also reach a deployed environment, Clerk or Expo: at claude.ai/code, open the
environment selector under the message box, then **New environment**.

1. Set **Network access** to **Limited**.
2. Leave **Allow package managers** on. It covers PyPI, npm, GitHub, `*.googleapis.com` and the main
   container registries.
3. Add these under **Allowed domains**:

   ```
   *.acme.example.com
   api.clerk.com
   *.clerk.accounts.dev
   img.clerk.com
   clerk-telemetry.com
   api.expo.dev
   ```

   `api.expo.dev` is needed only for mobile work.
4. Leave the setup script empty. The hook does that work.

Code, checks and tests need no **environment variables**. Everyone who can use the environment can read
the ones you set, and so can every command in its sessions. Never put production or cloud provider
credentials there.

To run the app with `m run-local` and walk it, the environment needs the Clerk domains above, which
**Default** does not allow unless you add them, and these variables, with development values only:

| Variable | Where it comes from |
| --- | --- |
| `CLERK_SECRET_KEY`, `CLERK_JWKS_URL`, `VITE_CLERK_PUBLISHABLE_KEY`, `GEMINI_API_KEY` | `docs/getting-started.md`, Run the whole app on one machine |
| `WALK_ADMIN_EMAIL`, `WALK_MEMBER_EMAIL`, `WALK_ORGANIZATION` | `apps/web/README.md`, Walk users |

The Gemini key should belong to a separate project with a low spend cap.

## What works

- `m run-checks`, `m check-api-contract`, `m run-tests-backend` and every other check and test suite.
- `m compile-api`, where the backend language is installed.
- Committing, pushing and opening a pull request, through the built-in GitHub tools. `gh api` works too;
  `gh pr` and `gh issue` do not, because GitHub's GraphQL API is blocked.
- Docker, once started, and test suites that need a local container.
- `m run-local` and, beside it, `FEATURE_ENVIRONMENT=local m run-walk`, with the Clerk domains and variables above.
  Redis and Chrome are already installed, and `CHROME_PATH` points the walk at Chrome. Nobody has tried this in a
  cloud session yet (`docs/setup-verification.md`).

In this template, start a backend session from a leaf branch such as `python/gcp`, because `main` has no
backend. A generated product has everything on `main`.

## What stays on your computer or in GitHub Actions

| Work | Where |
| --- | --- |
| Deploys, Terraform and production data | The GitHub Actions workflows, or a computer signed in to the cloud provider |
| Trying a change against its own backend | The `needs-feature-environment` label on the issue, which deploys one from GitHub Actions |
| Anything that needs your own sign-ins, such as provider consoles, and the web app's signed-in screens when the variables above are not set | A session on your computer |
| The iOS Simulator and builds on a device | A Mac, or EAS through the `mobile` pull request label (`docs/mobile.md`) |

## When something is wrong

The hook leaves Claude a line that says ready, or failed with its log's path and last 20 lines. After a
failure, ask Claude to run `m init` again and read the error. The line also says whether `m` is on the
PATH, and how to call it when it is not.

- **`m` is not found and there was no line from the hook.** Claude Code does not run a repository's
  hooks in a session with several repositories, in a Claude Tag session, or in the cloud threads of a
  Claude project. Ask Claude to run `./infrastructure/cli/_bin/m init` and to call `m` by that path.
- **A download is refused with a 403.** The environment does not allow the host. Add it under **Allowed
  domains**.
