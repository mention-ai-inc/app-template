# Remove the sample

The scaffold's business logic is one sample service, `notes`, wired into every layer so that the
whole pipeline is exercised on the first deploy. The admin seed, the golden documents and the surfaces are built on it, so it cannot simply be
deleted: each of those moves to a real service first. Follow this file top to bottom on one branch; at the end every
check is green and no code names `notes`.

This file names what is the same for every language and cloud. Two companions, which a generated
product always has, carry the rest under the same section numbers:

- `docs/remove-sample.language.md`, from the backend language: the kernel's notes payloads and
  tests, the package itself, the example backfill.
- `docs/remove-sample.provider.md`, from the cloud: the Terraform entries, the onboarding targets
  and helpers that drive a demo note, and the provider tests that use `notes` as their service.

## 0. Before you start

- **A real service is deployed.** Add it with `docs/add-service.md` (its `Service` member, its
  Terraform entry, a deploy) before removing anything here. The `Service` enum is never left
  empty: the kernel's and the providers' tests run against its first member
  (`control_plane._testutils.deployables.a_service()`), and the admin seed needs a service to call. It is called `<new>` (`Service.<NEW>`)
  below.
- **A real backfill exists**, if the product keeps backfills: the example is the note word count
  (section 6 of the language companion).

Find every reference as you go. Use `-w` for whole words: macOS git ignores `\b` inside `-E` and
silently matches nothing.

```
git grep -n -i -E "notes?_service|services/notes|NoteID|NoteCreated|NoteSummarized|SummarizeNote|Service\.NOTES|removeNotes" -- ':!pnpm-lock.yaml' ':!*.lock' ':!.claude' ':!.cursor'
git grep -n -i -w -E "notes?" -- ':!pnpm-lock.yaml' ':!*.lock' ':!.claude' ':!.cursor'
```

The second search also finds English uses of "note" and the test fixtures that read no route;
sections 1 and 8 say which stay.

## 1. Surfaces

| File | What |
| --- | --- |
| `apps/web/src/routes/notes.tsx`, `apps/web/src/pages/notes/` | Delete. In `routes/index.tsx`, redirect `/` to the new service's first page; when it has no page yet, add a home page showing the signed-in organization and redirect there. Not `/switcher`: it sends the member back to `/` once an organization is chosen. Regenerate `routeTree.gen.ts` with `pnpm exec vite build` in `apps/web`; `pnpm build` type-checks first and fails on the stale tree. |
| `apps/mobile/app/(member)/notes.tsx` | Replace it with the new service's first screen or, when the service has no screen yet, a home screen showing the signed-in organization: `(member)/_layout.tsx` needs at least one tab. Point the tab there and the redirect in `app/index.tsx` at it. |
| `apps/web/e2e/notes.spec.ts` | Delete: it holds walk paths `W-001` and `W-002`, the notes paths, and their ids are never reused. The first real path takes the next free id. |
| `apps/web/e2e/support/walk.ts`, `apps/web/e2e/auth.setup.ts` | Remove `NOTES_ROUTE`, the `notes` page helper and `removeNotes` from `walk.ts`, and the `notes(page)` call from `auth.setup.ts`, which then waits for the page the `/` redirect opens. Remove the notes examples from `apps/web/README.md` and the `walk-paths` and `verify` skills (the screenshot spec in `verify` calls `notes(page)`). |
| `apps/mcp/src/notes.test.ts` | Delete: it drives the notes tools of the committed manifest, which loses them in section 5. The rest of `apps/mcp/` stays: it offers whatever `packages/acme-tools/manifest.json` lists, and `manifest.test.ts` checks any manifest, empty included. |
| `packages/acme-api-client/src/queries/notes.ts`, `hooks/use-notes.ts` | Delete. Remove the exports from `index.ts` and the `notes` entry from `queries/keys.ts`. |
| `apps/mcp/src/manifest.fixture.ts`, `packages/acme-api-client/src/tool-caller.test.ts`, `packages/acme-tools/src/index.test.ts` | Nothing: their notes tools are written in the test and read no route. |

## 2. Admin

| File | What |
| --- | --- |
| `internal/admin/admin/seed/auth.py`, `internal/admin/admin/seed/clients.py` | Mint the impersonation token for, and call, `Service.<NEW>` instead of `Service.NOTES`. |
| `internal/admin/admin/seed/phases/notes.py` | Delete. Remove the phase from `seed/runner.py`, add one for the new service if the feature-environment seed should populate it (`docs/add-service.md` section 6), and fix the docstrings in `seed/commands.py` and `cli.py`. |
| `internal/admin/tests/server/test_jobs.py` | Uses a notes job name as a fixture string. Rename. |

Admin depends on `control-plane` alone, so no dependency manifest or image recipe names the
service.

## 3. Infrastructure and workflow

Section 3 of `docs/remove-sample.provider.md`: the `notes` entry of the services Terraform
configuration and every other place the cloud's Terraform, onboarding targets and helpers name it.

`.github/workflows/deployment.yaml` needs nothing: the deployment plan lists the services, the
directories under `services/` holding a file git tracks or would track, so `notes` leaves it with
its files; an ignored `.venv` or build output left in `services/notes` does not keep it.

## 4. Shared kernel

| File | What |
| --- | --- |
| `control-plane/control_plane/domain/value_objects/common.py` | Remove `NOTES` from the `Service` enum. `<new>` is already there (section 0); `App` holds the backend apps, if any (`docs/add-app.md`). |
| `control-plane/control_plane/infrastructure/persistence/storage.py` | Re-key the `Service.NOTES` entry of `SERVICE_BUCKETS` to `Service.<NEW>` when the new service uses the cache bucket, and remove it otherwise. Provider tests that build a bucket for a service follow it (section 4 of the provider companion). |
| `control-plane/tests/` | Nothing: the kernel's tests run against `a_service()` from `control_plane._testutils.deployables`, the first `Service` member, so they pass with whichever services the product declares. |
| `control-plane/tests/fixtures/documents/note.json` | The golden stored-document shape of a note. Replace it with the first real aggregate's shape; the test that asserts it lives with the service that owns the aggregate (section 6 of the language companion). |
| `control-plane/tests/fixtures/documents/{audit_event,command,event,outbound_message,task}.json` | The golden documents of the sample's `SummarizeNote` command and `NoteCreated` event, which the backend kernel's golden-document test produces and compares (section 4 of the language companion). Rebuild them from the new service's payloads in the same commit as that test. |

Section 4 of `docs/remove-sample.language.md`: the notes value objects, events and commands in the
backend's kernel, and the kernel tests that use `notes` as the service under test. Section 4 of
`docs/remove-sample.provider.md`: the provider tests that do.

## 5. Repository tooling

| File | What |
| --- | --- |
| `pyproject.toml` (root) | Nothing: the ruff `src` globs are generic. The type-checker environment for `services/notes` is section 5 of `docs/remove-sample.language.md`. |
| `packages/acme-api/openapi.json`, `packages/acme-api/src/api.d.ts`, `packages/acme-tools/manifest.json` | Regenerate with `m compile-api` once the service is gone and commit the three; `m check-api-contract` fails until they match. The manifest loses the notes tools; with no other tool route it lists none, and the MCP server offers nothing until one is declared. |

## 6. Delete the service

Section 6 of `docs/remove-sample.language.md`: the package, the example backfill, and the
environments to recreate. Then every check, which must pass with nothing skipped:

```
m init
m run-code-formatting
m compile-api
m run-checks
m check-api-contract
m test-control-plane
m test-admin
m run-tests-backend
```

## 7. Environments

Applying `m terraform-services` on a feature environment removes the notes pools, their schedulers,
their command queues, their change-feed triggers, and their event subscriptions. Removing the service
removes its pools outright, so no route survives it. Two things it leaves behind:

- The notes document collections or tables, since they are namespaced by name rather than
  declared. Delete them by hand if the environment is kept; section 7 of the provider companion
  names them.
- Notes images in the branch's container registry and its build cache.

Production is the same, through the deployment workflow, on the merge that removes the entry.

## 8. Guidance that names notes

The rules under `.agents/rules/` and the review skill's standards use `Note` in their examples.
They are illustrative and stay valid. The `build-feature`, `web-frontend`, `mobile-frontend`,
`walk-paths` and `verify` skills (and their `LANGUAGE.md`), and the cloud's
`deploy-branch` skill, name `notes` as the scaffold's reference service; update them to name the
service that replaced it, then run `m sync-agent-parity` and `m check-agent-parity`.
