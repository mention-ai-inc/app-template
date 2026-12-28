from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_every_action_is_pinned_to_a_commit() -> None:
    for workflow in (ROOT / ".github/workflows").glob("*.yaml"):
        for action in re.findall(r"uses: (.+)", workflow.read_text()):
            assert action.startswith("./") or re.fullmatch(r"\S+@[0-9a-f]{40} # v\S+", action), (workflow.name, action)
