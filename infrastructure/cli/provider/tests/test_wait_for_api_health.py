from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = "infrastructure/cli/provider/deployment/wait-for-api-health"
HELPERS = ("infrastructure/cli/_helpers/set-feature-environment", "infrastructure/cli/provider/feature-environment")
COMPONENTS = {
    "billing-server-rest": {
        "cloud_run_name": "demobilling-s-rest",
        "command": "run-server-rest",
        "kind": "service",
        "path_prefix": "/rest/billing/",
    },
    "inbox-server-hooks": {
        "cloud_run_name": "demoinbox-s-hooks",
        "command": "run-server-hooks",
        "kind": "service",
        "path_prefix": "/hooks/inbox/",
    },
    "ledger-pool-listeners": {
        "cloud_run_name": "demoledger-p-listeners",
        "command": "run-pool-listeners",
        "kind": "service",
    },
    "ledger-job-reindex": {"cloud_run_name": "demoledger-j-reindex", "command": "run-job-reindex", "kind": "job"},
}


def wait(
    tmp_path: Path, *, components: Mapping[str, object], healthy: bool = True, environment: str = "demo"
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    for relative in (SCRIPT, *HELPERS):
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, destination)
    (tmp_path / "infrastructure/terraform/configurations/services").mkdir(parents=True)
    (tmp_path / "services/ledger").mkdir(parents=True)
    binary = tmp_path / "bin"
    binary.mkdir()
    trace = tmp_path / "trace"
    status = "200" if healthy else "503"
    for name, body in {
        "terraform": f"printf '%s' '{json.dumps(components)}'",
        "curl": f'printf \'%s\\n\' "${{@: -1}}" >> "{trace}"\nprintf {status}',
        "sleep": "true",
    }.items():
        (binary / name).write_text(f"#!/bin/bash\n{body}\n")
        (binary / name).chmod(0o755)
    result = subprocess.run(
        ["bash", SCRIPT],
        cwd=tmp_path,
        env={
            **os.environ,
            "PATH": f"{binary}:{os.environ['PATH']}",
            "FEATURE_ENVIRONMENT": environment,
            "HEALTH_TIMEOUT_SECONDS": "0",
        },
        capture_output=True,
        text=True,
    )
    return result, trace.read_text().splitlines() if trace.exists() else []


def test_only_rest_servers_are_polled_at_their_path_prefix(tmp_path: Path) -> None:
    result, polled = wait(tmp_path, components=COMPONENTS)

    assert result.returncode == 0, result.stdout + result.stderr
    assert sorted(polled) == [
        "https://demoapi.acme.example.com/hooks/inbox/health",
        "https://demoapi.acme.example.com/rest/billing/health",
    ]


def test_an_environment_without_a_rest_server_waits_for_nothing(tmp_path: Path) -> None:
    servers = {key: value for key, value in COMPONENTS.items() if "-server-" not in key}

    result, polled = wait(tmp_path, components=servers)

    assert result.returncode == 0, result.stdout + result.stderr
    assert polled == []


def test_a_server_that_never_answers_fails_the_wait(tmp_path: Path) -> None:
    result, _ = wait(tmp_path, components=COMPONENTS, healthy=False)

    assert result.returncode == 1
    assert "did not become healthy" in result.stdout


def test_production_is_polled_only_when_it_is_named(tmp_path: Path) -> None:
    (tmp_path / "named").mkdir()
    (tmp_path / "unnamed").mkdir()

    named, polled = wait(tmp_path / "named", components=COMPONENTS, environment="production")
    unnamed, unpolled = wait(tmp_path / "unnamed", components=COMPONENTS, environment="")

    assert named.returncode == 0, named.stdout + named.stderr
    assert "https://api.acme.example.com/rest/billing/health" in polled
    assert unnamed.returncode == 1
    assert "FEATURE_ENVIRONMENT is not set" in unnamed.stderr
    assert unpolled == []
