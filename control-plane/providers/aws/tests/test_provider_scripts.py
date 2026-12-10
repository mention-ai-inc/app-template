import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
DEPLOYMENT = "infrastructure/cli/provider/deployment"


class Repository:
    def __init__(self, root: Path, /) -> None:
        self.root = root
        self.bin = root.parent / "bin"
        self.calls = root.parent / "calls"

    def copy(self, *relatives: str) -> None:
        for relative in relatives:
            destination = self.root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / relative, destination)

    def fake(self, name: str, script: str, /) -> None:
        executable = self.bin / name
        executable.write_text(f'#!/bin/bash\necho "{name} $*" >> "{self.calls}"\n{script}')
        executable.chmod(0o755)

    def run(self, script: str, *arguments: str, **environment: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.root / script), *arguments],
            cwd=self.root,
            env={**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", **environment},
            capture_output=True,
            text=True,
            timeout=30,
        )

    def recorded(self) -> list[str]:
        return self.calls.read_text().splitlines() if self.calls.exists() else []


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    root = tmp_path / "repository"
    root.mkdir()
    (tmp_path / "bin").mkdir()
    subprocess.run(["git", "init", "--quiet"], cwd=root, check=True)
    return Repository(root)


class TestGithubSubjectPrefix:
    def test_it_prints_the_prefix_github_reports_for_the_repository(self, repository: Repository) -> None:
        repository.copy(f"{DEPLOYMENT}/github-subject-prefix")
        (repository.root / "project.json").write_text(json.dumps({"github_repository": "example-owner/example"}))
        repository.fake("gh", 'echo "repo:example-owner@1/example@2"\n')

        result = repository.run(f"{DEPLOYMENT}/github-subject-prefix")

        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "repo:example-owner@1/example@2"
        assert repository.recorded() == [
            "gh api repos/example-owner/example/actions/oidc/customization/sub --jq .sub_claim_prefix"
        ]

    def test_it_stops_before_asking_github_when_no_repository_is_configured(self, repository: Repository) -> None:
        repository.copy(f"{DEPLOYMENT}/github-subject-prefix")
        (repository.root / "project.json").write_text(json.dumps({"github_repository": ""}))
        repository.fake("gh", "")

        result = repository.run(f"{DEPLOYMENT}/github-subject-prefix")

        assert result.returncode == 1
        assert repository.recorded() == []


OPERATIONS_STATE = "\n".join(
    [
        "aws_iam_openid_connect_provider.github",
        "module.load-balancer-logs.aws_s3_bucket.bucket",
        "module.static-assets.aws_s3_bucket.bucket",
        "module.terraform-role.aws_iam_role.role",
        'module.terraform-role.aws_iam_role_policy_attachment.managed-policies["arn:aws:iam::aws:policy/AdministratorAccess"]',
    ]
)
FAKE_TERRAFORM = """if [ "$1 $2" = "state list" ]; then
    cat "$TERRAFORM_STATE"
fi
"""


@pytest.fixture
def operations(repository: Repository) -> Repository:
    repository.copy(f"{DEPLOYMENT}/destroy-operations", f"{DEPLOYMENT}/run-terraform")
    (repository.root / "infrastructure/terraform/configurations/operations").mkdir(parents=True)
    (repository.root.parent / "state").write_text(OPERATIONS_STATE)
    repository.fake("terraform", FAKE_TERRAFORM)
    return repository


def _destroy_operations(repository: Repository, *, confirmation: str) -> subprocess.CompletedProcess[str]:
    return repository.run(
        f"{DEPLOYMENT}/destroy-operations",
        OPERATIONS_ACCOUNT_ID="123456789012",
        CONFIRM_DESTROY_OPERATIONS=confirmation,
        TERRAFORM_STATE=str(repository.root.parent / "state"),
    )


class TestOperationsTeardown:
    def test_the_destroy_plan_is_only_a_plan(self, operations: Repository) -> None:
        result = operations.run(f"{DEPLOYMENT}/run-terraform", "-f", "operations", "-o", "plan-destroy")

        assert result.returncode == 0, result.stdout + result.stderr
        assert "terraform plan -destroy" in operations.recorded()
        assert not any("auto-approve" in call or "terraform destroy" in call for call in operations.recorded())

    def test_operations_is_never_destroyed_through_run_terraform(self, operations: Repository) -> None:
        result = operations.run(f"{DEPLOYMENT}/run-terraform", "-f", "operations", "-o", "destroy")

        assert result.returncode == 1
        assert "m destroy-operations" in result.stderr
        assert operations.recorded() == []

    def test_destroying_operations_needs_the_account_id_typed(self, operations: Repository) -> None:
        result = _destroy_operations(operations, confirmation="000000000000")

        assert result.returncode == 1
        assert "CONFIRM_DESTROY_OPERATIONS=123456789012 m destroy-operations" in result.stderr
        assert operations.recorded() == []

    def test_destroying_operations_keeps_the_role_it_runs_as(self, operations: Repository) -> None:
        result = _destroy_operations(operations, confirmation="123456789012")

        assert result.returncode == 0, result.stdout + result.stderr
        calls = operations.recorded()
        assert calls.index("terraform state rm module.terraform-role") < calls.index(
            "terraform destroy -auto-approve -var=destroy_bucket_contents=true"
        )
        assert calls[-1] == "terraform destroy -auto-approve -var=destroy_bucket_contents=true"

    def test_destroying_operations_lets_the_buckets_go_with_their_objects_first(self, operations: Repository) -> None:
        _destroy_operations(operations, confirmation="123456789012")

        calls = operations.recorded()
        allow = calls.index(
            "terraform apply -auto-approve -var=destroy_bucket_contents=true "
            "-target=module.static-assets -target=module.load-balancer-logs"
        )
        assert allow < calls.index("terraform state rm module.terraform-role")

    def test_a_rerun_after_a_partial_destroy_recreates_nothing_and_keeps_the_role(
        self, operations: Repository
    ) -> None:
        (operations.root.parent / "state").write_text("aws_iam_openid_connect_provider.github\n")

        result = _destroy_operations(operations, confirmation="123456789012")

        assert result.returncode == 0, result.stdout + result.stderr
        calls = operations.recorded()
        assert not any(call.startswith(("terraform apply", "terraform state rm")) for call in calls)
        assert calls[-1] == "terraform destroy -auto-approve -var=destroy_bucket_contents=true"
