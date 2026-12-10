import json
import re
from pathlib import Path
from typing import Any

import pytest

REPOSITORY = Path(__file__).resolve().parents[4]
FIELDS: dict[str, dict[str, Any]] = {
    field["key"]: field
    for field in json.loads((REPOSITORY / "infrastructure/cli/provider/project.json").read_text())["fields"]
}
KEY_VAULT_NAME = re.compile(r"(?!.*--)[a-zA-Z][a-zA-Z0-9-]{1,22}[a-zA-Z0-9]")
SERVICE_BUS_NAMESPACE = re.compile(r"[a-zA-Z][a-zA-Z0-9-]{4,48}[a-zA-Z0-9]")
STORAGE_ACCOUNT_NAME = re.compile(r"[a-z0-9]{3,24}")
CONTAINER_REGISTRY_NAME = re.compile(r"[a-zA-Z0-9]{5,50}")


def longest(field: str, /) -> str:
    pattern = FIELDS[field]["pattern"]
    return next(
        candidate for length in range(64, 0, -1) if re.fullmatch(pattern, candidate := ("a" + "1" * length)[:length])
    )


def shortest(field: str, /) -> str:
    pattern = FIELDS[field]["pattern"]
    return next(
        candidate for length in range(1, 64) if re.fullmatch(pattern, candidate := ("a" + "1" * length)[:length])
    )


@pytest.mark.parametrize("field", sorted(FIELDS))
def test_every_placeholder_a_fresh_product_carries_passes_its_own_field_s_rule(field: str) -> None:
    for mapping in FIELDS[field]["mappings"]:
        assert re.fullmatch(FIELDS[field]["pattern"], mapping["placeholder"]), mapping["placeholder"]


@pytest.mark.parametrize("field", ["operations_name", "production_name", "feature_name"])
def test_every_name_the_rule_allows_makes_a_valid_key_vault(field: str) -> None:
    assert KEY_VAULT_NAME.fullmatch(f"{longest(field)}-kv")
    assert KEY_VAULT_NAME.fullmatch(f"{shortest(field)}-kv")
    assert not re.fullmatch(FIELDS[field]["pattern"], "ab--cd")
    assert not re.fullmatch(FIELDS[field]["pattern"], "abcdef-")


@pytest.mark.parametrize("field", ["production_name", "feature_name"])
def test_every_environment_name_the_rule_allows_makes_a_valid_service_bus_namespace(field: str) -> None:
    assert SERVICE_BUS_NAMESPACE.fullmatch(shortest(field))
    assert SERVICE_BUS_NAMESPACE.fullmatch(longest(field))


def test_every_operations_compact_name_the_rule_allows_makes_a_registry_and_a_state_account() -> None:
    for name in (shortest("operations_compact_name"), longest("operations_compact_name")):
        assert CONTAINER_REGISTRY_NAME.fullmatch(name)
        assert STORAGE_ACCOUNT_NAME.fullmatch(name)
        assert STORAGE_ACCOUNT_NAME.fullmatch(f"{name}tf")


@pytest.mark.parametrize("field", ["production_compact_name", "feature_compact_name"])
def test_every_environment_compact_name_the_rule_allows_makes_a_storage_account(field: str) -> None:
    assert STORAGE_ACCOUNT_NAME.fullmatch(shortest(field))
    assert STORAGE_ACCOUNT_NAME.fullmatch(longest(field))


CHECKS: dict[str, dict[str, Any]] = {
    check["name"]: check
    for check in json.loads((REPOSITORY / "infrastructure/cli/provider/project.json").read_text())["checks"]
}


def test_doctor_checks_the_subscription_az_defaults_to_because_the_targets_pass_none() -> None:
    check = CHECKS["azure-account"]

    assert "--subscription" not in check["command"]
    assert check["equals"] == "{subscription_id}"


def test_doctor_checks_the_state_by_reading_its_blobs_as_terraform_does() -> None:
    command = CHECKS["terraform-state"]["command"]

    assert command[:4] == ["az", "storage", "blob", "list"]
    assert command[command.index("--auth-mode") + 1] == "login"
