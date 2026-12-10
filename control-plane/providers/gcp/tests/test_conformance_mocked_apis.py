import base64
import json
from collections.abc import Generator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID
from jwt.algorithms import ECAlgorithm

from control_plane_provider_gcp import identity as gcp_identity
from control_plane_provider_gcp import operators
from control_plane_provider_gcp.cloud.base import AuthenticatedClient
from control_plane_provider_gcp.cloud.constants import FEATURE_PROJECT_ID
from control_plane_provider_gcp.cloud.project import get_project_id
from control_plane_provider_gcp.identity import SERVICE_ACCOUNT_KEYS_URL
from control_plane_provider_gcp.operators import IAP_ASSERTION_HEADER, IAP_ISSUER
from control_plane_provider_gcp.provider import GcpProvider
from tests.application.ports.conformance.providers import ProviderUnderTest, RecordedMessage
from tests.application.ports.conformance.test_event_bus import (
    TestDeliveredAttributes,
    TestPublishing,
    TestWhatReachesTheTopic,
)
from tests.application.ports.conformance.test_identity import TestServiceIdentity, TestSignedTokens, TestVerifyingKeys
from tests.application.ports.conformance.test_job_runner import test_outside_a_job_there_is_no_current_execution
from tests.application.ports.conformance.test_operator_auth import (
    test_a_signed_in_operator_comes_back_identified,
    test_an_unauthenticated_caller_is_refused,
    test_the_caller_identity_is_a_non_empty_string,
    test_the_same_headers_identify_the_same_operator,
)
from tests.application.ports.conformance.test_runtime_context import (
    test_a_scoped_resource_name_carries_the_feature_environment,
    test_a_scoped_resource_name_keeps_the_resource_name,
    test_scoping_is_stable_across_calls,
    test_the_deployment_id_is_a_non_empty_string,
    test_the_region_is_a_non_empty_string,
)
from tests.application.ports.conformance.test_secret_store import (
    test_accessing_a_secret_version_returns_a_string,
    test_an_explicit_version_is_accepted,
)

SIGNING_KEY_ID = "conformance-signing-key"
IAP_KEY_ID = "conformance-iap-key"
IAP_AUDIENCE = "/projects/000000000002/global/backendServices/1234567890"
OPERATOR_EMAIL = "operator@conformance.invalid"
CALLER_ACCOUNT = f"conformance-caller@{FEATURE_PROJECT_ID}.iam.gserviceaccount.com"
SIGN_JWT_SUFFIX = ":signJwt"
GENERATE_ID_TOKEN_SUFFIX = ":generateIdToken"
PUBLISH_SUFFIX = ":publish"
ACCESS_SUFFIX = ":access"


@dataclass
class FakeGoogleApis:
    signing_key: rsa.RSAPrivateKey = field(
        default_factory=lambda: rsa.generate_private_key(public_exponent=65537, key_size=2048)
    )
    iap_key: ec.EllipticCurvePrivateKey = field(default_factory=lambda: ec.generate_private_key(ec.SECP256R1()))
    published: list[RecordedMessage] = field(default_factory=list[RecordedMessage])
    next_message_id: int = 0

    def clear(self) -> None:
        self.published.clear()

    def post(self, path: str, body: dict[str, Any], /) -> httpx.Response:
        request = httpx.Request("POST", path)
        if path.endswith(SIGN_JWT_SUFFIX):
            signed = jwt.encode(
                json.loads(body["payload"]), self.signing_key, algorithm="RS256", headers={"kid": SIGNING_KEY_ID}
            )
            return httpx.Response(200, json={"keyId": SIGNING_KEY_ID, "signedJwt": signed}, request=request)
        if path.endswith(GENERATE_ID_TOKEN_SUFFIX):
            account = path.removeprefix("/").removesuffix(GENERATE_ID_TOKEN_SUFFIX)
            now = datetime.now(UTC)
            token = jwt.encode(
                {"iss": "https://accounts.google.com", "aud": body["audience"], "email": account, "iat": now},
                self.signing_key,
                algorithm="RS256",
                headers={"kid": SIGNING_KEY_ID},
            )
            return httpx.Response(200, json={"token": token}, request=request)
        if path.endswith(PUBLISH_SUFFIX):
            topic_name = path.removesuffix(PUBLISH_SUFFIX).rsplit("/", 1)[-1]
            message_ids: list[str] = []
            for message in body["messages"]:
                self.next_message_id += 1
                message_id = str(self.next_message_id)
                message_ids.append(message_id)
                self.published.append(
                    RecordedMessage(
                        topic_name=topic_name,
                        data=message["data"],
                        attributes=dict(message.get("attributes", {})),
                        message_id=message_id,
                    )
                )
            return httpx.Response(200, json={"messageIds": message_ids}, request=request)
        return httpx.Response(404, request=request)

    def get(self, path: str, /) -> httpx.Response:
        request = httpx.Request("GET", path)
        if path.endswith(ACCESS_SUFFIX):
            secret_id = path.split("/secrets/", 1)[1].split("/", 1)[0]
            data = base64.b64encode(f"value of {secret_id}".encode()).decode()
            return httpx.Response(200, json={"payload": {"data": data}}, request=request)
        return httpx.Response(404, request=request)

    def service_account_keys(self, url: str, /) -> httpx.Response:
        if not url.startswith(f"{SERVICE_ACCOUNT_KEYS_URL}/"):
            return httpx.Response(404, json={})
        account = url.removeprefix(f"{SERVICE_ACCOUNT_KEYS_URL}/")
        return httpx.Response(200, json={SIGNING_KEY_ID: _self_signed_certificate(self.signing_key, account)})

    def iap_signing_keys(self) -> dict[str, Any]:
        jwk = json.loads(ECAlgorithm.to_jwk(self.iap_key.public_key()))
        return {IAP_KEY_ID: {**jwk, "kid": IAP_KEY_ID, "alg": "ES256"}}

    def operator_headers(self) -> dict[str, str]:
        now = datetime.now(UTC)
        assertion = jwt.encode(
            {
                "iss": IAP_ISSUER,
                "aud": IAP_AUDIENCE,
                "iat": now - timedelta(seconds=30),
                "exp": now + timedelta(minutes=10),
                "sub": "accounts.google.com:conformance",
                "email": OPERATOR_EMAIL,
            },
            self.iap_key,
            algorithm="ES256",
            headers={"kid": IAP_KEY_ID},
        )
        return {IAP_ASSERTION_HEADER: assertion}


GOOGLE_APIS = FakeGoogleApis()


def _recorded_messages() -> list[RecordedMessage]:
    return list(GOOGLE_APIS.published)


def _delivered_messages() -> list[bytes]:
    published_at = datetime.now(UTC).isoformat()
    return [
        json.dumps(
            {
                "message": {
                    "data": published.data,
                    "attributes": published.attributes,
                    "messageId": published.message_id,
                    "message_id": published.message_id,
                    "publishTime": published_at,
                    "publish_time": published_at,
                },
                "subscription": f"projects/{FEATURE_PROJECT_ID}/subscriptions/{published.topic_name}-conformance",
            }
        ).encode()
        for published in GOOGLE_APIS.published
    ]


MOCKED_GOOGLE_APIS = ProviderUnderTest(
    name="gcp-mocked-google-apis",
    factory=GcpProvider,
    reset=GOOGLE_APIS.clear,
    recorded_messages=_recorded_messages,
    delivered_messages=_delivered_messages,
    operator_headers=GOOGLE_APIS.operator_headers,
)

pytestmark = pytest.mark.parametrize(
    "provider_under_test", [MOCKED_GOOGLE_APIS], ids=[MOCKED_GOOGLE_APIS.name], indirect=True
)


@pytest.fixture(autouse=True)
def google_apis(monkeypatch: pytest.MonkeyPatch) -> Generator[FakeGoogleApis]:
    async def post(
        self: AuthenticatedClient,  # noqa: ARG001
        path: str,
        *,
        json: dict[str, Any] | None = None,
        **kwargs: Any,  # noqa: ARG001
    ) -> httpx.Response:
        return GOOGLE_APIS.post(path, json or {})

    async def get(self: AuthenticatedClient, path: str, **kwargs: Any) -> httpx.Response:  # noqa: ARG001
        return GOOGLE_APIS.get(path)

    def fetch_service_account_keys(url: str, **kwargs: Any) -> httpx.Response:  # noqa: ARG001
        return GOOGLE_APIS.service_account_keys(url)

    async def fetch_iap_signing_keys() -> dict[str, Any]:
        return GOOGLE_APIS.iap_signing_keys()

    class CallerCredentials:
        service_account_email = CALLER_ACCOUNT

    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", FEATURE_PROJECT_ID)
    monkeypatch.delenv("FEATURE_ENVIRONMENT", raising=False)
    monkeypatch.setattr(AuthenticatedClient, "post", post)
    monkeypatch.setattr(AuthenticatedClient, "get", get)
    monkeypatch.setattr(httpx, "get", fetch_service_account_keys)
    monkeypatch.setattr(operators, "_fetch_signing_keys", fetch_iap_signing_keys)
    monkeypatch.setattr(operators, "_audience", IAP_AUDIENCE)
    monkeypatch.setattr(operators.google.auth, "default", lambda: (CallerCredentials(), FEATURE_PROJECT_ID))
    get_project_id.cache_clear()
    gcp_identity._fetch_service_account_keys.cache_clear()  # pyright: ignore[reportPrivateUsage]
    yield GOOGLE_APIS
    operators.reset_iap_cache()
    get_project_id.cache_clear()
    gcp_identity._fetch_service_account_keys.cache_clear()  # pyright: ignore[reportPrivateUsage]


def _self_signed_certificate(key: rsa.RSAPrivateKey, account: str, /) -> str:
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, account)])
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


__all__ = [
    "TestDeliveredAttributes",
    "TestPublishing",
    "TestServiceIdentity",
    "TestSignedTokens",
    "TestVerifyingKeys",
    "TestWhatReachesTheTopic",
    "test_a_scoped_resource_name_carries_the_feature_environment",
    "test_a_scoped_resource_name_keeps_the_resource_name",
    "test_a_signed_in_operator_comes_back_identified",
    "test_accessing_a_secret_version_returns_a_string",
    "test_an_explicit_version_is_accepted",
    "test_an_unauthenticated_caller_is_refused",
    "test_scoping_is_stable_across_calls",
    "test_the_caller_identity_is_a_non_empty_string",
    "test_the_deployment_id_is_a_non_empty_string",
    "test_outside_a_job_there_is_no_current_execution",
    "test_the_region_is_a_non_empty_string",
    "test_the_same_headers_identify_the_same_operator",
]
