import json
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from pydantic_core import to_jsonable_python
from pytest_mock import MockerFixture

from control_plane._testutils.deployables import a_service
from control_plane.application.idempotency import KeptResponse
from control_plane.infrastructure.idempotency import DocumentIdempotencyKeys
from control_plane.providers.local.database import LocalDatabase
from control_plane.providers.local.provider import PROVIDER as LOCAL_PROVIDER
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider

A_SERVICE = a_service()

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures/documents"
FIXED_TIME = datetime(2099, 1, 2, 3, 4, 5, tzinfo=UTC)
KEY_ID = "0" * 64


@pytest.fixture(autouse=True)
def _local_provider(mocker: MockerFixture) -> Generator[None]:  # pyright: ignore[reportUnusedFunction]
    mocker.patch("control_plane.infrastructure.idempotency.datetime", wraps=datetime).now.return_value = FIXED_TIME
    LocalDatabase.clear()
    set_cloud_provider(LOCAL_PROVIDER)
    yield
    reset_cloud_provider()
    LocalDatabase.clear()


def test_keys_default_to_the_running_service_and_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SERVICE", A_SERVICE)
    monkeypatch.setenv("FEATURE_ENVIRONMENT", "issue1")

    assert DocumentIdempotencyKeys().collection_id == f"issue1{A_SERVICE}_idempotency_keys"


async def test_a_kept_response_matches_the_golden_document() -> None:
    keys = DocumentIdempotencyKeys(service=A_SERVICE, feature_environment="")

    await keys.keep(
        KEY_ID, response=KeptResponse(status_code=200, body=b'{"invited":1}', media_type="application/json")
    )

    assert __canonical(__stored(keys.collection_id)) == __canonical(
        json.loads((FIXTURES / "idempotency_key.json").read_text())
    )


def __stored(collection_id: str, /) -> dict[str, Any]:
    document = LocalDatabase.read(collection_id=collection_id, document_id=KEY_ID)
    assert document is not None
    return {key: value for key, value in document.data.items() if key != "_subcollection_metadata"}


def __canonical(document: Any, /) -> bytes:
    return (json.dumps(to_jsonable_python(document), indent=2, sort_keys=True) + "\n").encode()
