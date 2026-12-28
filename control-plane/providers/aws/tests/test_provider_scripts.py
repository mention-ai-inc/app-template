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

    def test_a_rerun_after_a_partial_destroy_recreates_nothing_and_keeps_the_role(self, operations: Repository) -> None:
        (operations.root.parent / "state").write_text("aws_iam_openid_connect_provider.github\n")

        result = _destroy_operations(operations, confirmation="123456789012")

        assert result.returncode == 0, result.stdout + result.stderr
        calls = operations.recorded()
        assert not any(call.startswith(("terraform apply", "terraform state rm")) for call in calls)
        assert calls[-1] == "terraform destroy -auto-approve -var=destroy_bucket_contents=true"


CLEAR_CLERK = f"{DEPLOYMENT}/clear-feature-environment/clerk"
PROVIDER_ENVIRONMENT = "control-plane/providers/aws/.venv"
FAKE_PYTHON = 'echo "$1 ${CLERK_SECRET_KEY:-unset}" >> "$PYTHON_CALLS"\n'


@pytest.fixture
def clerk(repository: Repository) -> Repository:
    repository.copy(
        CLEAR_CLERK,
        "infrastructure/cli/_helpers/set-feature-environment",
        "infrastructure/cli/provider/feature-environment",
        "infrastructure/cli/provider/helpers/load-secret",
    )
    binary = repository.root / PROVIDER_ENVIRONMENT / "bin"
    binary.mkdir(parents=True)
    (binary / "activate").write_text(f'export PATH="{binary}:$PATH"\n')
    python = binary / "python"
    python.write_text(f"#!/bin/bash\n{FAKE_PYTHON}")
    python.chmod(0o755)
    repository.fake("aws", "echo sk_test_from_secrets_manager\n")
    return repository


def _clear_clerk(repository: Repository, **environment: str) -> subprocess.CompletedProcess[str]:
    inherited = {key: value for key, value in os.environ.items() if key != "CLERK_SECRET_KEY"}
    return subprocess.run(
        [str(repository.root / CLEAR_CLERK)],
        cwd=repository.root,
        env={
            **inherited,
            "PATH": f"{repository.bin}:{os.environ['PATH']}",
            "FEATURE_ENVIRONMENT": "demo",
            "AWS_REGION": "us-east-1",
            "PYTHON_CALLS": str(repository.root.parent / "python-calls"),
            **environment,
        },
        capture_output=True,
        text=True,
        timeout=30,
    )


def _python_calls(repository: Repository) -> list[str]:
    path = repository.root.parent / "python-calls"
    return path.read_text().splitlines() if path.exists() else []


class TestClearingClerk:
    def test_the_feature_secret_key_comes_from_secrets_manager(self, clerk: Repository) -> None:
        result = _clear_clerk(clerk)

        assert result.returncode == 0, result.stdout + result.stderr
        assert clerk.recorded() == [
            "aws secretsmanager get-secret-value --secret-id feature/CLERK_SECRET_KEY --region us-east-1 "
            "--query SecretString --output text"
        ]
        assert _python_calls(clerk) == [
            "infrastructure/cli/_helpers/clear_feature_clerk.py sk_test_from_secrets_manager"
        ]
        assert "sk_test_from_secrets_manager" not in result.stdout + result.stderr

    def test_a_secret_key_already_in_the_environment_is_used_as_it_is(self, clerk: Repository) -> None:
        result = _clear_clerk(clerk, CLERK_SECRET_KEY="sk_test_from_env")

        assert result.returncode == 0, result.stdout + result.stderr
        assert clerk.recorded() == []
        assert _python_calls(clerk) == ["infrastructure/cli/_helpers/clear_feature_clerk.py sk_test_from_env"]

    def test_clearing_stops_when_the_secret_cannot_be_read(self, clerk: Repository) -> None:
        clerk.fake("aws", "exit 254\n")

        result = _clear_clerk(clerk)

        assert result.returncode != 0
        assert _python_calls(clerk) == []

    @pytest.mark.parametrize("environment", ["production", "main"])
    def test_production_s_clerk_is_never_cleared(self, clerk: Repository, environment: str) -> None:
        result = _clear_clerk(clerk, FEATURE_ENVIRONMENT=environment)

        assert result.returncode == 1
        assert clerk.recorded() == []
        assert _python_calls(clerk) == []


def test_no_workflow_hands_the_clerk_secret_key_to_a_deployment_target() -> None:
    for workflow in (ROOT / ".github/workflows").glob("*.yaml"):
        assert "secrets.CLERK_SECRET_KEY" not in workflow.read_text(), workflow.name


OPERATIONS_OUTPUTS = {
    "account_id": {"value": "123456789012"},
    "terraform_role_arn": {"value": "arn:aws:iam::123456789012:role/terraform"},
    "github_actions_role_arn": {"value": "arn:aws:iam::123456789012:role/github-actions"},
    "pull_request_role_arn": {"value": "arn:aws:iam::123456789012:role/pull-request-checks"},
    "hosted_zone_name_servers": {"value": ["ns-1.awsdns-01.org"]},
    "vpc_id": {"value": "vpc-1"},
}


def test_operations_outputs_print_what_bootstrap_copies_and_nothing_else(repository: Repository) -> None:
    repository.copy(f"{DEPLOYMENT}/operations-outputs", "infrastructure/cli/provider/helpers/terraform-output")
    (repository.root / "infrastructure/terraform/configurations/operations/.terraform").mkdir(parents=True)
    repository.fake("terraform", f"echo '{json.dumps(OPERATIONS_OUTPUTS)}'\n")

    result = repository.run(f"{DEPLOYMENT}/operations-outputs", FEATURE_ENVIRONMENT="demo")

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "account_id": "123456789012",
        "terraform_role_arn": "arn:aws:iam::123456789012:role/terraform",
        "github_actions_role_arn": "arn:aws:iam::123456789012:role/github-actions",
        "pull_request_role_arn": "arn:aws:iam::123456789012:role/pull-request-checks",
        "hosted_zone_name_servers": ["ns-1.awsdns-01.org"],
    }


def test_every_output_operations_outputs_prints_is_declared_by_operations() -> None:
    declared = "".join(
        path.read_text() for path in (ROOT / "infrastructure/terraform/configurations/operations").glob("*.tf")
    )
    printed = (ROOT / DEPLOYMENT / "operations-outputs").read_text()

    for name in OPERATIONS_OUTPUTS:
        if f'"{name}"' in printed:
            assert f'output "{name}"' in declared, name


CREATE = f"{DEPLOYMENT}/create-feature-environment"
SERVICES_OUTPUTS = {
    "deployable_components": {"value": {"notes-server-rest": {}}},
    "api_fqdn": {"value": "demoapi.acme.example.com"},
}


@pytest.fixture
def create(repository: Repository) -> Repository:
    repository.copy(
        CREATE,
        f"{DEPLOYMENT}/run-terraform",
        "infrastructure/cli/provider/helpers/terraform-output",
        "infrastructure/cli/_helpers/set-feature-environment",
        "infrastructure/cli/provider/feature-environment",
    )
    (repository.root / "services/notes").mkdir(parents=True)
    for configuration in ("services", "web"):
        (repository.root / f"infrastructure/terraform/configurations/{configuration}/.terraform").mkdir(parents=True)
    deploy = repository.root / DEPLOYMENT / "deploy"
    deploy.write_text("#!/bin/bash\n")
    deploy.chmod(0o755)
    repository.fake(
        "terraform",
        f"""if [ "$1" = output ]; then echo '{json.dumps(SERVICES_OUTPUTS)}'; fi
if [ "$1 $2" = "workspace list" ]; then echo "* demo"; fi
""",
    )
    repository.fake("curl", "printf 200\n")
    return repository


def _create(repository: Repository, *, web: bool) -> subprocess.CompletedProcess[str]:
    settings = repository.root / "infrastructure/cli/_helpers/load-project-settings"
    settings.write_text(
        "export PROJECT_ENABLE_WEB=" + str(web).lower() + "\nexport PROJECT_ENABLE_MCP=false\n"
        "export PROJECT_ENABLE_ADMIN=false\n"
    )
    return repository.run(CREATE, FEATURE_ENVIRONMENT="demo")


def test_creating_an_environment_reports_its_web_app(create: Repository) -> None:
    result = _create(create, web=True)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Web app: https://demoapp.acme.example.com" in result.stdout


def test_an_environment_without_the_web_app_reports_none(create: Repository) -> None:
    result = _create(create, web=False)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Web app:" not in result.stdout
