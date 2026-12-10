from collections.abc import Callable
from typing import Any

from control_plane.providers.local.jobs import LocalJobRunner
from tests.server.conftest import STAFF_EMAIL, FakeAuditPublisher, launches


async def test_seed_run_launches_job_with_cli_args(
    client_factory: Callable[..., Any], job_runner: LocalJobRunner
) -> None:
    async with client_factory() as client:
        response = await client.post("/seed/runs", json={"organization_id": "org_seed"})

    assert response.status_code == 200
    assert response.json()["execution_id"].startswith("testadmin-j-seed-")
    assert launches(job_runner) == [
        {
            "job_name": "testadmin-j-seed",
            "args": ["run", "--organization-id", "org_seed", "--requested-by", STAFF_EMAIL],
        }
    ]


async def test_seed_run_without_organization_lets_the_job_create_one(
    client_factory: Callable[..., Any], job_runner: LocalJobRunner
) -> None:
    async with client_factory() as client:
        response = await client.post("/seed/runs", json={})

    assert response.status_code == 200
    assert launches(job_runner)[0]["args"] == ["run", "--requested-by", STAFF_EMAIL]


async def test_seed_run_leaves_the_audit_record_to_the_job(
    client_factory: Callable[..., Any], publisher: FakeAuditPublisher
) -> None:
    async with client_factory() as client:
        await client.post("/seed/runs", json={"organization_id": "org_seed"})

    assert [event for event in publisher.saved if event.resource_id == "seed.run"] == []
