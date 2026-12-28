import importlib.util
import json
import os
import subprocess
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from control_plane._testutils.deployables import a_service

REPOSITORY = Path(__file__).resolve().parents[4]
HELPERS = REPOSITORY / "infrastructure/cli/provider/helpers"
CLEAR = REPOSITORY / "infrastructure/cli/provider/deployment/clear-feature-environment"
SERVICE = a_service().value
PRODUCTION_RESOURCE_GROUP = "production-0000"
FEATURE_RESOURCE_GROUP = "feature-0000"


def bash(
    script: str, /, *arguments: str, environment: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "-c", script, "bash", *arguments],
        cwd=REPOSITORY,
        env={**os.environ, **(environment or {})},
        capture_output=True,
        text=True,
        check=False,
    )


def load_helper(name: str, /) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, HELPERS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestRestDeployables:
    def test_only_deployables_with_a_server_are_waited_for(self) -> None:
        components = {
            f"{SERVICE}-server-rest": {"kind": "service"},
            f"{SERVICE}-pool-executors": {"kind": "service"},
            f"{SERVICE}-job-purge": {"kind": "job"},
            "billing-pool-listeners": {"kind": "service"},
            "channels-server-rest": {"kind": "service"},
            "channels-pool-executors": {"kind": "service"},
        }

        result = bash(
            'source infrastructure/cli/provider/helpers/rest-deployables && rest_deployables "$1"',
            json.dumps(components),
        )

        assert result.returncode == 0
        assert result.stdout.split() == sorted(["channels", SERVICE])

    def test_a_deployable_with_two_servers_is_waited_for_once(self) -> None:
        components = {f"{SERVICE}-server-rest": {}, f"{SERVICE}-server-webhooks": {}}

        result = bash(
            'source infrastructure/cli/provider/helpers/rest-deployables && rest_deployables "$1"',
            json.dumps(components),
        )

        assert result.stdout.split() == [SERVICE]


class TestRefuseProduction:
    @pytest.mark.parametrize(
        "environment",
        [
            {"FEATURE_ENVIRONMENT": "", "AZURE_RESOURCE_GROUP": FEATURE_RESOURCE_GROUP, "DEPLOY_ENVIRONMENT": "x"},
            {
                "FEATURE_ENVIRONMENT": "issue1",
                "AZURE_RESOURCE_GROUP": FEATURE_RESOURCE_GROUP,
                "DEPLOY_ENVIRONMENT": "production",
            },
            {
                "FEATURE_ENVIRONMENT": "issue1",
                "AZURE_RESOURCE_GROUP": PRODUCTION_RESOURCE_GROUP,
                "DEPLOY_ENVIRONMENT": "issue1",
            },
        ],
    )
    def test_anything_that_points_at_production_is_refused(self, environment: dict[str, str]) -> None:
        result = bash(
            'source infrastructure/cli/provider/helpers/refuse-production && refuse_production "clear it"',
            environment={**environment, "PRODUCTION_RESOURCE_GROUP": PRODUCTION_RESOURCE_GROUP},
        )

        assert result.returncode == 1
        assert "Refusing to clear it" in result.stderr

    def test_a_feature_environment_is_let_through(self) -> None:
        result = bash(
            'source infrastructure/cli/provider/helpers/refuse-production && refuse_production "clear it"',
            environment={
                "FEATURE_ENVIRONMENT": "issue1",
                "AZURE_RESOURCE_GROUP": FEATURE_RESOURCE_GROUP,
                "DEPLOY_ENVIRONMENT": "issue1",
                "PRODUCTION_RESOURCE_GROUP": PRODUCTION_RESOURCE_GROUP,
            },
        )

        assert result.returncode == 0


class TestTaskPurge:
    def test_the_purge_names_exactly_the_entities_terraform_recorded(self) -> None:
        entities = {
            "queues": [f"issue1{SERVICE}-reindex", "issue1channels-deliver-push"],
            "subscriptions": [{"topic_name": "issue1events", "subscription_name": f"issue1{SERVICE}-on-entry-0"}],
        }

        result = bash(
            "source infrastructure/cli/provider/helpers/feature-task-entities"
            ' && task_queue_names "$1" && task_subscription_pairs "$1"',
            json.dumps(entities),
        )

        assert result.stdout.splitlines() == [
            f"issue1{SERVICE}-reindex,issue1channels-deliver-push",
            f"issue1events:issue1{SERVICE}-on-entry-0",
        ]

    def test_production_is_refused_before_anything_is_listed(self, tmp_path: Path) -> None:
        calls = tmp_path / "calls"
        for tool in ("az", "terraform"):
            stub = tmp_path / tool
            stub.write_text(f'#!/bin/bash\necho "{tool} $*" >> "{calls}"\n')
            stub.chmod(0o755)

        result = bash(
            str(CLEAR / "tasks"),
            environment={"FEATURE_ENVIRONMENT": "production", "PATH": f"{tmp_path}:{os.environ['PATH']}"},
        )

        assert result.returncode == 1
        assert "Refusing to purge task queues" in result.stderr
        assert not calls.exists()

    def test_an_environment_terraform_has_no_record_of_is_refused_rather_than_matched_by_prefix(
        self, tmp_path: Path
    ) -> None:
        calls = tmp_path / "calls"
        terraform = tmp_path / "terraform"
        terraform.write_text(f'#!/bin/bash\necho "terraform $*" >> "{calls}"\nexit 1\n')
        terraform.chmod(0o755)
        az = tmp_path / "az"
        az.write_text(f'#!/bin/bash\necho "az $*" >> "{calls}"\n')
        az.chmod(0o755)

        result = bash(
            str(CLEAR / "tasks"),
            environment={
                "FEATURE_ENVIRONMENT": "issue1",
                "PRODUCTION_RESOURCE_GROUP": PRODUCTION_RESOURCE_GROUP,
                "FEATURE_RESOURCE_GROUP": FEATURE_RESOURCE_GROUP,
                "PATH": f"{tmp_path}:{os.environ['PATH']}",
            },
        )

        assert result.returncode == 1
        assert "Terraform holds no record" in result.stderr
        assert "az " not in (calls.read_text() if calls.exists() else "")


class TestDatabaseDeletion:
    def test_the_environment_s_own_database_may_be_emptied(self) -> None:
        helper = load_helper("delete_feature_database")

        assert (
            helper.refusal(feature_environment="issue1", database_name=f"issue1{helper.DATABASE_NAME_SUFFIX}") is None
        )

    @pytest.mark.parametrize(
        ("feature_environment", "database_name"),
        [("issue1", "issue12{}"), ("issue1", "issue1{}2"), ("", "{}"), ("", "issue1{}")],
    )
    def test_any_other_database_is_refused(self, feature_environment: str, database_name: str) -> None:
        helper = load_helper("delete_feature_database")

        assert (
            helper.refusal(
                feature_environment=feature_environment,
                database_name=database_name.format(helper.DATABASE_NAME_SUFFIX),
            )
            is not None
        )

    def test_every_container_is_emptied_by_its_own_partition_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        helper = load_helper("delete_feature_database")
        containers: dict[str, tuple[dict[str, Any], list[dict[str, str]]]] = {
            "acme": (
                {"id": "acme", "partitionKey": {"paths": ["/partitionKey"]}},
                [{"id": "a", "partition_value": "org1"}],
            ),
            "leases": (
                {"id": "leases", "partitionKey": {"paths": ["/id"]}},
                [{"id": "lease", "partition_value": "lease"}],
            ),
        }
        queries: list[str] = []
        deleted: list[tuple[str, str, str]] = []

        class Container:
            def __init__(self, name: str) -> None:
                self.name = name

            def query_items(self, *, query: str, enable_cross_partition_query: bool) -> list[dict[str, str]]:
                assert enable_cross_partition_query
                queries.append(query)
                return containers[self.name][1]

            def delete_item(self, *, item: str, partition_key: str) -> None:
                deleted.append((self.name, item, partition_key))

        class Database:
            def list_containers(self) -> list[dict[str, Any]]:
                return [properties for properties, _ in containers.values()]

            def get_container_client(self, name: str) -> Container:
                return Container(name)

        def database(**_: str) -> Database:
            return Database()

        monkeypatch.setattr(helper, "database", database)

        helper.delete_feature_environment(
            feature_environment="issue1", database_name=f"issue1{helper.DATABASE_NAME_SUFFIX}", endpoint="https://x"
        )

        assert queries == [
            'SELECT c.id, c["partitionKey"] AS partition_value FROM c',
            'SELECT c.id, c["id"] AS partition_value FROM c',
        ]
        assert deleted == [("acme", "a", "org1"), ("leases", "lease", "lease")]


class TestTheProviderChoice:
    @pytest.mark.parametrize(("chosen", "expected"), [(None, "azure"), ("", "azure"), ("local", "local")])
    def test_an_explicit_provider_outlives_the_feature_environment(self, chosen: str | None, expected: str) -> None:
        environment = {key: value for key, value in os.environ.items() if key != "CLOUD_PROVIDER"}
        if chosen is not None:
            environment["CLOUD_PROVIDER"] = chosen

        result = subprocess.run(
            ["bash", "-c", 'source infrastructure/cli/provider/feature-environment && echo "$CLOUD_PROVIDER"'],
            cwd=REPOSITORY,
            env={**environment, "FEATURE_ENVIRONMENT": "issue1"},
            capture_output=True,
            text=True,
            check=False,
        )

        assert result.stdout.strip() == expected
