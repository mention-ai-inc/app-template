from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
CONFIGURATION = "infrastructure/terraform/configurations/operations"
DEPLOYMENT = "infrastructure/cli/provider/deployment"
FAKE_TERRAFORM = '#!/bin/bash\necho "terraform $*" >> "$TERRAFORM_CALLS"\n'


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repository = tmp_path / "repository"
    for script in ("destroy-operations", "run-terraform"):
        destination = repository / DEPLOYMENT / script
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / DEPLOYMENT / script, destination)
    (repository / CONFIGURATION).mkdir(parents=True)
    (repository / CONFIGURATION / "secrets.tf").write_text(
        (ROOT / CONFIGURATION / "secrets.tf").read_text().replace("prevent_destroy = true", "prevent_destroy = false")
    )
    subprocess.run(["git", "init", "--quiet"], cwd=repository, check=True)
    fakes = tmp_path / "bin"
    fakes.mkdir()
    terraform = fakes / "terraform"
    terraform.write_text(FAKE_TERRAFORM)
    terraform.chmod(0o755)
    return repository


def run(repository: Path, *command: str, **environment: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(repository / DEPLOYMENT / command[0]), *command[1:]],
        cwd=repository,
        env={
            **{key: value for key, value in os.environ.items() if key != "CONFIRM_DESTROY_OPERATIONS"},
            "PATH": f"{repository.parent / 'bin'}:{os.environ['PATH']}",
            "TERRAFORM_CALLS": str(repository.parent / "terraform-calls"),
            "OPERATIONS_PROJECT_ID": "example-operations",
            **environment,
        },
        capture_output=True,
        text=True,
        timeout=30,
    )


def terraform_calls(repository: Path) -> list[str]:
    path = repository.parent / "terraform-calls"
    return path.read_text().splitlines() if path.exists() else []


def test_the_destroy_plan_is_a_plan(repository: Path) -> None:
    result = run(repository, "run-terraform", "-f", "operations", "-o", "plan-destroy")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "terraform plan -destroy" in terraform_calls(repository)
    assert not any("auto-approve" in call for call in terraform_calls(repository))


def test_destroying_operations_needs_the_operations_project_id_typed(repository: Path) -> None:
    result = run(repository, "destroy-operations", CONFIRM_DESTROY_OPERATIONS="example-production")

    assert result.returncode == 1
    assert "CONFIRM_DESTROY_OPERATIONS=example-operations m destroy-operations" in result.stderr
    assert terraform_calls(repository) == []


def test_destroying_operations_stops_while_secrets_prevent_it(repository: Path) -> None:
    secrets = repository / CONFIGURATION / "secrets.tf"
    secrets.write_text(secrets.read_text().replace("prevent_destroy = false", "prevent_destroy = true"))

    result = run(repository, "destroy-operations", CONFIRM_DESTROY_OPERATIONS="example-operations")

    assert result.returncode == 1
    assert "prevent_destroy" in result.stderr
    assert terraform_calls(repository) == []


def test_destroying_operations_lets_the_projects_go_then_destroys(repository: Path) -> None:
    result = run(repository, "destroy-operations", CONFIRM_DESTROY_OPERATIONS="example-operations")

    assert result.returncode == 0, result.stdout + result.stderr
    calls = terraform_calls(repository)
    allow = next(index for index, call in enumerate(calls) if call.startswith("terraform apply"))
    assert "-var=project_deletion_policy=DELETE" in calls[allow]
    assert "-target=module.production-project -target=module.feature-project" in calls[allow]
    assert calls[-1] == "terraform destroy -auto-approve -var=project_deletion_policy=DELETE"
