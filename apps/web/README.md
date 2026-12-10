# web

The acme web app: Vite, React, TanStack Router, Clerk, Sentry, and the shared `@packages/acme-api-client`.

```
pnpm dev
```

Environment: `VITE_CLERK_PUBLISHABLE_KEY`, `VITE_FEATURE_ENVIRONMENT` (empty in production).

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

`m run-walk` walks one feature environment: it takes `FEATURE_ENVIRONMENT`, or without it the branch name with dashes dropped (`issue-12` walks `issue12`), and refuses production (an empty value, the `main` branch, or `production`) and any name that is not lowercase letters and digits starting with a letter, such as the `wip/x` a branch named `wip/x` would give. It runs `pnpm run walk` here. It starts `pnpm dev` on port 3000 unless `WALK_BASE_URL` points it at a deployed site. Whatever already answers on port 3000 is reused as it is, even another worktree's dev server or one pointed at another environment: stop it first, or set `WALK_BASE_URL`. Run `pnpm exec playwright install chromium` once per machine.

It signs in through Clerk's testing helpers, so it needs the development Clerk instance's keys and users and an organization that already exist there:

| Variable                                | Meaning                                                                                              |
| --------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| `CLERK_PUBLISHABLE_KEY`                 | The development instance's publishable key; `m run-walk` falls back to `VITE_CLERK_PUBLISHABLE_KEY`. |
| `CLERK_SECRET_KEY`                      | The development instance's secret key (`sk_test_`).                                                  |
| `WALK_ADMIN_EMAIL`, `WALK_MEMBER_EMAIL` | The walk users. A role whose user is unset or cannot sign in is skipped, not failed.                 |
| `WALK_ORGANIZATION`                     | The name of the organization the walk users belong to.                                               |
| `WALK_BASE_URL`                         | Optional: a deployed site to walk instead of the local dev server.                                   |

Sign-in state is kept in `e2e/.auth`, results with screenshots and traces in `e2e/.results`, and the HTML report in `e2e/.report`. Shared steps live in `e2e/support/walk.ts`; teardown does too, one helper per kind of data a path makes, called from the spec's `test.afterEach`. `removeNotes` removes `W-001`'s note through the notes remove route, previewing and then confirming with the signed-in page's Clerk token, against `https://${VITE_FEATURE_ENVIRONMENT}api.acme.example.com`. `pnpm run type-check` checks `src/`, and `e2e/` with `playwright.config.ts` through `e2e/tsconfig.json` (Node types); ESLint covers `src/` only.
