import importlib.util
import os
import shutil
import subprocess
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[4]
HOOK = ROOT / "infrastructure" / "cli" / "provider" / "declared-deployables"
HELPER = ROOT / "infrastructure" / "cli" / "provider" / "helpers" / "declared_deployables.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("declared_deployables", HELPER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


declared = _load()


class TestReadingTheDeclarations:
    def test_it_names_every_service_and_app_once_in_order(self) -> None:
        text = """
preferred_region = "us-east-1"

apps = {
  relay = {
    servers = { rest = {} }
  }
}

services = {
  orders = {
    executor_pools = {
      standard = { timeout_seconds = 120 },
    },
    executors = {
      ship_order = { pool = "standard" },
    },
    listeners = {
      record = {
        subscriptions = [
          { event_name = "Placed", source_service_name = "orders", topic_name = "domain_events" }
        ]
      },
    },
  }
  "billing" = {
    jobs = { close_period = { schedule = "cron(0 3 * * ? *)" } }
  }
}
"""

        assert declared.declared_deployables(text) == ["billing", "orders", "relay"]

    def test_it_ignores_comments_strings_and_maps_of_the_same_name_inside_others(self) -> None:
        text = """
# services = { commented = {} }
topics = {
  services = { name = "services = { quoted = {} }" }
}
/* apps = { blocked = {} } */
services = {
  // ignored = {}
  orders = {}
}
"""

        assert declared.declared_deployables(text) == ["orders"]

    def test_an_empty_or_absent_apps_map_declares_no_app(self) -> None:
        assert declared.declared_deployables("services = { orders = {} }\napps = {}\n") == ["orders"]
        assert declared.declared_deployables("services = { orders = {} }\n") == ["orders"]

    def test_it_refuses_a_configuration_without_services(self) -> None:
        with pytest.raises(ValueError, match="services"):
            declared.declared_deployables("apps = { relay = {} }\n")

    def test_it_refuses_a_name_that_is_both_a_service_and_an_app(self) -> None:
        with pytest.raises(ValueError, match="orders"):
            declared.declared_deployables("services = { orders = {} }\napps = { orders = {} }\n")

    def test_it_refuses_an_unclosed_map(self) -> None:
        with pytest.raises(ValueError):
            declared.declared_deployables("services = {\n  orders = {\n}\n")

    def test_it_refuses_a_services_value_that_is_not_a_map(self) -> None:
        with pytest.raises(ValueError):
            declared.declared_deployables('services = ["orders"]\n')


class TestTheHook:
    def test_it_prints_the_committed_declarations_one_per_line_without_terraform_or_a_cloud(self) -> None:
        python = shutil.which("python3")
        assert python is not None
        path = os.pathsep.join([str(Path(python).parent), "/usr/bin", "/bin"])

        result = subprocess.run(
            [str(HOOK)],
            cwd=ROOT / "infrastructure",
            env={"PATH": path, "HOME": os.environ.get("HOME", "/")},
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )

        expected = declared.declared_deployables((ROOT / declared.SERVICES_TFVARS).read_text())
        assert expected
        assert result.stdout.splitlines() == expected
        assert result.stdout.split() == expected

    def test_it_fails_when_the_declarations_cannot_be_read(self, tmp_path: Path) -> None:
        hook = tmp_path / "infrastructure" / "cli" / "provider" / "declared-deployables"
        helper = tmp_path / "infrastructure" / "cli" / "provider" / "helpers" / "declared_deployables.py"
        helper.parent.mkdir(parents=True)
        shutil.copy2(HOOK, hook)
        shutil.copy2(HELPER, helper)

        result = subprocess.run([str(hook)], cwd=tmp_path, capture_output=True, text=True, timeout=30)

        assert result.returncode != 0
        assert result.stdout == ""
