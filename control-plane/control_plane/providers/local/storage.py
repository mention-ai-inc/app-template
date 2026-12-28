import hashlib
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any, Literal, cast

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from control_plane.domain.value_objects.common import PresignedURL
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.infrastructure.persistence.storage import ObjectNotFoundError
from control_plane.providers.local.state import LocalState, private_state

SIGNING_ALGORITHM = "RS256"
SELECT_SIGNING_KEY = "SELECT private_key_pem FROM signing_keys WHERE identity = ?"


@dataclass
class LocalBlobStore:
    bucket: str
    open_state: Callable[[], LocalState] = field(default_factory=private_state)

    @staticmethod
    def org_prefix(organization_id: OrganizationID) -> str:
        return f"orgs/{organization_id}/"

    def get_path_to_blob(self, *, organization_id: OrganizationID, document_id: str, field_id: str) -> str:
        return f"{self.org_prefix(organization_id)}blobs/{document_id}/{field_id}.blob"

    def get_legacy_path_to_blob(self, *, document_id: str, field_id: str) -> str:
        return f"blobs/{document_id}/{field_id}.blob"

    async def exists(self, *, filepath: str) -> bool:
        return self.__column("saved_at", filepath=filepath) is not None

    async def insert(self, *, filepath: str, content: bytes) -> None:
        with self.open_state().transaction() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO blobs (bucket, path, content, saved_at) VALUES (?, ?, ?, ?)",
                (self.bucket, filepath, content, datetime.now(UTC).timestamp()),
            )

    async def get(self, *, filepath: str) -> bytes:
        content = self.__column("content", filepath=filepath)
        if content is None:
            raise ObjectNotFoundError(filepath)
        return content

    async def get_saved_at(self, *, filepath: str) -> datetime:
        saved_at = self.__column("saved_at", filepath=filepath)
        if saved_at is None:
            raise ObjectNotFoundError(filepath)
        return datetime.fromtimestamp(saved_at, UTC)

    async def delete(self, *, filepath: str) -> None:
        with self.open_state().transaction() as connection:
            deleted = connection.execute(
                "DELETE FROM blobs WHERE bucket = ? AND path = ?", (self.bucket, filepath)
            ).rowcount
        if deleted == 0:
            raise ObjectNotFoundError(filepath)

    async def delete_all_under(self, *, prefix: str) -> None:
        with self.open_state().transaction() as connection:
            connection.execute(
                "DELETE FROM blobs WHERE bucket = ? AND substr(path, 1, ?) = ?", (self.bucket, len(prefix), prefix)
            )

    async def list(self, *, prefix: str = "") -> list[str]:
        with self.open_state().connect() as connection:
            rows = connection.execute(
                "SELECT path FROM blobs WHERE bucket = ? AND substr(path, 1, ?) = ? ORDER BY path",
                (self.bucket, len(prefix), prefix),
            ).fetchall()
        return [path for (path,) in rows]

    def clear(self) -> None:
        with self.open_state().transaction() as connection:
            connection.execute("DELETE FROM blobs WHERE bucket = ?", (self.bucket,))

    async def get_presigned_url(
        self, *, filepath: str, expiration: int, content_type: str, method: Literal["GET", "PUT"]
    ) -> PresignedURL:
        with self.open_state().transaction() as connection:
            connection.execute(
                "INSERT INTO blobs (bucket, path, content, saved_at) VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (self.bucket, filepath, b"", datetime.now(UTC).timestamp()),
            )
        signature = hashlib.sha256(f"{self.bucket}/{filepath}/{method}/{expiration}".encode()).hexdigest()
        return PresignedURL(
            f"https://local.invalid/{self.bucket}/{filepath}"
            f"?method={method}&content_type={content_type}&expires_in={expiration}&signature={signature}"
        )

    def __column(self, column: Literal["content", "saved_at"], /, *, filepath: str) -> Any:
        with self.open_state().connect() as connection:
            row = connection.execute(
                f"SELECT {column} FROM blobs WHERE bucket = ? AND path = ?", (self.bucket, filepath)
            ).fetchone()
        return None if row is None else row[0]


@dataclass
class LocalSecretStore:
    secrets: dict[str, str] = field(default_factory=dict[str, str])

    async def access_secret_version(self, *, secret_id: str, version_id: str = "latest") -> str:
        return self.secrets.get(secret_id, f"local-secret-{secret_id}-{version_id}")


@dataclass
class LocalIdentity:
    open_state: Callable[[], LocalState] = field(default_factory=private_state)

    def service_identity(self, *, service: str) -> str:
        return f"{service}@local.invalid"

    async def sign_jwt(self, *, identity: str, payload: dict[str, Any]) -> str:
        signing_key = self.__signing_key(identity)
        return jwt.encode(
            {**payload, "iss": identity},
            signing_key,
            algorithm=SIGNING_ALGORITHM,
            headers={"kid": _key_id(signing_key.public_key())},
        )

    async def id_token(self, *, identity: str, audience: str) -> str:
        return await self.sign_jwt(identity=identity, payload={"aud": audience})

    async def verifying_keys(self, *, identity: str, refresh: bool = False) -> dict[str, str]:  # noqa: ARG002
        public_key = self.__signing_key(identity).public_key()
        return {_key_id(public_key): _public_key_pem(public_key)}

    def __signing_key(self, identity: str, /) -> rsa.RSAPrivateKey:
        with self.open_state().connect() as connection:
            row = connection.execute(SELECT_SIGNING_KEY, (identity,)).fetchone()
        if row is None:
            generated = _new_private_key_pem()
            with self.open_state().transaction() as connection:
                connection.execute(
                    "INSERT INTO signing_keys (identity, private_key_pem) VALUES (?, ?) ON CONFLICT DO NOTHING",
                    (identity, generated),
                )
                row = connection.execute(SELECT_SIGNING_KEY, (identity,)).fetchone()
        return _signing_key(row[0])


def _new_private_key_pem() -> str:
    return (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
        .decode()
    )


@lru_cache
def _signing_key(private_key_pem: str, /) -> rsa.RSAPrivateKey:
    return cast(rsa.RSAPrivateKey, serialization.load_pem_private_key(private_key_pem.encode(), password=None))


def _public_key_pem(public_key: rsa.RSAPublicKey, /) -> str:
    return public_key.public_bytes(
        encoding=serialization.Encoding.PEM, format=serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()


def _key_id(public_key: rsa.RSAPublicKey, /) -> str:
    return hashlib.sha256(_public_key_pem(public_key).encode()).hexdigest()[:16]


@dataclass
class LocalRuntimeContext:
    deployment_id: str = "local"
    region: str = "local"

    def get_deployment_id(self) -> str:
        return self.deployment_id

    def get_region(self) -> str:
        return self.region

    def scope_resource_name(self, resource_name: str, /) -> str:
        return os.getenv("FEATURE_ENVIRONMENT", "") + resource_name

    def request_trace_id(
        self,
        headers: Mapping[str, str],  # noqa: ARG002
        /,
    ) -> str | None:
        return None
