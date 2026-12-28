---
name: walk-paths
description: Walk every known user path of the web app with the Playwright suite in apps/web/e2e, sort each failure into product fault, flaky spec or outgrown expectation, and keep one GitHub issue per failing path. Use when asked to walk, audit or regression-check the web app's paths, to report how many paths fail, or to look for faults no path covers yet.
---

# Walking the web app's paths

The suite in `apps/web/e2e` is the list of paths. Each test's title starts with a stable id (`W-001`), a path not written yet is a `test.fixme` stub, and a path the suite cannot drive is tagged `@manual`. The count that matters is failing paths; it falls only when a fault is fixed and rises only on a regression or a newly written path.

Ids never change and are never reused. A new path takes the next free number in its area's file. The scaffold ships two paths, for the `notes` sample: a member creates a note and sees it in the list (`W-001`), and its summary appears (`W-002`). When `notes` is retired (`docs/remove-sample.md`), their spec goes with it and the ids are not reused.

## 1. Run

```
FEATURE_ENVIRONMENT=<env> m run-walk                       # every path
FEATURE_ENVIRONMENT=local m run-walk                       # against a running m run-local
FEATURE_ENVIRONMENT=<env> m run-walk -- notes -g W-001     # one file, some ids
FEATURE_ENVIRONMENT=<env> m run-walk -- --list             # the inventory
```

- When the change touches the backend or no feature environment exists, start `m run-local` first and walk `local`, which ignores `WALK_BASE_URL` (`docs/getting-started.md`, Run the whole app on one machine).
- It walks one feature environment: it takes `FEATURE_ENVIRONMENT`, or without it the branch name with dashes dropped (`issue-12` walks `issue12`), and refuses `production` and any name that is not lowercase letters and digits starting with a letter, given or taken from the branch (`main`, `wip/x`, a detached `HEAD`). It starts `pnpm dev` on port 3000, or reuses whatever already serves that port, so stop another worktree's dev server first; `WALK_BASE_URL` points it at a deployed site instead. `apps/web/README.md` lists the variables it reads.
- It signs in through Clerk's testing helpers as the walk users of that environment; a role whose user does not exist is skipped, not failed.
- It needs the development Clerk instance's keys and walk users (`apps/web/README.md`). A cloud session (`CLAUDE_CODE_REMOTE` is `true`) has them only when its environment sets them (`docs/cloud-sessions.md`). Without them, leave the walk to a session on the user's computer and say so; `-- --list` still prints the inventory.
- One run at a time: every path uses the same users. Never start a second run while one is going.
- Results: the JSON report `apps/web/e2e/.results/report.json`, the HTML report in `apps/web/e2e/.report`, and per failure a screenshot and a trace under `apps/web/e2e/.results`.

## 2. Sort each failure

Read the failure's screenshot and the page in its trace before anything else; open the trace's network log when the cause is a request. Then it is one of three things:

- **Product fault.** The app did something a person would call wrong. This is the only kind that becomes an issue.
- **Flaky spec.** The path passes on retry, or fails differently each time, because of the spec: a selector, a race, an assertion on a model's wording. Fix the spec. A spec that flakes twice is rewritten to assert structure, or put back to a stub.
- **Outgrown expectation.** The app changed on purpose. Check the PRD under `docs/product/prds/` that leads the behaviour; if it agrees with the app, change the spec, and if it does not, ask the user which is right.

Assert structure, never generated wording: a request finished, a row appeared or left the list, a dialog opened, no id is shown. When a failure turns on what the product should do, ask the user rather than deciding.

Do not fix a product fault while walking. Walking finds and files; fixing is a separate, chosen piece of work (`cover-reported-fault`).

## 3. Keep the issues in step

Issues carry the label `ux-walk` and a title that starts with the path's id in brackets.

```
gh api --paginate "repos/{owner}/{repo}/issues?labels=ux-walk&state=all&per_page=100" --jq '.[] | select(.pull_request | not) | {number, title, state}'
```

`gh api` fills in `{owner}` and `{repo}` from the checkout's remote. In a cloud session `gh issue` is blocked: list, open, comment on and close issues with the built-in GitHub tools or `gh api`.

- **A failing path with no issue:** open one, titled `[W-001] <what is wrong, in a sentence>`, with the steps, what was expected, what happened, and the failing assertion. Attach nothing that holds a token or a person's real email.
- **A failing path with an open issue:** comment only if what fails has changed.
- **A passing path with an open issue:** close it, naming the commit that fixed it.
- **A closed issue whose path fails again:** reopen it.
- **Won't fix:** the user says so; close the issue as not planned and change the spec's expectation in the same change.

Creating, commenting on and closing issues is outward-facing: do it when the user asked for the walk to be filed, and otherwise report the changes you would make.

## 4. Report

One short table: paths passing, failing, skipped for a missing user, stubs, manual; then what changed since the last run (newly failing, newly fixed) with ids. Say plainly which failures you sorted as spec problems and fixed.

## 5. Exploring

When asked to look for faults no path covers, drive the signed-in browser (the `verify` skill) through one area at a time. Everything found becomes a new stub or spec with the next id, or a note for the user. Nothing found this way is fixed or filed until a spec fails on it.

## Writing a path

- Put it in the spec file for its area, under the `describe` for its role.
- Use the shared helpers in `apps/web/e2e/support/` for signing in, navigating and making unique names; add a helper there rather than repeating steps across specs.
- Make the data the path needs and give it a unique name per run (`unique()`); assert only on that data. Remove what would pile up through the product's own remove route when the test ends, pass or fail: one helper per kind of data in `apps/web/e2e/support/walk.ts`, called from the spec's `test.afterEach`. Call the API as the signed-in page with `api()`, and an asks-first route with `confirmed()`, which previews and then confirms; `removeNotes()` is the example.
- Never depend on a name a model chose.
- Run the one path alone before running its file.
