from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
REPOSITORY_VARIABLES = (
    "terraform_service_account",
    "terraform_workload_identity_provider",
    "pull_request_service_account",
    "pull_request_workload_identity_provider",
)


def test_operations_outputs_print_what_the_repository_variables_take() -> None:
    declared = set(
        re.findall(
            r'^output "([^"]+)"',
            "".join(
                path.read_text() for path in (ROOT / "infrastructure/terraform/configurations/operations").glob("*.tf")
            ),
            re.MULTILINE,
        )
    )
    target = (ROOT / "infrastructure/cli/provider/onboarding.mk").read_text().split("operations-outputs:")[1]
    target = target.split("\n\n")[0]
    for name in REPOSITORY_VARIABLES:
        assert name in declared
        assert f'"{name}"' in target
