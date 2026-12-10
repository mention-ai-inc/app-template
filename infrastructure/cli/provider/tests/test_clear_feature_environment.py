from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
CLEAR = "infrastructure/cli/provider/deployment/clear-feature-environment"
COPIED = (
    "infrastructure/cli/_helpers/set-feature-environment",
    "infrastructure/cli/provider/feature-environment",
    "infrastructure/cli/provider/helpers/load-secret",
    f"{CLEAR}/clerk",
    f"{CLEAR}/database",
    f"{CLEAR}/cache",
    f"{CLEAR}/tasks",
    f"{CLEAR}/storage",
)
PROVIDER_ENVIRONMENT = "control-plane/providers/gcp/.venv"
FAKE_GCLOUD = """#!/bin/bash
echo "$*" >> "$GCLOUD_CALLS"
echo sk_test_from_secret_manager
"""
FAKE_PYTHON = """#!/bin/bash
echo "$VIRTUAL_ENV_NAME $1 ${CLERK_SECRET_KEY:-unset}" >> "$PYTHON_CALLS"
"""


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repository = tmp_path / "repository"
    for relative in COPIED:
        destination = repository / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)
    binary = repository / PROVIDER_ENVIRONMENT / "bin"
    binary.mkdir(parents=True)
    (binary / "activate").write_text(f'export VIRTUAL_ENV_NAME={PROVIDER_ENVIRONMENT}\nexport PATH="{binary}:$PATH"\n')
    python = binary / "python"
    python.write_text(FAKE_PYTHON)
    python.chmod(0o755)
    fakes = tmp_path / "bin"
    fakes.mkdir()
    gcloud = fakes / "gcloud"
    gcloud.write_text(FAKE_GCLOUD)
    gcloud.chmod(0o755)
    return repository


def clear(repository: Path, script: str, **environment: str) -> subprocess.CompletedProcess[str]:
    calls = repository.parent
    return subprocess.run(
        [str(repository / CLEAR / script)],
        cwd=repository,
        env={
            **{key: value for key, value in os.environ.items() if key not in ("CLERK_SECRET_KEY", "VIRTUAL_ENV")},
            "PATH": f"{calls / 'bin'}:{os.environ['PATH']}",
            "FEATURE_ENVIRONMENT": "demo",
            "FEATURE_PROJECT_ID": "example-feature",
            "PRODUCTION_PROJECT_ID": "example-production",
            "GCLOUD_CALLS": str(calls / "gcloud-calls"),
            "PYTHON_CALLS": str(calls / "python-calls"),
            **environment,
        },
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_clearing_clerk_reads_the_feature_secret_key_from_secret_manager(repository: Path) -> None:
    result = clear(repository, "clerk")

    assert result.returncode == 0, result.stdout + result.stderr
    gcloud = (repository.parent / "gcloud-calls").read_text()
    assert "secrets versions access latest --secret=CLERK_SECRET_KEY --project=example-feature" in gcloud
    assert "clear_feature_clerk.py sk_test_from_secret_manager" in (repository.parent / "python-calls").read_text()
    assert "sk_test_from_secret_manager" not in result.stdout + result.stderr


def test_a_secret_key_already_in_the_environment_is_used_as_it_is(repository: Path) -> None:
    result = clear(repository, "clerk", CLERK_SECRET_KEY="sk_test_from_env")

    assert result.returncode == 0, result.stdout + result.stderr
    assert not (repository.parent / "gcloud-calls").exists()
    assert "clear_feature_clerk.py sk_test_from_env" in (repository.parent / "python-calls").read_text()


def test_clearing_clerk_stops_when_the_secret_cannot_be_read(repository: Path) -> None:
    (repository.parent / "bin/gcloud").write_text("#!/bin/bash\nexit 1\n")

    result = clear(repository, "clerk")

    assert result.returncode != 0
    assert not (repository.parent / "python-calls").exists()


@pytest.mark.parametrize("script", ["clerk", "database", "cache", "tasks", "storage"])
def test_each_clear_step_runs_in_the_provider_environment(repository: Path, script: str) -> None:
    result = clear(repository, script, CLERK_SECRET_KEY="sk_test_from_env")

    assert result.returncode == 0, result.stdout + result.stderr
    calls = (repository.parent / "python-calls").read_text().splitlines()
    assert calls
    assert all(call.startswith(f"{PROVIDER_ENVIRONMENT} ") for call in calls)


def test_no_provider_script_activates_an_environment_but_the_providers() -> None:
    for script in (ROOT / "infrastructure/cli/provider").rglob("*"):
        if not script.is_file() or "tests" in script.relative_to(ROOT).parts:
            continue
        for line in script.read_text(errors="ignore").splitlines():
            if line.strip().startswith("source") and ".venv/bin/activate" in line:
                assert f"source {PROVIDER_ENVIRONMENT}/bin/activate" == line.strip(), script
