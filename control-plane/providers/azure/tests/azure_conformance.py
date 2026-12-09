import asyncio
import os
from collections.abc import Generator
from datetime import datetime
from typing import Any

import pytest
from azure.core.exceptions import ResourceNotFoundError

from control_plane.application.ports.documents import EXPIRY_FIELD, DocumentID
from control_plane.infrastructure.persistence.storage import BucketName
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider
from control_plane_provider_azure.clients import AzureClients
from control_plane_provider_azure.documents import PARTITION_KEY_FIELD, TIMESTAMP_FIELD, to_cosmos_id
from control_plane_provider_azure.provider import PROVIDER as AZURE_PROVIDER
from control_plane_provider_azure.settings import (
    BLOB_ACCOUNT_URL,
    COSMOS_DATABASE,
    COSMOS_ENDPOINT,
    KEY_VAULT_URI,
    SERVICE_BUS_NAMESPACE,
)
from tests.application.ports.conformance.providers import (
    CONFORMANCE_BUCKET,
    CONFORMANCE_SERVICE,
    ExpiryProbe,
    ProviderUnderTest,
)

COSMOS_VARIABLES = (COSMOS_ENDPOINT, COSMOS_DATABASE)
BLOB_VARIABLES = (BLOB_ACCOUNT_URL,)
SERVICE_BUS_VARIABLES = (SERVICE_BUS_NAMESPACE,)
KEY_VAULT_VARIABLES = (KEY_VAULT_URI,)
EXPIRY_TOLERANCE_SECONDS = 2


def install(entry: ProviderUnderTest, /) -> Generator[ProviderUnderTest]:
    if entry.skip_reason is not None:
        pytest.skip(f"{entry.name}: {entry.skip_reason}")

    set_cloud_provider(entry.factory())
    if entry.reset is not None:
        entry.reset()

    yield entry

    if entry.reset is not None:
        entry.reset()
    reset_cloud_provider()


def runtime_entry() -> ProviderUnderTest:
    return ProviderUnderTest(name="azure", factory=lambda: AZURE_PROVIDER, reset=reset_nothing)


def skip_reason_for(*variables: str) -> str | None:
    absent = [variable for variable in variables if not os.getenv(variable)]
    if len(absent) == 0:
        return None
    return f"no Azure estate reachable: {', '.join(absent)} not set"


def cosmos_entry() -> ProviderUnderTest:
    return ProviderUnderTest(
        name="azure",
        factory=lambda: AZURE_PROVIDER,
        reset=reset_cosmos,
        skip_reason=skip_reason_for(*COSMOS_VARIABLES),
        expiry_probe=ExpiryProbe(read_stored_expiry=cosmos_stored_expiry, is_native_expiry=cosmos_expiry_is_native),
    )


def blob_entry() -> ProviderUnderTest:
    return ProviderUnderTest(
        name="azure",
        factory=lambda: AZURE_PROVIDER,
        reset=reset_blobs,
        skip_reason=skip_reason_for(*BLOB_VARIABLES),
        supports_presigned_urls=user_delegation_signing_available(),
        presigned_urls_create_missing_objects=user_delegation_signing_available(),
    )


def service_bus_entry() -> ProviderUnderTest:
    return ProviderUnderTest(
        name="azure",
        factory=lambda: AZURE_PROVIDER,
        reset=reset_nothing,
        skip_reason=skip_reason_for(*SERVICE_BUS_VARIABLES),
    )


def key_vault_entry() -> ProviderUnderTest:
    return ProviderUnderTest(
        name="azure",
        factory=lambda: AZURE_PROVIDER,
        reset=reset_nothing,
        skip_reason=skip_reason_for(*KEY_VAULT_VARIABLES),
    )


def estate_entry() -> ProviderUnderTest:
    return ProviderUnderTest(
        name="azure",
        factory=lambda: AZURE_PROVIDER,
        reset=reset_nothing,
        skip_reason=skip_reason_for(*COSMOS_VARIABLES, *BLOB_VARIABLES, *SERVICE_BUS_VARIABLES, *KEY_VAULT_VARIABLES),
    )


def user_delegation_signing_available() -> bool:
    return not os.getenv("BLOB_ACCOUNT_KEY")


async def cosmos_stored_expiry(collection_id: str, document_id: DocumentID, /) -> object:
    items = [
        item
        async for item in AzureClients.container(CONFORMANCE_SERVICE.value).query_items(
            query=f"SELECT c.{EXPIRY_FIELD}, c.{TIMESTAMP_FIELD} FROM c WHERE c.id = @id",
            parameters=[{"name": "@id", "value": to_cosmos_id(document_type=collection_id, document_id=document_id)}],
        )
    ]
    return items[0] if items else None


def cosmos_expiry_is_native(stored: object, expires_at: datetime, /) -> bool:
    if not isinstance(stored, dict):
        return False
    item: dict[str, Any] = stored  # pyright: ignore[reportUnknownVariableType]
    seconds_to_live, written_at = item.get(EXPIRY_FIELD), item.get(TIMESTAMP_FIELD)
    if not isinstance(seconds_to_live, int) or isinstance(seconds_to_live, bool) or seconds_to_live <= 0:
        return False
    if not isinstance(written_at, int):
        return False
    return abs(written_at + seconds_to_live - expires_at.timestamp()) <= EXPIRY_TOLERANCE_SECONDS


def reset_nothing() -> None:
    AzureClients.reset()


def reset_cosmos() -> None:
    AzureClients.reset()
    asyncio.run(_empty_container())
    AzureClients.reset()


def reset_blobs() -> None:
    AzureClients.reset()
    asyncio.run(_empty_blob_container())
    AzureClients.reset()


async def _empty_container() -> None:
    container = AzureClients.container(CONFORMANCE_SERVICE.value)
    items = [item async for item in container.query_items(query=f"SELECT c.id, c.{PARTITION_KEY_FIELD} FROM c")]
    for item in items:
        await container.delete_item(item=item["id"], partition_key=item[PARTITION_KEY_FIELD])
    await AzureClients.cosmos().close()


async def _empty_blob_container() -> None:
    store = AZURE_PROVIDER.blob_store(service=CONFORMANCE_SERVICE, bucket=BucketName(CONFORMANCE_BUCKET))
    try:
        for filepath in await store.list():
            await store.delete(filepath=filepath)
    except ResourceNotFoundError:
        pass
    await AzureClients.blobs().close()
