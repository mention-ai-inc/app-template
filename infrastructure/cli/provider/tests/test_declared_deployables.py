from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from infrastructure.cli.provider.helpers.declared_deployables import (
    SERVICES_CONFIGURATION,
    MalformedConfiguration,
    declared_deployables,
)

ROOT = Path(__file__).resolve().parents[4]
HOOK = "infrastructure/cli/provider/declared-deployables"
HELPER = "infrastructure/cli/provider/helpers/declared_deployables.py"
CONFIGURATION = """
# base
github_repo = "example/product"
python_warnings = "ignore::DeprecationWarning:authlib\\\\._joserfc_helpers"

services = {
  billing = {
    executor_pools = {
      standard = { timeout_seconds = 120 },
    },
    listeners = {
      charge = {
        subscriptions = [
          { event_name = "Charged", source_service_name = "billing", topic_name = "domain_events" }
        ]
      },
    },
    jobs = {
      sweep = { schedule = "0 3 * * *" },
    },
    servers = { rest = {} },
  }
  "ledger-two" = {
    servers = { rest = {} },
  }
}

apps = {
  courier = {
    pools = { listeners = {} },
  }
}

topics = {
  domain_events = { name = "domain_events" }
}
"""


def test_the_names_are_the_keys_of_the_services_and_apps_maps() -> None:
    assert declared_deployables(CONFIGURATION) == ["billing", "courier", "ledger-two"]


def test_an_empty_apps_map_declares_only_services() -> None:
    assert declared_deployables('services = {\n  billing = {}\n}\napps = {}\n') == ["billing"]


def test_comments_and_strings_never_declare_a_name() -> None:
    text = 'services = {\n  # ghost = {}\n  billing = { label = "phantom = {" }\n  /* spectre = {} */\n}\n'

    assert declared_deployables(text) == ["billing"]


@pytest.mark.parametrize(
    "text",
    [
        "topics = {}\n",
        "services = {\n  billing = {\n",
        "services = { billing = {} }\napps = { billing = {} }\n",
    ],
)
def test_a_configuration_it_cannot_read_is_an_error(text: str) -> None:
    with pytest.raises(MalformedConfiguration):
        declared_deployables(text)


def _product(tmp_path: Path, configuration: str) -> Path:
    for relative in (HOOK, HELPER):
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)
    (tmp_path / SERVICES_CONFIGURATION).parent.mkdir(parents=True)
    (tmp_path / SERVICES_CONFIGURATION).write_text(configuration)
    return tmp_path


def test_the_hook_prints_one_name_per_line_from_any_directory(tmp_path: Path) -> None:
    product = _product(tmp_path / "product", CONFIGURATION)

    result = subprocess.run(
        [str(product / HOOK)], cwd=tmp_path, capture_output=True, text=True, check=True, timeout=30
    )

    assert result.stdout == "billing\ncourier\nledger-two\n"


def test_the_hook_fails_on_a_configuration_it_cannot_read(tmp_path: Path) -> None:
    product = _product(tmp_path, "topics = {}\n")

    result = subprocess.run([str(product / HOOK)], cwd=product, capture_output=True, text=True, timeout=30)

    assert result.returncode
    assert "declares no services map" in result.stderr


def test_the_committed_configuration_is_readable() -> None:
    result = subprocess.run([str(ROOT / HOOK)], cwd=ROOT, capture_output=True, text=True, check=True, timeout=30)

    assert result.stdout.split() == declared_deployables((ROOT / SERVICES_CONFIGURATION).read_text())
