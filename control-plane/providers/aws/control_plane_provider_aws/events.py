import base64
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from control_plane.application.events import MessageParser
from control_plane.application.ports.eventbus import InboundEvent
from control_plane.domain.events.base import EventPayload

BINARY_ATTRIBUTE_TYPE = "Binary"


class SnsMessageAttribute(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    type: str = Field(alias="Type")
    value: str = Field(alias="Value")

    def text(self) -> str:
        if self.type == BINARY_ATTRIBUTE_TYPE:
            return base64.b64decode(self.value).decode()
        return self.value


class SnsNotification(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    message_id: str = Field(alias="MessageId")
    message: str = Field(alias="Message")
    timestamp: datetime = Field(alias="Timestamp")
    topic_arn: str | None = Field(alias="TopicArn", default=None)
    attributes: dict[str, SnsMessageAttribute] = Field(alias="MessageAttributes", default_factory=dict)

    def attribute_texts(self) -> dict[str, str]:
        return {name: attribute.text() for name, attribute in self.attributes.items()}


class SnsMessageParser[DataT: EventPayload](MessageParser[DataT]):
    async def __call__(self, message: SnsNotification) -> InboundEvent[DataT]:
        return await self.parse(
            encoded_data=message.message,
            raw_attributes=message.attribute_texts(),
            message_id=message.message_id,
            publish_time=message.timestamp,
        )


def delivered_attributes(body: bytes, /) -> dict[str, str]:
    try:
        return SnsNotification.model_validate_json(body).attribute_texts()
    except ValidationError:
        return {}
