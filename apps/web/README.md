# web

The acme web app: Vite, React, TanStack Router, Clerk, Sentry, and the shared `@packages/acme-api-client`.

```
m run-local                           # with the whole backend, nothing deployed
FEATURE_ENVIRONMENT=<env> m run-web   # against a feature environment's API
```

Use `m run-local` when a change touches the backend or there is no feature environment; `docs/getting-started.md` (Run the whole app on one machine) says what it needs.

Environment: `VITE_CLERK_PUBLISHABLE_KEY`, `VITE_FEATURE_ENVIRONMENT` (empty in production) and `VITE_API_URL`, which replaces the API address derived from the environment. `m run-local` sets the last two; no deployment sets `VITE_API_URL`.

## Workspace packages

The packages under `packages/` ship source, and what they import at runtime is a `peerDependency` the app installs. Each package also installs its peers in its own `node_modules` for its type checks and tests; the app's bundler never takes them from there. `vite.config.ts` dedupes every peer of the workspace packages the app depends on, and `apps/mobile/metro.config.js` resolves the same peers from the mobile app, so the app, the API client and React Query share one copy and one `QueryClient` context. A build that would still take a module from a workspace package's own `node_modules` fails, and `m run-checks-frontend` bundles the web and mobile apps (`pnpm run check-bundle`) to check.

## Sentry

Production builds report errors, React render errors and router traces to Sentry when `VITE_SENTRY_DSN` is set at build time; without it the SDK sends nothing, and development never sends. Events carry the environment (`VITE_FEATURE_ENVIRONMENT`, else `production`), the signed-in user's id and the active organization's id.

Only when `SENTRY_AUTH_TOKEN` is set does a production build emit hidden source maps, tag the release, upload the maps to the project named by `SENTRY_ORG` and `SENTRY_PROJECT`, and delete them from `dist`. Without the token it emits no source maps and uploads nothing.

`monitoring.sentry` in `project.json` decides whether a deployment supplies these values: `configure-project` writes it as `enable_sentry` to `infrastructure/terraform/configurations/web/project.auto.tfvars.json`, as it does for the services and admin. With it off, the build gets no DSN or token and the code stays inert.

## Walking the paths

The Playwright suite in `e2e/` is the list of the app's user paths (the `walk-paths` skill). Each test title starts with a path id such as `W-001`.

```
FEATURE_ENVIRONMENT=<env> m run-walk                      # every path
FEATURE_ENVIRONMENT=<env> m run-walk -- notes -g W-001    # one file, some ids
FEATURE_ENVIRONMENT=<env> m run-walk -- --list            # the inventory
```

`m run-walk` walks one feature environment: it takes `FEATURE_ENVIRONMENT`, or without it the branch name with dashes dropped (`issue-12` walks `issue12`), and refuses `production` and any name that is not lowercase letters and digits starting with a letter, given or taken from the branch (`main`, `wip/x`, a detached `HEAD`). It runs `pnpm run walk` here. It starts `pnpm dev` on port 3000 unless `WALK_BASE_URL` points it at a deployed site. Whatever already answers on port 3000 is reused as it is, even another worktree's dev server or one pointed at another environment: stop it first, or set `WALK_BASE_URL`. Run `pnpm exec playwright install chromium` once per machine, or set `CHROME_PATH` to an installed Chrome.

To walk the app on your own machine, leave `m run-local` running and use `FEATURE_ENVIRONMENT=local m run-walk`. It refuses to walk anything on port 3000 other than `m run-local`, always uses `http://localhost:3000`, and ignores `WALK_BASE_URL` and `VITE_API_URL`.

It signs in through Clerk's testing helpers, so it needs the development Clerk instance's keys and users and an organization that already exist there. Unlike `m run-local`, it does not read `.env` itself: direnv loads it, or export the variables.

| Variable                                | Meaning                                                                                              |
| --------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| `CLERK_PUBLISHABLE_KEY`                 | The development instance's publishable key; `m run-walk` falls back to `VITE_CLERK_PUBLISHABLE_KEY`. |
| `CLERK_SECRET_KEY`                      | The development instance's secret key (`sk_test_`).                                                  |
| `WALK_ADMIN_EMAIL`, `WALK_MEMBER_EMAIL` | The walk users. A role whose user is unset or cannot sign in is skipped, not failed.                 |
| `WALK_ORGANIZATION`                     | The name of the organization the walk users belong to.                                               |
| `WALK_BASE_URL`                         | Optional: a deployed site to walk instead of the local dev server. Ignored for `local`.              |

### Walk users

Create them once in the [Clerk Dashboard](https://dashboard.clerk.com), in the development instance:

1. The `main` JWT template must exist (`docs/getting-started.md`, section 4).
2. In [Organization settings](https://dashboard.clerk.com/~/organizations-settings), select **Membership optional**. With **Membership required**, the default, signing in leaves a session task, which [Clerk's sign-in helper](https://clerk.com/docs/guides/development/testing/playwright/test-helpers) does not support.
3. In [Users](https://dashboard.clerk.com/~/users), select **Create user** for an admin and a member. Use [test addresses](https://clerk.com/docs/guides/development/testing/test-emails-and-phones) such as `walk-admin+clerk_test@example.com`, which Clerk never sends mail to. Leave multi-factor authentication off.
4. In [Organizations](https://dashboard.clerk.com/~/organizations), select **Create Organization**. Both users must be [members](https://clerk.com/docs/guides/organizations/add-members/invitations) of it, one with the role Admin (`org:admin`) and one with Member (`org:member`).
5. Set `WALK_ADMIN_EMAIL`, `WALK_MEMBER_EMAIL` and `WALK_ORGANIZATION` (the organization's name) in `.env`.

### What a run leaves

Sign-in state is kept in `e2e/.auth`, results with screenshots and traces in `e2e/.results`, and the HTML report in `e2e/.report`. Shared steps live in `e2e/support/walk.ts`; teardown does too, one helper per kind of data a path makes, called from the spec's `test.afterEach`. `removeNotes` removes the note `W-001` or `W-002` made through the notes remove route, previewing and then confirming with the signed-in page's Clerk token, against the walked environment's API. `pnpm run type-check` checks `src/`, and `e2e/` with `playwright.config.ts` through `e2e/tsconfig.json` (Node types); ESLint covers `src/` only.
