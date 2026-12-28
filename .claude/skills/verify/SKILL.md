---
name: verify
description: How to run and observe this repo's web app and feature-environment API for runtime verification.
---

# Verifying changes at runtime

If `LANGUAGE.md` exists beside this file, read it first.

## Web app (apps/web)

- First choice when a change touches the backend or no feature environment exists: `m run-local`, which serves the web app and the whole backend at `http://localhost:3000` with nothing deployed. `docs/getting-started.md` (Run the whole app on one machine) has what it needs.
- Against a feature environment: `m run-web` (or `cd apps/web && pnpm dev --port <port>`); it sources `infrastructure/cli/_helpers/set-feature-environment`, deriving `FEATURE_ENVIRONMENT` from the branch name with dashes stripped (`issue-297` → `issue297`) and refusing to start when that is not an environment name (`main`, `claude/x`). `FEATURE_ENVIRONMENT=production` is the only way to name production. A stale `FEATURE_ENVIRONMENT` shell export silently overrides this — pin it explicitly.
- The app requires Clerk sign-in. For a look at a screen, open `http://localhost:3000` in a browser tool that runs in the developer's own browser: their session carries the sign-in, so visual checks happen locally against the feature environment's API. With `m run-local`, sign in there the same way. Never deploy to a feature environment just to look at a UI change (rule `web-verify-locally`).
- Headless, `FEATURE_ENVIRONMENT=<env> m run-walk` runs the Playwright walk suite in `apps/web/e2e` (the `walk-paths` skill), signed in through Clerk's testing helpers as the environment's walk users. It needs `CLERK_SECRET_KEY` (the development instance's `sk_test_` key), `CLERK_PUBLISHABLE_KEY` (falls back to `VITE_CLERK_PUBLISHABLE_KEY`), `WALK_MEMBER_EMAIL` and `WALK_ADMIN_EMAIL` (a role whose user is unset is skipped), and `WALK_ORGANIZATION`; `WALK_BASE_URL` walks a deployed site instead. It walks one feature environment: it takes `FEATURE_ENVIRONMENT`, or without it the branch name with dashes dropped (`issue-12` walks `issue12`), and refuses `production` and any name that is not lowercase letters and digits starting with a letter, given or taken from the branch (`main`, `wip/x`, a detached `HEAD`). Without `WALK_BASE_URL` it reuses whatever already serves port 3000, so stop another worktree's dev server first or point `WALK_BASE_URL` at your own. `apps/web/README.md` has the table and how to create the users. `FEATURE_ENVIRONMENT=local m run-walk` walks a running `m run-local` and nothing else: it ignores `WALK_BASE_URL`.
- Screenshot of a signed-in page, headless: write a temporary `apps/web/e2e/screenshot.spec.ts`, run `FEATURE_ENVIRONMENT=<env> m run-walk -- screenshot`, read the image, and delete the spec. `as()` opens the page with the sign-in the walk saves in `e2e/.auth`; after one run, `-- screenshot --no-deps` reuses that sign-in instead of making a new one.

  ```ts
  import { as, notes, test } from "./support/walk";

  as("member");

  test("screenshot", async ({ page }) => {
    await notes(page);
    await page.screenshot({ path: "e2e/.results/screenshot.png", fullPage: true });
  });
  ```
- Module-level runtime smoke check without a browser: fetch transformed modules from Vite, e.g. `curl http://localhost:<port>/src/components/<file>.tsx` — 200 with no `Failed to resolve` in the body proves the import graph (including `@packages/*` workspace packages) resolves. Workspace package internals resolve via `/@fs/...` URLs found in the importing module's output.
- lucide-react resolves from the repo-root `node_modules/lucide-react` (pnpm hoisted); to check icon names exist: `node -e "require('<repo>/node_modules/lucide-react/dist/cjs/lucide-react.js')"`.

## API

- Base URL: `https://<env>api.<domain>` for a feature environment, `http://localhost:3000` for `m run-local`; per-service OpenAPI spec at `/rest/<service>/openapi` (NOT `openapi.json`), Swagger UI at `/rest/<service>/docs`. Use the spec to confirm routes are deployed.
- No `m` target mints an API token. Authenticated API driving requires a token from a real signed-in session (or a walk path that drives the screen that calls the route); without one, limit verification to unauthenticated surfaces (OpenAPI spec, 401 behavior).
