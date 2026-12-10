import base64
import json
from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from control_plane._testutils.deployables import a_service
from control_plane.domain.value_objects.common import App
from control_plane.presentation.auth.tokens import verified_identity_claims
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider
from control_plane_provider_gcp import identity as gcp_identity
from control_plane_provider_gcp.cloud.base import AuthenticatedClient
from control_plane_provider_gcp.cloud.constants import FEATURE_PROJECT_ID, FEATURE_PROJECT_NUMBER, REGION
from control_plane_provider_gcp.cloud.iam import IAM
from control_plane_provider_gcp.cloud.project import get_project_id
from control_plane_provider_gcp.cloud.tasks import Tasks
from control_plane_provider_gcp.identity import SERVICE_ACCOUNT_KEYS_URL, GcpIdentity
from control_plane_provider_gcp.provider import GcpProvider

APP = "inbox"
TASK = "deliver"
FEATURE_ENVIRONMENT = "issue7"
KEY_ID = "app-key"
APP_ACCOUNT = f"{FEATURE_ENVIRONMENT}{APP}-a@{FEATURE_PROJECT_ID}.iam.gserviceaccount.com"
SERVICE_ACCOUNT = f"{FEATURE_ENVIRONMENT}{a_service()}-s@{FEATURE_PROJECT_ID}.iam.gserviceaccount.com"
QUEUE = f"{FEATURE_ENVIRONMENT}{APP}-{TASK}-0a1b2c3d"


@pytest.fixture
def signing_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def estate(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    monkeypatch.setattr(App, "includes", classmethod(_includes_only_the_app))
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", FEATURE_PROJECT_ID)
    monkeypatch.setenv("FEATURE_ENVIRONMENT", FEATURE_ENVIRONMENT)
    monkeypatch.setenv("EXECUTOR_POOLS_JSON", json.dumps({f"{APP}:{TASK}": "delivery"}))
    monkeypatch.setenv("CLOUD_TASKS_QUEUES_JSON", json.dumps({f"{APP}:{TASK}": QUEUE}))
    get_project_id.cache_clear()
    gcp_identity._fetch_service_account_keys.cache_clear()  # pyright: ignore[reportPrivateUsage]
    yield
    get_project_id.cache_clear()
    gcp_identity._fetch_service_account_keys.cache_clear()  # pyright: ignore[reportPrivateUsage]


@pytest.fixture
def iam(monkeypatch: pytest.MonkeyPatch, signing_key: rsa.RSAPrivateKey) -> list[str]:
    signed_by: list[str] = []
    certificate = _self_signed_certificate(signing_key)

    async def sign_jwt(
        self: AuthenticatedClient,  # noqa: ARG001
        path: str,
        *,
        json: dict[str, Any] | None = None,
        **kwargs: Any,  # noqa: ARG001
    ) -> httpx.Response:
        account = path.removeprefix("/").removesuffix(":signJwt")
        signed_by.append(account)
        payload = _claims_of((json or {})["payload"])
        signed = jwt.encode(payload, signing_key, algorithm="RS256", headers={"kid": KEY_ID})
        return httpx.Response(
            200, json={"keyId": KEY_ID, "signedJwt": signed}, request=httpx.Request("POST", f"{IAM.BASE_URL}{path}")
        )

    def fetch_keys(url: str, **kwargs: Any) -> httpx.Response:  # noqa: ARG001
        if url == f"{SERVICE_ACCOUNT_KEYS_URL}/{APP_ACCOUNT}":
            return httpx.Response(200, json={KEY_ID: certificate})
        return httpx.Response(404, json={})

    monkeypatch.setattr(AuthenticatedClient, "post", sign_jwt)
    monkeypatch.setattr(httpx, "get", fetch_keys)
    return signed_by


@pytest.fixture
def cloud_tasks(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    accepted: list[tuple[str, dict[str, Any]]] = []

    async def create_task(
        self: AuthenticatedClient,  # noqa: ARG001
        path: str,
        *,
        json: dict[str, Any] | None = None,
        **kwargs: Any,  # noqa: ARG001
    ) -> httpx.Response:
        accepted.append((path, (json or {})["task"]))
        return httpx.Response(200, json=(json or {})["task"], request=httpx.Request("POST", f"{Tasks.BASE_URL}{path}"))

    monkeypatch.setattr(AuthenticatedClient, "post", create_task)
    return accepted


@pytest.fixture
def installed_provider() -> Generator[None]:
    set_cloud_provider(GcpProvider())
    yield
    reset_cloud_provider()


def test_an_app_s_identity_is_its_app_service_account() -> None:
    gcp = GcpIdentity()

    assert gcp.service_identity(service=APP) == APP_ACCOUNT
    assert gcp.service_identity(service=a_service()) == SERVICE_ACCOUNT


def test_a_command_for_an_app_is_addressed_to_the_app_s_pool() -> None:
    url = Tasks().get_url(handled_by=APP, task=TASK)

    assert url == (
        f"https://{FEATURE_ENVIRONMENT}{APP}-p-delivery-{FEATURE_PROJECT_NUMBER}.{REGION}.run.app/commands/{TASK}"
    )


async def test_a_task_for_an_app_goes_to_its_queue_as_the_app_s_service_account(
    cloud_tasks: list[tuple[str, dict[str, Any]]],
) -> None:
    await Tasks().add_task(handled_by=APP, task=TASK, body={"message": 1})

    [(path, task)] = cloud_tasks
    assert path == f"/projects/{FEATURE_PROJECT_ID}/locations/{REGION}/queues/{QUEUE}/tasks"
    assert task["httpRequest"]["oidcToken"]["serviceAccountEmail"] == APP_ACCOUNT
    assert json.loads(base64.b64decode(task["httpRequest"]["body"])) == {"message": 1}


@pytest.mark.usefixtures("installed_provider")
async def test_a_token_an_app_signs_verifies_against_the_app_s_keys(iam: list[str]) -> None:
    gcp = GcpIdentity()
    app_identity = gcp.service_identity(service=APP)
    issued_at = datetime.now(UTC)
    token = await gcp.sign_jwt(
        identity=app_identity,
        payload={
            "iss": app_identity,
            "aud": "billing",
            "iat": int(issued_at.timestamp()),
            "exp": int((issued_at + timedelta(minutes=5)).timestamp()),
        },
    )

    claims = await verified_identity_claims(token, issuers=[app_identity], audience="billing")

    assert iam == [APP_ACCOUNT]
    assert claims["iss"] == APP_ACCOUNT


def _includes_only_the_app(_: type[App], name: str, /) -> bool:
    return name == APP


def _claims_of(payload: str, /) -> dict[str, Any]:
    return json.loads(payload)


def _self_signed_certificate(key: rsa.RSAPrivateKey, /) -> str:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, APP_ACCOUNT)])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .sign(key, hashes.SHA256())
    )
    return certificate.public_bytes(serialization.Encoding.PEM).decode()
