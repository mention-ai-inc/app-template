---
paths:
  - "apps/web/**"
---

## Iterate on web changes locally, not by deploying

A web change is checked on a local server, not by running `m deploy-web` and looking at the deployed site. Use `m run-local` when the change also touches the backend or no feature environment exists: it runs the web app and the whole backend on one machine (`docs/getting-started.md`, Run the whole app on one machine). A change confined to `apps/web/**` can use a dev server pointed at an already-deployed feature environment instead. Vite hot-reloads edits in seconds; a deploy takes minutes, ties up the environment, and tells you nothing the local server would not.

### The loop

1. Start `m run-local`, or start the dev server from the worktree, pinning the environment explicitly (a stale `FEATURE_ENVIRONMENT` shell export silently overrides the branch-derived value):

   ```
   FEATURE_ENVIRONMENT=<env> m run-web
   ```

   `m run-web` serves `http://localhost:3000` with `VITE_FEATURE_ENVIRONMENT=<env>`, so the app talks to `https://<env>api.<domain>` and signs in with the development identity-provider instance.
2. Open `http://localhost:3000` in the Chrome browser tools and sign in. The developer's own browser session carries the sign-in, so this works without a headless auth path.
3. Edit, let the page hot-reload, and check the screen visually. Repeat until the change is right.
4. Only then deploy, and only when the user asks for the environment updated or wants to review the final build themselves.

### When this does not apply

- The change also touches Terraform or a cloud provider package. `m run-local` uses neither, so that half must deploy first.
- Mobile: use `m run-mobile-device-<platform>` on a device or simulator instead. The principle is the same: never deploy just to look at a UI change.
- A cloud session (`CLAUDE_CODE_REMOTE` is `true`). Nobody is signed in to its browser. When the environment has the variables in `docs/cloud-sessions.md`, start `m run-local` and take a screenshot as the `verify` skill describes. Otherwise run `m run-checks-frontend`, and say in the pull request which screens still need a look on a developer's computer.
