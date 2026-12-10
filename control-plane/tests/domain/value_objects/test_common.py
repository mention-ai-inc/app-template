import pytest
from pydantic import BaseModel

from control_plane._testutils.deployables import a_service
from control_plane.domain.errors import DomainError
from control_plane.domain.value_objects.common import App, EntitySet, PresignedURL, Service

A_SERVICE = a_service()


class _Widget(BaseModel):
    name: str


def test_presigned_url_accepts_any_providers_signed_url() -> None:
    google = PresignedURL("https://storage.googleapis.com/bucket/object?X-Goog-Signature=abc")
    amazon = PresignedURL("https://bucket.s3.amazonaws.com/object?X-Amz-Signature=abc")
    azure = PresignedURL("https://account.blob.core.windows.net/container/object?sig=abc")

    assert google.startswith("https://")
    assert amazon.startswith("https://")
    assert azure.startswith("https://")


def test_presigned_url_rejects_a_url_that_is_not_absolute_https() -> None:
    with pytest.raises(DomainError):
        PresignedURL("http://storage.googleapis.com/bucket/object")

    with pytest.raises(DomainError):
        PresignedURL("/bucket/object")


def test_entity_set_raises_a_domain_error_for_a_missing_key() -> None:
    entities = EntitySet[str, _Widget]({"a": _Widget(name="a")})

    assert entities["a"].name == "a"
    with pytest.raises(DomainError):
        entities["missing"]


def test_an_app_is_never_a_service() -> None:
    assert not any(App.includes(service) for service in Service)


class _Routed(BaseModel):
    handled_by: Service | App


def test_a_handler_parses_as_a_service_while_no_app_is_declared() -> None:
    assert _Routed(handled_by=A_SERVICE).handled_by is A_SERVICE

    with pytest.raises(ValueError):
        _Routed.model_validate({"handled_by": "unknown"})
