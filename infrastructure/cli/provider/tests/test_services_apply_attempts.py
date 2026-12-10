from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]


def services_apply_attempts(text: str) -> list[str]:
    return re.findall(r"run-terraform -f services -o apply -a (\d+)", text)


def test_every_services_apply_retries_what_google_cloud_has_not_propagated_yet() -> None:
    targets = (ROOT / "infrastructure/cli/provider/targets.mk").read_text()
    create = (ROOT / "infrastructure/cli/provider/deployment/create-feature-environment").read_text()

    assert services_apply_attempts(targets) == ["3"]
    assert services_apply_attempts(create) == ["3"]
