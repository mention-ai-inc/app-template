from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[4]
CHOSEN_BY_THE_TEST = {
    "CI",
    "FEATURE_ENVIRONMENT",
    "RESOLVED_ENVIRONMENT",
    "SETTINGS_ENVIRONMENT",
    "SETTINGS_NAMES",
    "VITE_FEATURE_ENVIRONMENT",
    "MAKEFLAGS",
    "MAKELEVEL",
    "MFLAGS",
}
INHERITED = {name: value for name, value in os.environ.items() if name not in CHOSEN_BY_THE_TEST}
ENVIRONMENT_TARGETS = (
    "terraform-services",
    "terraform-mcp",
    "terraform-admin",
    "terraform-plan-services",
    "terraform-plan-web",
)
UNNAMED_BRANCHES = ("main", "claude/fix-notes-x7k2p")


def _configured(name: str, /) -> str:
    targets = (ROOT / "infrastructure/cli/provider/targets.mk").read_text()
    return re.findall(rf"^export {name} := (\S+)$", targets, flags=re.MULTILINE)[0]


class Repository:
    def __init__(self, directory: Path, /) -> None:
        self.root = directory / "repository"
        self.bin = directory / "bin"
        self.calls = directory / "calls"
        self.bin.mkdir()
        shutil.copytree(ROOT / "infrastructure/cli", self.root / "infrastructure/cli")
        (self.root / ".agents").mkdir()
        for folder in ("operations", "services", "web", "mcp", "admin"):
            (self.root / f"infrastructure/terraform/configurations/{folder}/.terraform").mkdir(parents=True)
        (self.root / "infrastructure/cli/_helpers/load-project-settings").write_text(
            "export PROJECT_ENABLE_WEB=true PROJECT_ENABLE_MCP=true PROJECT_ENABLE_ADMIN=true\n"
        )
        subprocess.run(["git", "init", "--quiet", "--initial-branch=main"], cwd=self.root, check=True)
        for tool in ("terraform", "az", "docker"):
            self.fake(tool, "exit 0")

    def fake(self, tool: str, body: str, /) -> None:
        executable = self.bin / tool
        executable.write_text(f'#!/bin/bash\necho "{tool} $*" >> "{self.calls}"\n{body}\n')
        executable.chmod(0o755)

    def on(self, branch: str, /) -> Repository:
        subprocess.run(
            [
                "git",
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@example.com",
                "commit",
                "--quiet",
                "--allow-empty",
                "-m",
                "x",
            ],
            cwd=self.root,
            check=True,
        )
        subprocess.run(["git", "checkout", "--quiet", "-B", branch], cwd=self.root, check=True)
        return self

    def shell(self, script: str, /, **environment: str) -> subprocess.CompletedProcess[str]:
        commands = self.root / "infrastructure/cli/_bin"
        return subprocess.run(
            ["bash", "-c", script],
            cwd=self.root,
            env={**INHERITED, "PATH": f"{self.bin}:{commands}:{os.environ['PATH']}", **environment},
            capture_output=True,
            text=True,
            timeout=60,
        )

    def recorded(self) -> list[str]:
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def workspaces(self) -> list[str]:
        prefix = "terraform workspace select "
        return [call.removeprefix(prefix) for call in self.recorded() if call.startswith(prefix)]


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    return Repository(tmp_path)


@pytest.mark.parametrize("branch", UNNAMED_BRANCHES)
@pytest.mark.parametrize("target", ENVIRONMENT_TARGETS)
def test_terraform_without_an_environment_stops_before_any_cloud_command(
    repository: Repository, target: str, branch: str
) -> None:
    result = repository.on(branch).shell(f"m {target}")

    assert result.returncode != 0
    assert "FEATURE_ENVIRONMENT=production m ..." in result.stderr
    assert repository.recorded() == []


@pytest.mark.parametrize("value", ["", "main", "default"])
def test_no_other_value_means_production(repository: Repository, value: str) -> None:
    result = repository.on("main").shell("m terraform-services", FEATURE_ENVIRONMENT=value)

    assert result.returncode != 0
    assert repository.recorded() == []


@pytest.mark.parametrize("branch", UNNAMED_BRANCHES)
def test_a_resolved_environment_left_in_a_shell_does_not_choose_production(repository: Repository, branch: str) -> None:
    for target in ENVIRONMENT_TARGETS:
        result = repository.on(branch).shell(f"m {target}", RESOLVED_ENVIRONMENT="production")
        assert result.returncode != 0, target

    assert repository.recorded() == []


def test_the_branch_wins_over_a_resolved_environment_left_in_a_shell(repository: Repository) -> None:
    result = repository.on("issue-12").shell("m terraform-services", RESOLVED_ENVIRONMENT="production")

    assert result.returncode == 0, result.stdout + result.stderr
    assert repository.workspaces() == ["-or-create issue12"]


@pytest.mark.parametrize("target", ENVIRONMENT_TARGETS)
def test_production_named_outright_selects_the_default_workspace(repository: Repository, target: str) -> None:
    result = repository.on("issue-12").shell(f"m {target}", FEATURE_ENVIRONMENT="production")

    assert result.returncode == 0, result.stdout + result.stderr
    assert repository.workspaces() == ["default"]


@pytest.mark.parametrize("environment", [{}, {"FEATURE_ENVIRONMENT": "production"}, {"FEATURE_ENVIRONMENT": "demo"}])
@pytest.mark.parametrize("target", ["terraform-plan-operations", "terraform-operations"])
def test_operations_is_shared_and_needs_no_environment(
    repository: Repository, target: str, environment: dict[str, str]
) -> None:
    result = repository.on("main").shell(f"m {target}", **environment)

    assert result.returncode == 0, result.stdout + result.stderr
    assert repository.workspaces() == ["default"]


def _workflow_environment(target: str, /) -> dict[str, str]:
    workflow: Any = yaml.safe_load((ROOT / ".github/workflows/deployment.yaml").read_text())
    assert workflow["jobs"]["deploy"]["env"]["FEATURE_ENVIRONMENT"] == "${{ needs.plan.outputs.target }}"
    return {"FEATURE_ENVIRONMENT": target, "CI": "true"}


@pytest.mark.parametrize(("target", "workspace"), [("production", "default"), ("demo", "-or-create demo")])
def test_the_deployment_workflow_reaches_the_environment_it_planned(
    repository: Repository, target: str, workspace: str
) -> None:
    commands = "m terraform-services && m terraform-mcp && m terraform-admin && m deploy-web"

    result = repository.on("main").shell(commands, **_workflow_environment(target))

    assert result.returncode == 0, result.stdout + result.stderr
    assert repository.workspaces() == [workspace] * 4


def test_the_deployment_workflow_reaches_nothing_without_a_plan(repository: Repository) -> None:
    result = repository.on("main").shell("m terraform-services || m deploy-web", **_workflow_environment(""))

    assert result.returncode != 0
    assert repository.recorded() == []


@pytest.mark.parametrize("target", ["deploy-web", "deploy-mcp", "deploy-notes", "deploy-changes", "deploy-admin"])
def test_production_is_never_deployed_outside_ci(repository: Repository, target: str) -> None:
    result = repository.on("main").shell(f"m {target}", FEATURE_ENVIRONMENT="production")

    assert result.returncode != 0
    assert "Cannot deploy to production environment from local" in result.stdout
    assert repository.workspaces() == []
    assert not [call for call in repository.recorded() if " update" in call or call.startswith("docker ")]


PRODUCTION_OUTPUT = '{"FEATURE_ENVIRONMENT": "", "STORE": "production-store"}'
DEMO_OUTPUT = '{"FEATURE_ENVIRONMENT": "demo", "STORE": "demo-store"}'
PRODUCTION_ADMIN_OUTPUT = '{"ADMIN_JOBS": "production-jobs"}'
PUBLISHED = f"""case "$1 $2:$TF_WORKSPACE:$(basename "$PWD")" in
    "workspace list:"*) echo "  demo" ;;
    "output -json:default:admin") echo '{PRODUCTION_ADMIN_OUTPUT}' ;;
    "output -json:demo:admin") : ;;
    "output -json:default:"*) echo '{PRODUCTION_OUTPUT}' ;;
    "output -json:demo:"*) echo '{DEMO_OUTPUT}' ;;
esac
"""


@pytest.fixture
def settings(repository: Repository) -> Repository:
    repository.fake("terraform", PUBLISHED)
    return repository


PRODUCTION_SETTINGS = 'eval "$(FEATURE_ENVIRONMENT=production m environment-settings)"'


def test_production_settings_are_printed_without_choosing_production(settings: Repository) -> None:
    result = settings.on("main").shell("m environment-settings", FEATURE_ENVIRONMENT="production")

    assert result.returncode == 0, result.stderr
    assert "export STORE='production-store'" in result.stdout.splitlines()
    assert "RESOLVED_ENVIRONMENT" not in result.stdout
    assert "FEATURE_ENVIRONMENT=production" not in result.stdout


@pytest.mark.parametrize("branch", ["main", "claude/fix-notes-x7k2p", "issue-12"])
def test_a_shell_holding_production_settings_refuses_a_command_that_names_nothing(
    settings: Repository, branch: str
) -> None:
    result = settings.on(branch).shell(f"{PRODUCTION_SETTINGS} && m terraform-services")

    assert result.returncode != 0
    assert settings.workspaces() == []


def test_a_shell_holding_production_settings_refuses_another_environment(settings: Repository) -> None:
    result = settings.on("main").shell(f"{PRODUCTION_SETTINGS} && FEATURE_ENVIRONMENT=demo m terraform-services")

    assert result.returncode != 0
    assert "holds the settings of 'production'" in result.stderr
    assert settings.workspaces() == []


def test_a_shell_holding_production_settings_serves_production_when_it_is_named(settings: Repository) -> None:
    result = settings.on("main").shell(
        f"{PRODUCTION_SETTINGS} && FEATURE_ENVIRONMENT=production m terraform-plan-services"
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert settings.workspaces() == ["default"]


def test_a_shell_can_take_another_environments_settings(settings: Repository) -> None:
    result = settings.on("main").shell(
        f'{PRODUCTION_SETTINGS} && eval "$(FEATURE_ENVIRONMENT=demo m environment-settings)" && echo "store $STORE"'
        " && FEATURE_ENVIRONMENT=demo m terraform-plan-services"
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "store demo-store" in result.stdout
    assert settings.workspaces() == ["-or-create demo"]


def test_listing_feature_environments_needs_none(repository: Repository) -> None:
    repository.fake("az", 'case "$*" in "afd profile list"*) echo profile ;; "afd endpoint list"*) echo demo ;; esac')

    result = repository.on("main").shell("m list-feature-environments")

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.split() == ["demo"]
    assert all(f"--resource-group {_configured('FEATURE_RESOURCE_GROUP')}" in call for call in repository.recorded())


def test_destroying_operations_needs_no_environment(repository: Repository) -> None:
    result = repository.on("main").shell(
        'CONFIRM_DESTROY_OPERATIONS="$SUBSCRIPTION" m destroy-operations',
        SUBSCRIPTION="11111111-1111-1111-1111-111111111111",
        AZURE_SUBSCRIPTION_ID="11111111-1111-1111-1111-111111111111",
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "terraform destroy -auto-approve" in repository.recorded()


def test_taking_another_environments_settings_clears_the_ones_it_does_not_publish(settings: Repository) -> None:
    result = settings.on("main").shell(
        PRODUCTION_SETTINGS + ' && echo "before ${ADMIN_JOBS-unset}"'
        ' && eval "$(FEATURE_ENVIRONMENT=demo m environment-settings)" && echo "after ${ADMIN_JOBS-unset}"'
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "before production-jobs" in result.stdout
    assert "after unset" in result.stdout


def test_a_shell_holding_demo_settings_runs_an_unnamed_command_on_demo(settings: Repository) -> None:
    result = settings.on("main").shell(
        'eval "$(FEATURE_ENVIRONMENT=demo m environment-settings)" && m terraform-plan-services'
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert settings.workspaces() == ["-or-create demo"]
