---
paths:
  - "apps/**"
  - "backfills/**"
  - "control-plane/**"
  - "internal/**"
  - "library/**"
  - "services/**"
---

## Keep the product docs in step with the code

The product docs under `docs/product/` say what the product does and why: the overview, the PRDs in `prds/`, the glossary, the design brief, and the defects list. They drift the moment code behaves differently from what they assert. Updating them is part of the change, in the same commit, never a follow-up.

### What to update

- **PRDs** (`docs/product/prds/`): any rule, limit, flow, event, command, or tool the change adds, removes, or alters. When the code is right and the PRD was wrong, correct the PRD; when the PRD is right, fix the code. Never leave them disagreeing. Run `m sync-prd-links`, then `m check-prd-links` (`prd-structure`).
- **Glossary** (`docs/product/glossary.md`): a new or refined domain term, as the `glossary` rule says.
- **Handoff** (`docs/product/prds/README.md`): what was built or found, and what is owed, when the change continues product work across conversations.
- **Defects** (`docs/product/defects.md`): a bug the change fixes comes off the list; a bug it finds and leaves goes on.
- **Design brief** (`docs/product/design.md`): a design decision the change makes or reverses.

A change that alters none of these (a pure refactor, a test, a fix that restores documented behaviour) needs no doc change. Say so in the commit message.

### How to check

Before finishing, grep `docs/product` for the names, values, and behaviours the change touches, and read the flow of each PRD that leads the changed code.

### Review checklist

- Does the change make any product doc assert something the code no longer does?
- Does a new event, command, tool, limit, or term appear in the PRD that owns it and in the glossary?
