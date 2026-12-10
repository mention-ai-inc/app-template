import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from control_plane._testutils.deployables import deployables

REPOSITORY = Path(__file__).resolve().parents[4]
HOOK = "infrastructure/cli/provider/declared-deployables"
SERVICES_VARIABLES = "infrastructure/terraform/configurations/services/terraform.tfvars"


def product(tmp_path: Path, variables: str, /) -> Path:
    (tmp_path / HOOK).parent.mkdir(parents=True)
    shutil.copy2(REPOSITORY / HOOK, tmp_path / HOOK)
    (tmp_path / SERVICES_VARIABLES).parent.mkdir(parents=True)
    (tmp_path / SERVICES_VARIABLES).write_text(variables)
    return tmp_path


def run(root: Path, /) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(root / HOOK)],
        cwd=root,
        env={"PATH": str(Path(sys.executable).parent) + ":/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_committed_configuration_declares_every_deployable_the_kernel_names() -> None:
    result = subprocess.run([str(REPOSITORY / HOOK)], cwd=REPOSITORY, capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == sorted(deployable.value for deployable in deployables())


def test_services_and_apps_are_printed_one_per_line_without_their_components(tmp_path: Path) -> None:
    root = product(
        tmp_path,
        """
subscription_id = "00000000-0000-0000-0000-000000000000"
services = {
  ledger = {
    executor_pools = { standard = { timeout_seconds = 120 } }
    executors      = { post_entry = { pool = "standard" } }
    listeners = {
      on_entry = {
        subscriptions = [{ event_name = "EntryPosted", source_service_name = "ledger", topic_name = "domain_events" }]
      }
    }
    servers  = { rest = {} }
    triggers = { publish_event = { document_type = "events" } }
  }
  "billing" = {}
}

apps = {
  channels = {
    servers = { rest = {} }
  }
}

topics = {
  domain_events = { name = "domain_events" }
}
""",
    )

    result = run(root)

    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["billing", "channels", "ledger"]


def test_comments_and_strings_that_look_like_entries_are_not_names(tmp_path: Path) -> None:
    root = product(
        tmp_path,
        """
# services = { ghost = {} }
services = {
  // retired = {}
  /* old = {} */
  ledger = { note = "fake = { x = 1 }" }
}
""",
    )

    assert run(root).stdout.split() == ["ledger"]


def test_no_apps_map_declares_services_alone(tmp_path: Path) -> None:
    assert run(product(tmp_path, "services = {\n  ledger = {}\n}\n")).stdout.split() == ["ledger"]


@pytest.mark.parametrize("variables", ["apps = {}\n", "services = {\n  ledger = {\n"])
def test_a_configuration_it_cannot_read_fails_instead_of_declaring_nothing(tmp_path: Path, variables: str) -> None:
    result = run(product(tmp_path, variables))

    assert result.returncode != 0
    assert result.stdout == ""


def doctor_declaration_checks(root: Path, /) -> list[dict[str, str]]:
    result = subprocess.run(
        [
            "python3",
            "-c",
            "import json, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
            "from mention_template import setup; print(json.dumps(setup.deployment_declarations(Path(sys.argv[2]))))",
            str(REPOSITORY / "tools/mention-template/src"),
            str(root),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def test_main_s_doctor_reads_the_hook_s_output(tmp_path: Path) -> None:
    root = product(tmp_path, "services = {\n  ledger = {}\n}\napps = {\n  channels = {}\n}\n")
    (root / "services/ledger").mkdir(parents=True)
    (root / "services/ledger/README.md").write_text("ledger\n")
    (root / "apps/channels").mkdir(parents=True)
    (root / "apps/channels/pyproject.toml").write_text("[project]\n")
    subprocess.run(["git", "init", "--quiet", str(root)], check=True)

    assert [check["status"] for check in doctor_declaration_checks(root)] == ["pass"]

    (root / "services/billing").mkdir()
    (root / "services/billing/README.md").write_text("billing\n")

    [check] = doctor_declaration_checks(root)
    assert check["status"] == "blocked"
    assert "not declared for deployment: billing" in check["detail"]
