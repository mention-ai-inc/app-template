import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Self, cast

from azure.core import MatchConditions
from azure.cosmos.exceptions import (
    CosmosAccessConditionFailedError,
    CosmosResourceExistsError,
    CosmosResourceNotFoundError,
)
from azure.servicebus import ServiceBusReceivedMessage
from azure.servicebus.aio import ServiceBusReceiver


@dataclass
class FakeMessage:
    body: str = "{}"
    application_properties: dict[str, str] = field(default_factory=dict[str, str])
    message_id: str = "message-1"
    enqueued_time_utc: datetime = datetime(2026, 1, 1, tzinfo=UTC)
    delivery_count: int = 0

    def as_received(self) -> ServiceBusReceivedMessage:
        return cast(ServiceBusReceivedMessage, self)


@dataclass
class FakeReceiver:
    messages: list[FakeMessage]
    on_empty: Callable[[], None] | None = None
    completed: list[FakeMessage] = field(default_factory=list[FakeMessage])
    abandoned: list[FakeMessage] = field(default_factory=list[FakeMessage])
    drained: bool = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def receive_messages(self, *, max_message_count: int, max_wait_time: int) -> list[Any]:  # noqa: ARG002
        await asyncio.sleep(0.01)
        if self.messages:
            return [self.messages.pop(0)]
        if not self.drained:
            self.drained = True
            if self.on_empty is not None:
                self.on_empty()
        return []

    async def complete_message(self, message: Any) -> None:
        self.completed.append(message)

    async def abandon_message(self, message: Any) -> None:
        self.abandoned.append(message)

    def as_receiver(self) -> ServiceBusReceiver:
        return cast(ServiceBusReceiver, self)


@dataclass
class FakeServiceBusClient:
    receivers: dict[str, FakeReceiver]
    requested_queues: list[str] = field(default_factory=list[str])
    requested_subscriptions: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])

    def get_queue_receiver(self, *, queue_name: str, sub_queue: Any = None) -> Any:  # noqa: ARG002
        self.requested_queues.append(queue_name)
        return self.receivers[queue_name]

    def get_subscription_receiver(
        self,
        *,
        topic_name: str,
        subscription_name: str,
        sub_queue: Any = None,  # noqa: ARG002
    ) -> Any:
        self.requested_subscriptions.append((topic_name, subscription_name))
        return self.receivers[subscription_name]


class FakeLockRenewer:
    def __init__(self, *_: object, **__: object) -> None:
        self.registered: list[Any] = []

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    def register(self, _receiver: Any, message: Any, **__: object) -> None:
        self.registered.append(message)


@dataclass
class FakeSender:
    sent: list[Any] = field(default_factory=list[Any])

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def send_messages(self, messages: Any) -> None:
        if isinstance(messages, list):
            self.sent.extend(cast(list[Any], messages))
        else:
            self.sent.append(messages)


@dataclass
class FakeSendingClient:
    sender: FakeSender
    topics: list[str] = field(default_factory=list[str])
    queues: list[str] = field(default_factory=list[str])

    def get_topic_sender(self, *, topic_name: str) -> FakeSender:
        self.topics.append(topic_name)
        return self.sender

    def get_queue_sender(self, *, queue_name: str) -> FakeSender:
        self.queues.append(queue_name)
        return self.sender


class LeaseContainer:
    def __init__(self) -> None:
        self.items: dict[str, dict[str, Any]] = {}
        self.__version = 0

    async def read_item(self, *, item: str, partition_key: str) -> dict[str, Any]:
        assert partition_key == item
        if item not in self.items:
            raise CosmosResourceNotFoundError()
        return dict(self.items[item])

    async def create_item(self, *, body: dict[str, Any]) -> dict[str, Any]:
        if body["id"] in self.items:
            raise CosmosResourceExistsError()
        return self.__store(body)

    async def replace_item(
        self, *, item: str, body: dict[str, Any], etag: str, match_condition: MatchConditions
    ) -> dict[str, Any]:
        assert match_condition == MatchConditions.IfNotModified
        await asyncio.sleep(0)
        if item not in self.items:
            raise CosmosResourceNotFoundError()
        if self.items[item]["_etag"] != etag:
            raise CosmosAccessConditionFailedError()
        return self.__store(body)

    async def upsert_item(self, *, body: dict[str, Any]) -> dict[str, Any]:
        await asyncio.sleep(0)
        return self.__store(body)

    def __store(self, body: dict[str, Any], /) -> dict[str, Any]:
        self.__version += 1
        self.items[body["id"]] = {**body, "_etag": f"etag-{self.__version}"}
        return dict(self.items[body["id"]])


class FakeChangeFeedPage:
    def __init__(self, items: list[dict[str, Any]], /) -> None:
        self.__items = iter(items)

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> dict[str, Any]:
        try:
            return next(self.__items)
        except StopIteration:
            raise StopAsyncIteration from None


class FakeChangeFeedPages:
    def __init__(self, pages: list[list[dict[str, Any]]], /, *, start: int) -> None:
        self.__pages = pages
        self.__position = start
        self.continuation_token: str | None = None

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> FakeChangeFeedPage:
        await asyncio.sleep(0)
        if self.__position >= len(self.__pages):
            raise StopAsyncIteration
        page = self.__pages[self.__position]
        self.__position += 1
        self.continuation_token = str(self.__position)
        return FakeChangeFeedPage(page)


@dataclass
class FakeConnection:
    last_response_headers: dict[str, str] = field(default_factory=dict[str, str])


class FakeChangeFeed:
    def __init__(self, container: "FakeChangeFeedContainer", /, *, start: int) -> None:
        self.__container = container
        self.__start = start

    def by_page(self) -> FakeChangeFeedPages:
        self.__container.queries.append(self.__start)
        self.__container.before_query()
        return FakeChangeFeedPages(self.__container.pages, start=self.__start)

    def __aiter__(self) -> Any:
        return self.__items()

    async def __items(self) -> Any:
        self.__container.queries.append(self.__start)
        self.__container.before_query()
        for page in self.__container.pages[self.__start :]:
            for item in page:
                yield item
        self.__container.client_connection.last_response_headers = {"etag": str(len(self.__container.pages))}


@dataclass
class FakeChangeFeedContainer:
    pages: list[list[dict[str, Any]]]
    before_query: Callable[[], None] = lambda: None
    queries: list[int] = field(default_factory=list[int])
    client_connection: FakeConnection = field(default_factory=FakeConnection)

    def query_items_change_feed(
        self,
        *,
        continuation: str | None = None,
        start_time: str | None = None,
        max_item_count: int | None = None,  # noqa: ARG002
    ) -> FakeChangeFeed:
        assert (continuation is None) != (start_time is None)
        return FakeChangeFeed(self, start=0 if continuation is None else int(continuation))
