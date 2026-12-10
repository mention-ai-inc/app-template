# Remove the sample: the Python backend

Sections 4 to 6 of `docs/remove-sample.md`, for a backend written in Python. The section numbers
match that file.

The library's and the backfills' own tests need no sample: a test that needs some service takes
`a_service()` from `control_plane._testutils.deployables`, and the backfill registry and CLI tests
run against `backfills/tests/stub_migrations/`. Only the files below name `notes`.

## 4. Shared kernel

| File | What |
| --- | --- |
| `library/library/domain/value_objects/notes.py`, `library/library/domain/events/notes.py`, `library/library/domain/commands/notes.py` | `git rm` the three. |
| `library/tests/domain/events/test_notes.py` | `git rm`. |
| `library/tests/test_golden_documents.py` | Nothing, unless section 4 of `docs/remove-sample.md` renames the payloads in `command.json`, `event.json`, `task.json`, `audit_event.json` and `outbound_message.json`. The test builds those documents from its own stand-in payloads, `SummarizeNote` and `NoteCreated` with a `note_id`, and from `a_service()`; once the fixtures name `<new>` as the service it passes as it is. If the fixtures' payloads change too, rename the stand-ins, their fields, `NOTE_ID` and the audit `resource_type` to match. |

## 5. Repository tooling

| File | What |
| --- | --- |
| `infrastructure/cli/language/pyright.json` | Delete the `{ "root": "services/notes", ... }` line from `executionEnvironments`. |

## 6. Delete the service

```
git rm -r services/notes
git rm backfills/backfills/migrations/20260911_note_word_count.py backfills/tests/test_note_word_count.py
rm -rf services/notes
```

The second line removes the example backfill. Write the product's first real backfill following its
shape before you remove it, if you want the example to copy from; `backfills/tests/` passes with no
migration at all, and `backfill list` then prints `No backfills found.` The last line removes the
ignored `.venv` and caches `git rm` leaves behind.

Then recreate the environments and continue with `docs/remove-sample.md` section 6, starting from
`m init`.
