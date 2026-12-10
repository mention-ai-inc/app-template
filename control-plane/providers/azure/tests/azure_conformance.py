import asyncio
import base64
import json
import os
from collections.abc import Generator
from datetime import datetime
from typing import Any

import pytest
from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.cosmos import PartitionKey
from local_key_vault import LocalCredential, LocalKeyVault

from control_plane.application.ports.documents import EXPIRY_FIELD, DocumentID
from control_plane.domain.value_objects.common import Service
from control_plane.infrastructure.persistence.storage import SERVICE_BUCKETS, BucketName
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider
from control_plane_provider_azure import identity as identity_module
from control_plane_provider_azure.clients import AzureClients
from control_plane_provider_azure.documents import PARTITION_KEY_FIELD, TIMESTAMP_FIELD, to_cosmos_id
from control_plane_provider_azure.operators import CLIENT_PRINCIPAL_HEADER
from control_plane_provider_azure.provider import PROVIDER as AZURE_PROVIDER
from control_plane_provider_azure.settings import (
    BLOB_ACCOUNT_KEY,
    BLOB_ACCOUNT_URL,
    COSMOS_DATABASE,
    COSMOS_ENDPOINT,
    COSMOS_KEY,
    KEY_VAULT_URI,
    SERVICE_BUS_NAMESPACE,
    SERVICE_BUS_QUEUES_JSON,
    route_key,
)
from tests.application.ports.conformance.providers import (
    CONFORMANCE_BUCKET,
    CONFORMANCE_SERVICE,
    ExpiryProbe,
    ProviderUnderTest,
)
from tests.application.ports.conformance.test_task_queue import OTHER_HANDLER, SERVICE, TASK

COSMOS_VARIABLES = (COSMOS_ENDPOINT, COSMOS_DATABASE)
BLOB_VARIABLES = (BLOB_ACCOUNT_URL,)
SERVICE_BUS_VARIABLES = (SERVICE_BUS_NAMESPACE,)
KEY_VAULT_VARIABLES = (KEY_VAULT_URI,)
EXPIRY_TOLERANCE_SECONDS = 2
CONFORMANCE_TASKS = ((SERVICE, TASK), (SERVICE, "summarize"), (OTHER_HANDLER, TASK))
CONFORMANCE_QUEUES_JSON = json.dumps(
    {route_key(deployable=handler, name=task): f"{handler}-{task}" for handler, task in CONFORMANCE_TASKS}
)
OPERATOR_OBJECT_ID = "00000000-0000-0000-0000-0000000000aa"
OPERATOR_EMAIL = "operator@acme.example.com"
LOCAL_KEY_VAULT = LocalKeyVault()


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


def service_bus_queues(monkeypatch: pytest.MonkeyPatch, /) -> None:
    monkeypatch.setenv(SERVICE_BUS_QUEUES_JSON, CONFORMANCE_QUEUES_JSON)


def identity_entry(monkeypatch: pytest.MonkeyPatch, /) -> ProviderUnderTest:
    if os.getenv(KEY_VAULT_URI):
        return key_vault_entry()

    monkeypatch.setattr(AzureClients, "keys", lambda: LOCAL_KEY_VAULT)
    monkeypatch.setattr(AzureClients, "credential", LocalCredential)
    monkeypatch.setattr(identity_module, "CryptographyClient", LOCAL_KEY_VAULT.cryptography_client)
    return ProviderUnderTest(name="azure", factory=lambda: AZURE_PROVIDER, reset=LOCAL_KEY_VAULT.clear)


def operator_entry(monkeypatch: pytest.MonkeyPatch, /) -> ProviderUnderTest:
    monkeypatch.setattr(AzureClients, "credential", LocalCredential)
    return ProviderUnderTest(name="azure", factory=lambda: AZURE_PROVIDER, operator_headers=easy_auth_headers)


def easy_auth_headers() -> dict[str, str]:
    principal = {
        "auth_typ": "aad",
        "claims": [
            {"typ": "http://schemas.microsoft.com/identity/claims/objectidentifier", "val": OPERATOR_OBJECT_ID},
            {"typ": "preferred_username", "val": OPERATOR_EMAIL},
        ],
    }
    return {CLIENT_PRINCIPAL_HEADER: base64.b64encode(json.dumps(principal).encode()).decode()}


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
    return not os.getenv(BLOB_ACCOUNT_KEY)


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


async def _create_emulator_containers() -> None:
    database = await AzureClients.cosmos().create_database_if_not_exists(id=os.environ[COSMOS_DATABASE])
    for service in Service:
        await database.create_container_if_not_exists(
            id=service.value, partition_key=PartitionKey(path=f"/{PARTITION_KEY_FIELD}", kind="Hash"), default_ttl=-1
        )


async def _empty_container() -> None:
    if os.getenv(COSMOS_KEY):
        await _create_emulator_containers()
    container = AzureClients.container(CONFORMANCE_SERVICE.value)
    items = [item async for item in container.query_items(query=f"SELECT c.id, c.{PARTITION_KEY_FIELD} FROM c")]
    for item in items:
        await container.delete_item(item=item["id"], partition_key=item[PARTITION_KEY_FIELD])
    await AzureClients.cosmos().close()


async def _create_emulator_blob_containers() -> None:
    for service, buckets in SERVICE_BUCKETS.items():
        for bucket in buckets:
            store = AZURE_PROVIDER.blob_store(service=service, bucket=bucket)
            try:
                await AzureClients.blobs().create_container(store.container_name)
            except ResourceExistsError:
                pass


async def _empty_blob_container() -> None:
    if os.getenv(BLOB_ACCOUNT_KEY):
        await _create_emulator_blob_containers()
    store = AZURE_PROVIDER.blob_store(service=CONFORMANCE_SERVICE, bucket=BucketName(CONFORMANCE_BUCKET))
    try:
        for filepath in await store.list():
            await store.delete(filepath=filepath)
    except ResourceNotFoundError:
        pass
    await AzureClients.blobs().close()
