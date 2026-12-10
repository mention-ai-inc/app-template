import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
OPERATIONS = ROOT / "infrastructure/terraform/configurations/operations"


def _operations() -> str:
    return "".join(path.read_text() for path in sorted(OPERATIONS.glob("*.tf")))


def test_the_first_apply_adopts_the_terraform_role_bootstrap_creates_by_hand() -> None:
    configuration = _operations()

    assert re.search(r'module "terraform-role" \{[^}]*role_name\s*=\s*"terraform"', configuration)
    assert re.search(
        r'import \{\s*to\s*=\s*module\.terraform-role\.aws_iam_role\.role\s*id\s*=\s*"terraform"\s*\}', configuration
    )


def test_only_production_subscribes_the_engineer_to_its_alarms() -> None:
    monitoring = (ROOT / "infrastructure/terraform/configurations/services/monitoring.tf").read_text()

    assert re.search(
        r'resource "aws_sns_topic_subscription" "alarms-email" \{\s*count\s*=\s*local\.is_production \? 1 : 0',
        monitoring,
    )
