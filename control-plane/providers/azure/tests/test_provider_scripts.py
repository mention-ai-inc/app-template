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
    repository.write("infrastructure/cli/_helpers/set-feature-environment", "export AZURE_RESOURCE_GROUP=feature-0000\n")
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
        repository.fake("az", 'echo "demoacme-cache.redis.cache.windows.net"\n')

        result = repository.bash(
            f"source {HELPERS}/environment-resources && load_cache_environment"
            ' && echo "TLS=${REDIS_TLS:-} SSL=${REDIS_SSL:-} PORT=$REDIS_PORT"',
            FEATURE_ENVIRONMENT="demo",
            AZURE_RESOURCE_GROUP="feature-0000",
        )

        assert result.returncode == 0, result.stderr
        assert result.stdout.strip().splitlines()[-1] == "TLS=true SSL= PORT=6380"
