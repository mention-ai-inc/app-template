import base64
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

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


class SnsMessageParser[DataT: EventPayload](MessageParser[DataT]):
    async def __call__(self, message: SnsNotification) -> InboundEvent[DataT]:
        return await self.parse(
            encoded_data=message.message,
            raw_attributes={name: attribute.text() for name, attribute in message.attributes.items()},
            message_id=message.message_id,
            publish_time=message.timestamp,
        )
