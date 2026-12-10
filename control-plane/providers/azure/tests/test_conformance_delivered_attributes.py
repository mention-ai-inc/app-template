from collections.abc import Generator

import pytest
from azure.servicebus import ServiceBusMessage
from azure_conformance import install
from mocks import FakeMessage, FakeSender, FakeSendingClient
from pytest_mock import MockerFixture

from control_plane.presentation.api.environment import ComponentType
from control_plane_provider_azure.pools import AzurePoolDriver, ServiceBusSource, decode_property
from control_plane_provider_azure.provider import PROVIDER as AZURE_PROVIDER
from tests.application.ports.conformance.providers import ProviderUnderTest
from tests.application.ports.conformance.test_event_bus import TestDeliveredAttributes

LISTENER_SOURCE = ServiceBusSource(
    route_name="conformance_listener", path="/events/conformance_listener", subscription_name="conformance"
)


@pytest.fixture
def provider_under_test(mocker: MockerFixture) -> Generator[ProviderUnderTest]:
    service_bus = FakeSendingClient(sender=FakeSender())
    mocker.patch("control_plane_provider_azure.messaging.AzureClients.service_bus", return_value=service_bus)

    def delivered_messages() -> list[bytes]:
        return [__delivered(sent) for sent in service_bus.sender.sent]

    yield from install(
        ProviderUnderTest(
            name="azure-service-bus-fake", factory=lambda: AZURE_PROVIDER, delivered_messages=delivered_messages
        )
    )


def __delivered(sent: ServiceBusMessage, /) -> bytes:
    received = FakeMessage(
        body=str(sent),
        application_properties={
            decode_property(name): decode_property(value) for name, value in (sent.application_properties or {}).items()
        },
        message_id=str(sent.message_id),
    )
    _, content, _ = AzurePoolDriver().to_request(
        message=received.as_received(), source=LISTENER_SOURCE, component=ComponentType.LISTENER
    )
    return content.encode()


__all__ = ["TestDeliveredAttributes"]
