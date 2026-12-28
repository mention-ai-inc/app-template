import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
DEPLOYMENT = "infrastructure/cli/provider/deployment"
HELPERS = "infrastructure/cli/provider/helpers"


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

    def write(self, relative: str, content: str, /) -> None:
        destination = self.root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content)
        destination.chmod(0o755)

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
            timeout=60,
        )

    def bash(self, script: str, *arguments: str, **environment: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", "-c", script, "bash", *arguments],
            cwd=self.root,
            env={**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", **environment},
            capture_output=True,
            text=True,
            timeout=60,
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


FAKE_FRONT_DOOR = """case "$*" in
    "afd profile list"*) echo "feature-0000" ;;
    "afd endpoint list"*) printf 'demo\\nissue12\\n' ;;
esac
"""


@pytest.fixture
def front_door(repository: Repository) -> Repository:
    repository.copy(
        f"{DEPLOYMENT}/list-feature-environments",
        f"{DEPLOYMENT}/ensure-feature-environment",
        f"{HELPERS}/environment-resources",
    )
    repository.write(
        "infrastructure/cli/_helpers/set-feature-environment", "export AZURE_RESOURCE_GROUP=feature-0000\n"
    )
    repository.fake("az", FAKE_FRONT_DOOR)
    return repository


class TestFeatureEnvironmentsFromFrontDoor:
    def test_every_environment_is_read_from_its_endpoints_tag(self, front_door: Repository) -> None:
        result = front_door.run(f"{DEPLOYMENT}/list-feature-environments")

        assert result.returncode == 0, result.stderr
        assert result.stdout.split() == ["demo", "issue12"]
        assert any("--query [].tags.feature_environment" in call for call in front_door.recorded())

    @pytest.mark.parametrize(("environment", "status"), [("demo", 0), ("issue9", 1)])
    def test_an_environment_exists_when_an_endpoint_is_tagged_with_it(
        self, front_door: Repository, environment: str, status: int
    ) -> None:
        result = front_door.run(f"{DEPLOYMENT}/ensure-feature-environment", FEATURE_ENVIRONMENT=environment)

        assert result.returncode == status, result.stdout + result.stderr


class TestCacheEnvironment:
    def test_a_laptop_reaches_the_cache_over_tls(self, repository: Repository) -> None:
        repository.copy(f"{HELPERS}/environment-resources")
        repository.write(f"{HELPERS}/load-feature-environment-secrets", "export REDIS_PASSWORD=from-the-vault\n")
        repository.fake("az", 'echo "demo-cache.redis.cache.windows.net"\n')

        result = repository.bash(
            f"source {HELPERS}/environment-resources && load_cache_environment"
            ' && echo "TLS=${REDIS_TLS:-} SSL=${REDIS_SSL:-} PORT=$REDIS_PORT"',
            FEATURE_ENVIRONMENT="demo",
            AZURE_RESOURCE_GROUP="feature-0000",
        )

        assert result.returncode == 0, result.stderr
        assert result.stdout.strip().splitlines()[-1] == "TLS=true SSL= PORT=6380"


REGISTRY_DIGEST = "sha256:" + "a" * 64


def fake_az(*, digest: str = REGISTRY_DIGEST, failing_update: str = "") -> str:
    return f"""case "$*" in
    "acr repository show"*) echo "{digest}" ;;
    "acr manifest show"*) echo "" ;;
    "containerapp update"*"{failing_update or "never-matches"}"*) echo "update refused" >&2; exit 1 ;;
    "containerapp job update"*"{failing_update or "never-matches"}"*) echo "update refused" >&2; exit 1 ;;
    *) exit 0 ;;
esac
"""


@pytest.fixture
def admin(repository: Repository) -> Repository:
    repository.copy(
        f"{DEPLOYMENT}/deploy-admin",
        f"{HELPERS}/container-app-name",
        f"{HELPERS}/container-app-deployment",
    )
    repository.write(
        "infrastructure/cli/_helpers/load-project-settings",
        "export PROJECT_ENABLE_ADMIN=true\n",
    )
    repository.write(
        "infrastructure/cli/_helpers/set-feature-environment", "export AZURE_RESOURCE_GROUP=feature-0000\n"
    )
    repository.write(f"{HELPERS}/az-extensions", "ensure_container_app_extension() { :; }\n")
    repository.write(f"{DEPLOYMENT}/build-admin", ":\n")
    repository.write(f"{DEPLOYMENT}/build-backfills", ":\n")
    repository.fake("az", fake_az())
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "--quiet", "--allow-empty", "-m", "t"],
        cwd=repository.root,
        check=True,
    )
    return repository


ADMIN_ENVIRONMENT = {
    "FEATURE_ENVIRONMENT": "demo",
    "CONTAINER_REGISTRY_NAME": "operations0000",
    "CONTAINER_REGISTRY": "operations0000.azurecr.io",
}


def image_arguments(calls: list[str]) -> list[str]:
    return [call.split("--image ")[1].split()[0] for call in calls if " update " in f" {call} " and "--image" in call]


class TestDeployAdmin:
    def test_every_deployable_is_pinned_once_to_the_registrys_digest(self, admin: Repository) -> None:
        result = admin.run(f"{DEPLOYMENT}/deploy-admin", **ADMIN_ENVIRONMENT)

        assert result.returncode == 0, result.stdout + result.stderr
        images = image_arguments(admin.recorded())
        assert sorted(images) == sorted(
            [
                f"operations0000.azurecr.io/demoadmin@{REGISTRY_DIGEST}",
                f"operations0000.azurecr.io/demoadmin@{REGISTRY_DIGEST}",
                f"operations0000.azurecr.io/demoadmin/backfills@{REGISTRY_DIGEST}",
                f"operations0000.azurecr.io/demoadmin@{REGISTRY_DIGEST}",
            ]
        )

    def test_an_image_the_registry_gives_no_digest_for_deploys_nothing(self, admin: Repository) -> None:
        admin.fake("az", fake_az(digest=""))

        result = admin.run(f"{DEPLOYMENT}/deploy-admin", **ADMIN_ENVIRONMENT)

        assert result.returncode != 0
        assert image_arguments(admin.recorded()) == []

    def test_one_failed_deployment_fails_the_step(self, admin: Repository) -> None:
        admin.fake("az", fake_az(failing_update="demoadmin-p-triggers"))

        result = admin.run(f"{DEPLOYMENT}/deploy-admin", **ADMIN_ENVIRONMENT)

        assert result.returncode != 0
        assert len(image_arguments(admin.recorded())) == 4


@pytest.fixture
def deployment_helper(repository: Repository) -> Repository:
    repository.copy(f"{HELPERS}/container-app-deployment")
    repository.fake("az", fake_az())
    return repository


DEPLOYMENT_ENVIRONMENT = {"CONTAINER_REGISTRY_NAME": "operations0000", "AZURE_RESOURCE_GROUP": "feature-0000"}


class TestContainerAppDeployment:
    def test_a_tag_is_pinned_to_its_digest(self, deployment_helper: Repository) -> None:
        result = deployment_helper.bash(
            f"source {HELPERS}/container-app-deployment"
            " && update_container_app demonotes-s-rest operations0000.azurecr.io/demoservices/notes:main ''",
            **DEPLOYMENT_ENVIRONMENT,
        )

        assert result.returncode == 0, result.stderr
        assert image_arguments(deployment_helper.recorded()) == [
            f"operations0000.azurecr.io/demoservices/notes@{REGISTRY_DIGEST}"
        ]

    def test_a_pinned_image_is_deployed_as_given(self, deployment_helper: Repository) -> None:
        pinned = f"operations0000.azurecr.io/demoadmin@{REGISTRY_DIGEST}"

        result = deployment_helper.bash(
            f"source {HELPERS}/container-app-deployment && update_container_app demoadmin-s-rest {pinned} ''",
            **DEPLOYMENT_ENVIRONMENT,
        )

        assert result.returncode == 0, result.stderr
        assert image_arguments(deployment_helper.recorded()) == [pinned]

    def test_a_tag_without_a_digest_is_not_deployed_by_tag(self, deployment_helper: Repository) -> None:
        deployment_helper.fake("az", fake_az(digest=""))

        result = deployment_helper.bash(
            f"source {HELPERS}/container-app-deployment"
            " && update_container_app_job demonotes-j-purge operations0000.azurecr.io/demoservices/notes:main ''",
            **DEPLOYMENT_ENVIRONMENT,
        )

        assert result.returncode != 0
        assert image_arguments(deployment_helper.recorded()) == []


SERVICE_COMPONENTS = {
    "notes-s-rest": {"cloud_run_name": "demonotes-s-rest", "command": "run-server rest", "kind": "server"},
    "notes-p-triggers": {"cloud_run_name": "demonotes-p-triggers", "command": "run-pool triggers", "kind": "pool"},
    "notes-j-purge": {"cloud_run_name": "demonotes-j-purge", "command": "run-job purge", "kind": "job"},
}


@pytest.fixture
def services(repository: Repository) -> Repository:
    repository.copy(
        f"{DEPLOYMENT}/deploy",
        f"{HELPERS}/container-app-name",
        f"{HELPERS}/container-app-deployment",
    )
    repository.write("infrastructure/cli/_helpers/load-project-settings", ":\n")
    repository.write(
        "infrastructure/cli/_helpers/set-feature-environment", "export AZURE_RESOURCE_GROUP=feature-0000\n"
    )
    repository.write(f"{HELPERS}/az-extensions", "ensure_container_app_extension() { :; }\n")
    repository.write(f"{HELPERS}/acr-login", "acr_login() { :; }\n")
    repository.write(
        f"{HELPERS}/terraform-output",
        f"terraform_output() {{ echo '{json.dumps(SERVICE_COMPONENTS)}'; }}\n",
    )
    repository.write(f"{DEPLOYMENT}/build-service", ":\n")
    (repository.root / "services/notes").mkdir(parents=True)
    repository.fake("az", fake_az())
    return repository


SERVICES_ENVIRONMENT = {**ADMIN_ENVIRONMENT, "CI": ""}


class TestDeployServices:
    def test_every_component_is_pinned_to_the_registrys_digest(self, services: Repository) -> None:
        result = services.run(f"{DEPLOYMENT}/deploy", "notes", **SERVICES_ENVIRONMENT)

        assert result.returncode == 0, result.stdout + result.stderr
        assert (
            image_arguments(services.recorded())
            == [f"operations0000.azurecr.io/demoservices/notes@{REGISTRY_DIGEST}"] * 3
        )

    def test_a_failed_component_fails_the_deployment(self, services: Repository) -> None:
        services.fake("az", fake_az(failing_update="demonotes-p-triggers"))

        result = services.run(f"{DEPLOYMENT}/deploy", "notes", **SERVICES_ENVIRONMENT)

        assert result.returncode != 0

    def test_an_image_without_a_digest_fails_the_deployment(self, services: Repository) -> None:
        services.fake("az", fake_az(digest=""))

        result = services.run(f"{DEPLOYMENT}/deploy", "notes", **SERVICES_ENVIRONMENT)

        assert result.returncode != 0
        assert image_arguments(services.recorded()) == []


def fake_registry(*present: str) -> str:
    cases = "".join(f'    *"--image {image}:main"*) exit 0 ;;\n' for image in present)
    return f'case "$*" in\n{cases}    "acr repository show"*) exit 1 ;;\nesac\n'


@pytest.fixture
def images(repository: Repository) -> Repository:
    repository.copy(f"{DEPLOYMENT}/build-missing-images")
    repository.write(
        "infrastructure/cli/_helpers/load-project-settings",
        "export PROJECT_ENABLE_MCP=true PROJECT_ENABLE_ADMIN=true\n",
    )
    repository.write("infrastructure/cli/_helpers/set-feature-environment", ":\n")
    repository.write(f"{HELPERS}/acr-login", "acr_login() { :; }\n")
    for script in ("build-service", "build-app", "build-admin", "build-backfills"):
        repository.write(f"{DEPLOYMENT}/{script}", f'echo "built {script} $*" >> "{repository.calls}"\n')
    repository.write("infrastructure/docker/provider/mcp/build", f'echo "built mcp $*" >> "{repository.calls}"\n')
    (repository.root / "services/notes").mkdir(parents=True)
    (repository.root / "services/ledger").mkdir(parents=True)
    repository.write("apps/channels/pyproject.toml", "")
    return repository


IMAGES_ENVIRONMENT = {
    "FEATURE_ENVIRONMENT": "demo",
    "CONTAINER_REGISTRY_NAME": "operations0000",
    "CONTAINER_REGISTRY": "operations0000.azurecr.io",
}


def builds(calls: list[str]) -> list[str]:
    return [call for call in calls if call.startswith("built ")]


class TestBuildMissingImages:
    def test_every_deployable_without_an_image_is_built(self, images: Repository) -> None:
        images.fake("az", fake_registry())

        result = images.run(f"{DEPLOYMENT}/build-missing-images", **IMAGES_ENVIRONMENT)

        assert result.returncode == 0, result.stdout + result.stderr
        assert sorted(builds(images.recorded())) == sorted(
            [
                "built build-service ledger",
                "built build-service notes",
                "built build-app channels",
                "built mcp operations0000.azurecr.io/demomcp:main",
                "built build-admin ",
                "built build-backfills ",
            ]
        )

    def test_a_deployable_whose_image_exists_is_not_rebuilt(self, images: Repository) -> None:
        images.fake(
            "az",
            fake_registry("demoservices/notes", "demoservices/ledger", "demoapps/channels", "demomcp", "demoadmin"),
        )

        result = images.run(f"{DEPLOYMENT}/build-missing-images", **IMAGES_ENVIRONMENT)

        assert result.returncode == 0, result.stdout + result.stderr
        assert builds(images.recorded()) == ["built build-backfills "]

    def test_a_failed_build_fails_the_step(self, images: Repository) -> None:
        images.fake("az", fake_registry())
        images.write(f"{DEPLOYMENT}/build-service", "exit 1\n")

        result = images.run(f"{DEPLOYMENT}/build-missing-images", **IMAGES_ENVIRONMENT)

        assert result.returncode != 0


def step_names(workflow: str, /) -> list[str]:
    return [line.split("- name:", 1)[1].strip() for line in workflow.splitlines() if "- name:" in line]


class TestImagesBeforeInfrastructure:
    def test_a_deployment_builds_missing_images_before_any_terraform_creates_an_app(self) -> None:
        steps = step_names((ROOT / ".github/workflows/deployment.yaml").read_text())
        build = steps.index("Build images no deployable has yet")

        assert build < steps.index("Deploy service infrastructure")
        assert build < steps.index("Deploy MCP infrastructure")
        assert build < steps.index("Deploy admin infrastructure")

    def test_a_new_feature_environment_builds_missing_images_before_its_first_apply(self) -> None:
        lines = (ROOT / DEPLOYMENT / "create-feature-environment").read_text().splitlines()
        build = lines.index("infrastructure/cli/provider/deployment/build-missing-images")
        applies = [number for number, line in enumerate(lines) if "run-terraform" in line]

        assert applies and build < min(applies)


FAILED_APP = (
    "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/feature-0000"
    "/providers/Microsoft.App/containerApps/demonotes-s-rest"
)
FAKE_TERRAFORM = f"""case "$1" in
    apply)
        if [ -f "{{marker}}" ]; then echo "Apply complete!"; exit 0; fi
        touch "{{marker}}"
        echo 'Error: A resource with the ID "{FAILED_APP}" already exists - to be managed via Terraform this resource needs to be imported into the State.'
        exit 1 ;;
esac
"""


@pytest.fixture
def terraform(repository: Repository) -> Repository:
    repository.copy(
        f"{DEPLOYMENT}/run-terraform",
        "infrastructure/cli/_helpers/set-feature-environment",
        "infrastructure/cli/provider/feature-environment",
    )
    (repository.root / "infrastructure/terraform/configurations/services").mkdir(parents=True)
    repository.fake("terraform", FAKE_TERRAFORM.format(marker=repository.root.parent / "applied-once"))
    return repository


def provisioning(state: str) -> str:
    return f'case "$*" in\n    "resource show"*) echo "{state}" ;;\nesac\n'


class TestFailedCreates:
    def test_a_feature_apply_deletes_an_app_azure_left_failed_and_retries(self, terraform: Repository) -> None:
        terraform.fake("az", provisioning("Failed"))

        result = terraform.run(
            f"{DEPLOYMENT}/run-terraform", "-f", "services", "-o", "apply", "-a", "2", FEATURE_ENVIRONMENT="demo"
        )

        assert result.returncode == 0, result.stdout + result.stderr
        assert f"az resource delete --ids {FAILED_APP}" in terraform.recorded()

    def test_an_app_that_did_not_fail_is_left_alone(self, terraform: Repository) -> None:
        terraform.fake("az", provisioning("Succeeded"))

        result = terraform.run(
            f"{DEPLOYMENT}/run-terraform", "-f", "services", "-o", "apply", "-a", "2", FEATURE_ENVIRONMENT="demo"
        )

        assert result.returncode == 0
        assert not any("resource delete" in call for call in terraform.recorded())

    def test_production_never_deletes_what_terraform_did_not_record(self, terraform: Repository) -> None:
        terraform.fake("az", provisioning("Failed"))

        result = terraform.run(
            f"{DEPLOYMENT}/run-terraform", "-f", "services", "-o", "apply", "-a", "2", FEATURE_ENVIRONMENT="production"
        )

        assert result.returncode == 0
        assert not any(call.startswith("az ") for call in terraform.recorded())

    @pytest.mark.parametrize("environment", ["production", "demo"])
    def test_a_shared_operations_apply_deletes_nothing(self, terraform: Repository, environment: str) -> None:
        terraform.fake("az", provisioning("Failed"))
        (terraform.root / "infrastructure/terraform/configurations/operations").mkdir()

        result = terraform.run(
            f"{DEPLOYMENT}/run-terraform",
            "-f",
            "operations",
            "-o",
            "apply",
            "-a",
            "2",
            FEATURE_ENVIRONMENT=environment,
        )

        assert result.returncode == 0, result.stdout + result.stderr
        assert not any(call.startswith("az ") for call in terraform.recorded())

    def test_a_failed_apply_still_fails_after_its_attempts(self, terraform: Repository) -> None:
        terraform.fake("az", provisioning("Succeeded"))

        result = terraform.run(
            f"{DEPLOYMENT}/run-terraform", "-f", "services", "-o", "apply", "-a", "1", FEATURE_ENVIRONMENT="demo"
        )

        assert result.returncode == 1


CLEAR_CLERK = f"{DEPLOYMENT}/clear-feature-environment/clerk"


@pytest.fixture
def clerk(repository: Repository) -> Repository:
    repository.copy(
        CLEAR_CLERK,
        f"{HELPERS}/environment-resources",
        f"{HELPERS}/refuse-production",
        f"{HELPERS}/load-secret",
    )
    repository.write(
        "infrastructure/cli/_helpers/set-feature-environment", "export AZURE_RESOURCE_GROUP=feature-0000\n"
    )
    repository.write(
        "control-plane/providers/azure/.venv/bin/activate",
        f'python() {{ echo "clear-clerk CLERK_SECRET_KEY=$CLERK_SECRET_KEY REDIS_PASSWORD=${{REDIS_PASSWORD:-}}" >> "{repository.calls}"; }}\n',
    )
    repository.fake(
        "az",
        'case "$*" in\n'
        '    "keyvault list"*) echo "acme-feat-kv" ;;\n'
        '    "keyvault secret show --vault-name acme-feat-kv --name CLERK-SECRET-KEY"*) echo "sk_test_from_vault" ;;\n'
        "    *) exit 1 ;;\n"
        "esac\n",
    )
    return repository


class TestClearClerk:
    def test_the_clerk_key_comes_from_the_feature_vault_alone(self, clerk: Repository) -> None:
        result = clerk.run(CLEAR_CLERK, FEATURE_ENVIRONMENT="demo")

        assert result.returncode == 0, result.stdout + result.stderr
        assert "clear-clerk CLERK_SECRET_KEY=sk_test_from_vault REDIS_PASSWORD=" in clerk.recorded()
        assert not any("REDIS-PASSWORD" in call or "GEMINI" in call for call in clerk.recorded())

    def test_production_clerk_is_never_cleared(self, clerk: Repository) -> None:
        result = clerk.run(CLEAR_CLERK, FEATURE_ENVIRONMENT="")

        assert result.returncode != 0
        assert not any(call.startswith("clear-clerk") for call in clerk.recorded())


@pytest.mark.parametrize("workflow", ["create-feature-environment.yaml", "destroy-feature-environment.yaml"])
def test_feature_environment_workflows_hold_no_clerk_secret(workflow: str) -> None:
    assert "CLERK_SECRET_KEY" not in (ROOT / ".github/workflows" / workflow).read_text()


SUBSCRIPTION = "11111111-1111-1111-1111-111111111111"
OPERATIONS_STATE = """module.github-actions-federation.azuread_application.application
module.terraform-federation.azuread_application.application
module.terraform-federation.azurerm_role_assignment.assigned-roles["subscription-Owner"]
azurerm_key_vault.vault["operations"]
"""


@pytest.fixture
def operations(repository: Repository) -> Repository:
    repository.copy(f"{DEPLOYMENT}/destroy-operations", f"{DEPLOYMENT}/run-terraform")
    repository.write(
        "infrastructure/cli/provider/feature-environment", f"export AZURE_SUBSCRIPTION_ID={SUBSCRIPTION}\n"
    )
    (repository.root / "infrastructure/terraform/configurations/operations").mkdir(parents=True)
    repository.fake("terraform", f'[ "$1 $2" = "state list" ] && printf %s "{OPERATIONS_STATE}"\nexit 0\n')
    return repository


def terraform_calls(repository: Repository) -> list[str]:
    return [call for call in repository.recorded() if call.startswith("terraform ") and "init" not in call]


class TestDestroyOperations:
    def test_the_destroy_plan_is_only_a_plan(self, operations: Repository) -> None:
        result = operations.run(f"{DEPLOYMENT}/run-terraform", "-f", "operations", "-o", "plan-destroy")

        assert result.returncode == 0, result.stdout + result.stderr
        assert "terraform plan -destroy" in operations.recorded()
        assert not any("auto-approve" in call or "terraform destroy" in call for call in operations.recorded())

    def test_operations_is_never_destroyed_through_run_terraform(self, operations: Repository) -> None:
        result = operations.run(f"{DEPLOYMENT}/run-terraform", "-f", "operations", "-o", "destroy")

        assert result.returncode == 1
        assert "m destroy-operations" in result.stderr
        assert terraform_calls(operations) == []

    def test_destroying_operations_needs_the_subscription_id_typed(self, operations: Repository) -> None:
        result = operations.run(
            f"{DEPLOYMENT}/destroy-operations", CONFIRM_DESTROY_OPERATIONS="00000000-0000-0000-0000-000000000000"
        )

        assert result.returncode == 1
        assert f"CONFIRM_DESTROY_OPERATIONS={SUBSCRIPTION} m destroy-operations" in result.stderr
        assert terraform_calls(operations) == []

    def test_destroying_operations_keeps_the_identity_it_may_run_as(self, operations: Repository) -> None:
        result = operations.run(f"{DEPLOYMENT}/destroy-operations", CONFIRM_DESTROY_OPERATIONS=SUBSCRIPTION)

        assert result.returncode == 0, result.stdout + result.stderr
        assert terraform_calls(operations) == [
            "terraform workspace select default",
            "terraform state list",
            "terraform state rm module.terraform-federation",
            "terraform destroy -auto-approve",
        ]


class TestCustomDomainBindingTools:
    @pytest.mark.parametrize(("folder", "installs"), [("admin", True), ("mcp", True), ("services", False)])
    def test_terraform_that_binds_a_custom_domain_has_the_containerapp_extension(
        self, repository: Repository, folder: str, installs: bool
    ) -> None:
        repository.copy(
            f"{DEPLOYMENT}/run-terraform",
            f"{HELPERS}/az-extensions",
            "infrastructure/cli/_helpers/set-feature-environment",
            "infrastructure/cli/provider/feature-environment",
        )
        (repository.root / f"infrastructure/terraform/configurations/{folder}").mkdir(parents=True)
        repository.fake("terraform", "exit 0\n")
        repository.fake("az", '[ "$1 $2" = "extension show" ] && exit 1\nexit 0\n')

        result = repository.run(f"{DEPLOYMENT}/run-terraform", "-f", folder, "-o", "plan", FEATURE_ENVIRONMENT="demo")

        assert result.returncode == 0, result.stdout + result.stderr
        assert (
            any(call.startswith("az extension add --name containerapp") for call in repository.recorded()) == installs
        )


@pytest.mark.parametrize("workflow", sorted(path.name for path in (ROOT / ".github/workflows").glob("*.yaml")))
def test_no_workflow_takes_the_gemini_key_from_a_repository_secret(workflow: str) -> None:
    assert "secrets.GEMINI_API_KEY" not in (ROOT / ".github/workflows" / workflow).read_text()
