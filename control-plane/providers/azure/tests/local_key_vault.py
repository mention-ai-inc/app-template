import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Self

import jwt
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa, utils

ACCESS_TOKEN_SECRET = "local-key-vault-access-token-secret-0000"
ACCESS_TOKEN_SUBJECT = "conformance@acme.example.com"


def _to_bytes(value: int, /) -> bytes:
    return value.to_bytes((value.bit_length() + 7) // 8, "big")


@dataclass(frozen=True)
class LocalKeyProperties:
    version: str
    enabled: bool = True


@dataclass(frozen=True)
class LocalJsonWebKey:
    n: bytes
    e: bytes


@dataclass(frozen=True)
class LocalKey:
    name: str
    properties: LocalKeyProperties
    key: LocalJsonWebKey


@dataclass(frozen=True)
class LocalSignature:
    signature: bytes


@dataclass(frozen=True)
class LocalAccessToken:
    token: str
    expires_on: int


@dataclass
class LocalKeyVault:
    private_keys: dict[str, rsa.RSAPrivateKey] = field(default_factory=dict[str, rsa.RSAPrivateKey])
    versions: dict[str, str] = field(default_factory=dict[str, str])

    def clear(self) -> None:
        self.private_keys.clear()
        self.versions.clear()

    async def get_key(self, name: str, version: str | None = None) -> LocalKey:
        private_key = self.__private_key(name)
        if version is not None and version != self.versions[name]:
            raise KeyError(f"{name} has no version {version}")
        numbers = private_key.public_key().public_numbers()
        return LocalKey(
            name=name,
            properties=LocalKeyProperties(version=self.versions[name]),
            key=LocalJsonWebKey(n=_to_bytes(numbers.n), e=_to_bytes(numbers.e)),
        )

    async def list_properties_of_key_versions(self, name: str) -> AsyncGenerator[LocalKeyProperties]:
        self.__private_key(name)
        yield LocalKeyProperties(version=self.versions[name])

    def cryptography_client(self, key: LocalKey, **_: object) -> "LocalCryptographyClient":
        return LocalCryptographyClient(private_key=self.__private_key(key.name))

    def __private_key(self, name: str, /) -> rsa.RSAPrivateKey:
        if name not in self.private_keys:
            self.private_keys[name] = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            self.versions[name] = uuid.uuid4().hex
        return self.private_keys[name]


@dataclass(frozen=True)
class LocalCryptographyClient:
    private_key: rsa.RSAPrivateKey

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def sign(self, _algorithm: object, digest: bytes) -> LocalSignature:
        return LocalSignature(
            signature=self.private_key.sign(digest, padding.PKCS1v15(), utils.Prehashed(hashes.SHA256()))
        )


class LocalCredential:
    async def get_token(self, *scopes: str, **_: Any) -> LocalAccessToken:
        expires_at = datetime.now(UTC) + timedelta(hours=1)
        token = jwt.encode(
            {"aud": scopes[0] if scopes else "", "upn": ACCESS_TOKEN_SUBJECT, "exp": int(expires_at.timestamp())},
            ACCESS_TOKEN_SECRET,
            algorithm="HS256",
        )
        return LocalAccessToken(token=token, expires_on=int(expires_at.timestamp()))
