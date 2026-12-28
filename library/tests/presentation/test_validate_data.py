import asyncio
import json
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest

from control_plane._testutils.users_client import FakeUsersClient
from control_plane.application.ports.users import Organization
from control_plane.domain.entities import Entity
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.providers.local.database import LocalDatabase
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.local.provider import LocalProvider
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider
from library.presentation import validate_data
from library.presentation.validate_data import (
    EXIT_CANNOT_RUN,
    EXIT_INVALID,
    EXIT_VALID,
    ServiceReport,
    UnknownServiceError,
    main,
    stored_aggregates,
    validate_service,
)
from tests._testutils.sample_service.domain.aggregates import Crate, Parcel
from tests._testutils.shelves_service.stock.domain.shelf import Shelf, ShelfID

SERVICE = "shelves"
SECRET = "stored-value-that-must-not-leak"
FIXTURES = Path(__file__).parent.parent / "_testutils"


class _DeployedProvider(LocalProvider):
    @property
    def name(self) -> str:
        return "deployed"


class _UnreachableUsersClient(FakeUsersClient):
    async def list_organizations(self) -> list[Organization]:
        raise ConnectionError("the identity provider refused")


class _StoredShelf(Entity[ShelfID]):
    organization_id: OrganizationID
    label: str | None
    neighbour_id: str | None


@pytest.fixture(autouse=True)
def _local_provider(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:  # pyright: ignore[reportUnusedFunction]
    monkeypatch.delenv("FEATURE_ENVIRONMENT", raising=False)
    monkeypatch.syspath_prepend(str(FIXTURES))
    LocalDatabase.clear()
    set_cloud_provider(LOCAL_PROVIDER)
    yield
    reset_cloud_provider()
    LocalDatabase.clear()


def test_stored_aggregates_reads_the_registry_of_a_layer_first_service() -> None:
    assert stored_aggregates(package="tests._testutils.sample_service") == [Parcel, Crate]


def test_stored_aggregates_reads_the_registry_of_a_module_first_service() -> None:
    assert stored_aggregates(package="shelves_service") == [Shelf]


def test_stored_aggregates_refuses_a_package_without_a_registry() -> None:
    with pytest.raises(UnknownServiceError):
        stored_aggregates(package="tests._testutils")


async def test_validate_service_counts_every_document_of_every_organization_named() -> None:
    await __store(label="kitchen", organization_id=__org())
    await __store(label="garage", organization_id=__org())
    await __store(label="attic", organization_id=__other_org())

    report = await __validate(organization_ids=[__org(), __other_org()])

    assert report.total_collections == 2
    assert report.total_records_validated == 3
    assert report.errors == []


async def test_validate_service_reports_a_document_that_no_longer_parses() -> None:
    await __store(label="kitchen", organization_id=__org())
    unlabelled = await __store(label=None, organization_id=__org())

    report = await __validate(organization_ids=[__org()])

    assert report.total_records_validated == 2
    assert [(error.table_name, error.organization_id, error.document_id) for error in report.errors] == [
        ("shelf", __org(), unlabelled)
    ]
    assert "label" in report.errors[0].error


async def test_validate_service_reads_the_organizations_the_identity_provider_lists_when_none_is_named() -> None:
    await __store(label="kitchen", organization_id=__org())
    await __store(label=None, organization_id=__other_org())

    report = await __validate(
        organization_ids=None, users_client=FakeUsersClient.with_organization(organization_id=__org())
    )

    assert report.total_records_validated == 1
    assert report.errors == []


async def test_validate_service_reads_the_feature_environment_it_is_given() -> None:
    await __store(label=None, organization_id=__org())

    report = await __validate(organization_ids=[__org()], feature_environment="issue1")

    assert report.total_collections == 0


def test_main_prints_one_json_line_and_exits_invalid_when_a_document_no_longer_parses(
    capsys: pytest.CaptureFixture[str],
) -> None:
    __store_now(label=None, organization_id=__org())

    exit_code = main(["--service", SERVICE, "--organization-id", __org()])

    lines = capsys.readouterr().out.splitlines()
    assert exit_code == EXIT_INVALID
    assert len(lines) == 1
    report: dict[str, Any] = json.loads(lines[0])
    assert (report["service"], report["total_collections"], report["total_records_validated"]) == (SERVICE, 1, 1)
    assert set(report["errors"][0]) == {"service", "table_name", "organization_id", "document_id", "error"}


async def test_validate_service_names_the_field_and_kind_of_failure_without_the_stored_value() -> None:
    await __store(label=None, organization_id=__org(), neighbour_id=SECRET)

    report = await __validate(organization_ids=[__org()])

    assert [error.error for error in report.errors] == ["label: string_type; neighbour_id: value_error"]


def test_main_never_prints_a_stored_value(capsys: pytest.CaptureFixture[str]) -> None:
    __store_now(label=SECRET, organization_id=__org(), neighbour_id=SECRET)

    exit_code = main(["--service", SERVICE, "--organization-id", __org()])

    captured = capsys.readouterr()
    assert exit_code == EXIT_INVALID
    assert len(captured.out.splitlines()) == 1
    assert SECRET not in captured.out
    assert SECRET not in captured.err


def test_main_exits_valid_when_every_document_parses(capsys: pytest.CaptureFixture[str]) -> None:
    __store_now(label="kitchen", organization_id=__org())

    exit_code = main(["--service", SERVICE, "--organization-id", __org()])

    assert exit_code == EXIT_VALID
    assert json.loads(capsys.readouterr().out)["errors"] == []


def test_main_exits_cannot_run_for_a_service_without_a_registry(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = main(["--service", "missing", "--organization-id", __org()])

    captured = capsys.readouterr()
    assert exit_code == EXIT_CANNOT_RUN
    assert captured.out == ""
    assert "missing" in captured.err


def test_main_validates_no_organization_on_the_local_provider_without_a_clerk_key(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(validate_data, "get_users_client", _UnreachableUsersClient)
    monkeypatch.delenv("CLERK_SECRET_KEY", raising=False)
    __store_now(label=None, organization_id=__org())

    exit_code = main(["--service", SERVICE])

    captured = capsys.readouterr()
    report: dict[str, Any] = json.loads(captured.out)
    assert exit_code == EXIT_VALID
    assert (report["total_collections"], report["total_records_validated"], report["errors"]) == (0, 0, [])
    assert "No organizations validated" in captured.err


def test_main_validates_the_organization_named_without_a_clerk_key(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CLERK_SECRET_KEY", raising=False)
    __store_now(label=None, organization_id=__org())

    exit_code = main(["--service", SERVICE, "--organization-id", __org()])

    assert exit_code == EXIT_INVALID
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(("provider", "clerk_key"), [(_DeployedProvider(), None), (LOCAL_PROVIDER, "placeholder")])
def test_main_cannot_run_when_the_organizations_it_needs_cannot_be_listed(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    provider: LocalProvider,
    clerk_key: str | None,
) -> None:
    monkeypatch.setattr(validate_data, "get_users_client", _UnreachableUsersClient)
    monkeypatch.delenv("CLERK_SECRET_KEY", raising=False)
    if clerk_key is not None:
        monkeypatch.setenv("CLERK_SECRET_KEY", clerk_key)
    set_cloud_provider(provider)

    exit_code = main(["--service", SERVICE])

    captured = capsys.readouterr()
    assert exit_code == EXIT_CANNOT_RUN
    assert captured.out == ""
    assert "the identity provider refused" in captured.err


async def __validate(
    *,
    organization_ids: list[OrganizationID] | None,
    users_client: FakeUsersClient | None = None,
    feature_environment: str = "",
) -> ServiceReport:
    return await validate_service(
        service=SERVICE,
        aggregates=[Shelf],
        organization_ids=organization_ids,
        provider=LOCAL_PROVIDER,
        users_client=users_client or FakeUsersClient(),
        feature_environment=feature_environment,
    )


async def __store(*, label: str | None, organization_id: OrganizationID, neighbour_id: str | None = None) -> str:
    store = LOCAL_PROVIDER.document_store(
        collection=Shelf.get_table_name(), model=_StoredShelf, partition_key_type=OrganizationID, service=SERVICE
    )
    shelf = _StoredShelf(id=ShelfID(), organization_id=organization_id, label=label, neighbour_id=neighbour_id)
    with store.connect_to_partition(organization_id) as organization_store:
        document_id = organization_store.to_document_id(shelf.id)
        await organization_store.set(document_id=document_id, document_data=shelf)
    return document_id


def __store_now(*, label: str | None, organization_id: OrganizationID, neighbour_id: str | None = None) -> None:
    asyncio.run(__store(label=label, organization_id=organization_id, neighbour_id=neighbour_id))


def __org() -> OrganizationID:
    return OrganizationID("org_shelves")


def __other_org() -> OrganizationID:
    return OrganizationID("org_other")
