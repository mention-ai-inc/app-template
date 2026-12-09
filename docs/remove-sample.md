# Remove the sample

The scaffold's business logic is one sample service, `notes`, and it is wired into every layer so
that the whole pipeline is exercised on the first deploy. Remove it only after the first real
service is deployed end to end, so the repository is never without a working reference and the
`build-feature` skill always has a service to read. Do it in one branch.

Sections 4 and 6 are written per backend language. The language branch supplies
`docs/remove-sample.language.md` with the same section numbers, and a generated product always has
it; this file names only what is the same for every language.

Two things below are decisions, not deletions. Decide them first.

- **The membership-role cache key.** The kernel namespaces the organization membership cache under
  `Service.NOTES` (the file is named in `docs/remove-sample.language.md`). Point it at the service
  that owns users, or at whichever service every deployment includes.
- **The seed helpers.** `internal/admin/admin/seed/clients.py` and `internal/admin/admin/seed/auth.py` call the notes
  REST server as the seeded service. Point them at the new service's REST server.

Find every remaining reference as you go:

```
git grep -n -i -E "notes?_service|services/notes|\bnotes?\b|NoteID|NoteCreated|NoteSummarized|SummarizeNote|Service\.NOTES" -- ':!pnpm-lock.yaml' ':!*/uv.lock' ':!docs/' ':!.agents' ':!.claude' ':!.cursor'
```

## 1. Surfaces

| File | What |
| --- | --- |
| `apps/mobile/app/(member)/notes.tsx` | Delete. Remove the tab from `(member)/_layout.tsx` and change the redirect in `app/index.tsx`. |
| `apps/web/src/routes/notes.tsx`, `apps/web/src/pages/notes/` | Delete. Change the redirect in `routes/index.tsx`. `routeTree.gen.ts` regenerates on the next build. |
| `apps/web/e2e/notes.spec.ts` | Delete: it holds walk path `W-001`, the notes path, and the id is never reused. Remove the `notes` helper from `e2e/support/walk.ts`, and the notes examples from `apps/web/README.md` and the `walk-paths` skill. The first real path takes the next free id. |
| `apps/mcp/src/notes.test.ts` | Delete: it drives the notes tools of the committed manifest, which loses them when it is regenerated (section 5). The rest of `apps/mcp/` stays: it offers whatever `packages/acme-tools/manifest.json` lists, `manifest.test.ts` checks any manifest, empty included, and the notes in `manifest.fixture.ts` read no route. |
| `packages/acme-api-client/src/queries/notes.ts`, `hooks/use-notes.ts` | Delete. Remove the exports from `index.ts` and the `notes` entry from `queries/keys.ts`. |

## 2. Admin

| File | What |
| --- | --- |
| `internal/admin/admin/seed/phases/notes.py` | Delete. Remove the phase from `seed/runner.py` and fix the docstrings in `seed/commands.py` and `cli.py`. |
| `internal/admin/tests/server/test_jobs.py` | Uses a notes job name as a fixture string. Rename. |
| `backfills/` | The example backfill is the note word count; section 6 of `docs/remove-sample.language.md` names its files. Write the first real backfill following its shape before removing it. |

Admin depends on `control-plane` alone, so no dependency manifest or image recipe names the
service.

## 3. Infrastructure and workflow

| File | What |
| --- | --- |
| `infrastructure/terraform/configurations/services/terraform.tfvars` | Remove the `notes` entry from `services`. The `topics` block stays. |
| `.github/workflows/deployment.yaml` | Nothing: the deployment plan lists the services, the directories under `services/` holding a file git tracks or would track, so `notes` leaves it with its files; an ignored `.venv` or build output left in `services/notes` does not keep it. |

## 4. Shared kernel

| File | What |
| --- | --- |
| `control-plane/control_plane/domain/value_objects/common.py` | Remove `NOTES` from the `Service` enum, which then holds the real services. `App` holds the backend apps, if any (`docs/add-app.md`). |
| `control-plane/control_plane/infrastructure/persistence/storage.py` | Remove the notes entry from `SERVICE_BUCKETS`. |
| `control-plane/tests/fixtures/documents/note.json` | The golden stored-document shape of a note. Replace it with the first real aggregate's shape; the test that asserts it lives with the service that owns the aggregate (section 6 of `docs/remove-sample.language.md`). |
| `control-plane/tests/fixtures/documents/{audit_event,command,event,outbound_message,task}.json` | The other golden documents name the sample: `command.json` and `task.json` carry `notes` as `handled_by` (and the task as its invoking service), and the rest carry a note's ids and payloads. Once `NOTES` leaves the `Service` enum a kernel cannot parse a `notes` handler, so change them to the real service in the same commit, with every kernel's golden-document test. |

Section 4 of `docs/remove-sample.language.md`: the notes value objects, events and commands in the
backend's kernel, and the kernel tests that use `notes` as the service under test.

## 5. Repository tooling

| File | What |
| --- | --- |
| `pyproject.toml` (root) | Nothing: the ruff `src` globs are generic. The type-checker environment for `services/notes` is section 5 of `docs/remove-sample.language.md`. |
| `packages/acme-api/openapi.json`, `packages/acme-api/src/api.d.ts`, `packages/acme-tools/manifest.json` | Regenerate with `m compile-api` once the service is gone and commit the three; `m check-api-contract` fails until they match. The manifest loses the notes tools; with no other tool route it lists none, and the MCP server offers nothing until one is declared. |
| `README.md` | Rewrite the "What is here" paragraph. |

## 6. Delete the service

Section 6 of `docs/remove-sample.language.md`: the package, the example backfill, and the
environments to recreate. Then:

```
m init
m run-code-formatting
m compile-api
m run-checks
```

## 7. Environments

Applying `m terraform-services` on a feature environment removes the notes pools, their schedulers,
their command queues, their change-feed triggers, and their event subscriptions. Removing the service
removes its pools outright, so no route survives it. Two things it leaves behind:

- Document collections prefixed `{env}notes_`, since collections are namespaced by name rather than
  declared. Delete them by hand if the environment is kept.
- Notes images in the branch's container registry and its build cache.

Production is the same, through the deployment workflow, on the merge that removes the entry.

## 8. Guidance that mentions notes

The rules under `.agents/rules/` and the review skill's standards use `Note` in their examples.
They are illustrative and stay valid. The `deployment-plan` rule and the `build-feature` skill (and
its `LANGUAGE.md`) name `notes` as the scaffold's reference service; update them to name the
service that replaced it, then run `m sync-agent-parity` and `m check-agent-parity`.
