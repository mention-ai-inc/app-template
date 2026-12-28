import asyncio
import contextlib
import logging
import os
import signal
from collections.abc import AsyncGenerator, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.application.events import MessageParser
from control_plane.conventions import (
    COMMAND_PATH_PREFIX,
    COMMAND_RESULT_EVENT,
    DEAD_LETTER_PATH_SUFFIX,
    EVENT_PATH_PREFIX,
    TRIGGER_PATH_PREFIX,
)
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane.logs import SIMPLE_LOGGER_NAME
from control_plane.providers.local.deliveries import Delivery, DeliverySource, LocalDeliveries, consumer_name
from control_plane.providers.local.events import LocalMessage
from control_plane.providers.local.messaging import (
    DELIVERY_ATTEMPT_HEADER,
    LocalTaskQueue,
    PublishedMessage,
    stored_messages,
)
from control_plane.providers.local.state import shared_state

POOL_BASE_URL = "http://pool.invalid"
POLL_SECONDS = 0.1
CONCURRENCY = 8
HANDLER_TIMEOUT = timedelta(seconds=120)
LEASE = timedelta(seconds=150)
RETRY_DELAYS = tuple(timedelta(seconds=seconds) for seconds in (1, 2, 4, 8))
MAXIMUM_ATTEMPTS = len(RETRY_DELAYS) + 1
JSON_HEADERS = {"content-type": "application/json"}


@dataclass(frozen=True)
class Subscription:
    path: str
    source_kind: DeliverySource
    event_names: frozenset[str] = frozenset()


class LocalPool:
    """Delivers what the shared state holds for one deployable's routes. Several pools may serve the same routes."""

    def __init__(
        self,
        *,
        deployable: str,
        subscriptions: dict[str, Subscription],
        dispatcher: httpx.AsyncClient,
        now: Callable[[], datetime],
        handler_timeout: timedelta,
    ) -> None:
        self._deployable = deployable
        self._subscriptions = {
            consumer_name(deployable=deployable, route=name): subscription
            for name, subscription in subscriptions.items()
        }
        self._source_kinds = {subscription.source_kind for subscription in subscriptions.values()}
        self._dispatcher = dispatcher
        self._now = now
        self._handler_timeout = handler_timeout
        self._deliveries = LocalDeliveries()
        self._task_queue = LocalTaskQueue(shared_state)
        self._in_hand: set[int] = set()
        self._last_message = 0
        self._last_task = 0
        self._logger = logging.getLogger(SIMPLE_LOGGER_NAME)

    def deliver_due(self, handlers: asyncio.TaskGroup, /) -> None:
        self.__queue_new_messages()
        self.__queue_new_tasks()

        free = CONCURRENCY - len(self._in_hand)
        if free == 0:
            return
        now = self._now()
        for delivery in self._deliveries.claim(
            consumers={consumer: subscription.source_kind for consumer, subscription in self._subscriptions.items()},
            excluding=self._in_hand,
            at=now,
            leased_until=now + LEASE,
            limit=free,
        ):
            self._in_hand.add(delivery.sequence)
            handlers.create_task(self.__handle(delivery))

    def __queue_new_messages(self) -> None:
        if DeliverySource.MESSAGE not in self._source_kinds:
            return
        messages = stored_messages(after=self._last_message)
        if len(messages) == 0:
            return
        with shared_state().transaction():
            for sequence, message in messages:
                for consumer, subscription in self._subscriptions.items():
                    if self.__accepts(message, subscription=subscription):
                        self._deliveries.queue(
                            consumer=consumer,
                            source_kind=DeliverySource.MESSAGE,
                            source_id=str(sequence),
                            available_at=self._now(),
                        )
        self._last_message = messages[-1][0]

    def __accepts(self, message: PublishedMessage, /, *, subscription: Subscription) -> bool:
        event = message.attributes.get("event")
        if event == COMMAND_RESULT_EVENT and message.attributes.get("service") != self._deployable:
            return False
        return event in subscription.event_names

    def __queue_new_tasks(self) -> None:
        if DeliverySource.TASK not in self._source_kinds:
            return
        tasks = self._task_queue.stored(after=self._last_task)
        if len(tasks) == 0:
            return
        with shared_state().transaction():
            for sequence, task in tasks:
                consumer = consumer_name(deployable=task.handled_by, route=task.task)
                if consumer in self._subscriptions:
                    self._deliveries.queue(
                        consumer=consumer,
                        source_kind=DeliverySource.TASK,
                        source_id=str(sequence),
                        available_at=task.scheduled_time or self._now(),
                    )
        self._last_task = tasks[-1][0]

    async def __handle(self, delivery: Delivery, /) -> None:
        try:
            if delivery.attempts > MAXIMUM_ATTEMPTS:
                self.__bury(delivery, last_status="no answer before its lease ended")
                return
            failure = await self.__attempt(delivery)
            if failure is None:
                self._deliveries.finish(delivery)
            elif delivery.attempts == MAXIMUM_ATTEMPTS:
                self.__bury(delivery, last_status=failure)
            else:
                self._deliveries.retry(delivery, at=self._now() + RETRY_DELAYS[delivery.attempts - 1])
        except ApplicationError as error:
            if error.error_type != ApplicationErrorType.TRANSACTION_CONFLICT:
                raise
            self._logger.error(
                f"Recording how {self.__path(delivery)} answered failed; it will be delivered again: {error}"
            )
        finally:
            self._in_hand.discard(delivery.sequence)

    async def __attempt(self, delivery: Delivery, /) -> str | None:
        try:
            async with asyncio.timeout(self._handler_timeout.total_seconds()):
                response = await self._dispatcher.send(self.__request(delivery))
        except TimeoutError:
            return f"no answer within {self._handler_timeout.total_seconds():g} seconds"
        except Exception as error:
            return f"{type(error).__name__}: {error}"
        return str(response.status_code) if response.is_error else None

    def __request(self, delivery: Delivery, /) -> httpx.Request:
        path = self.__path(delivery)
        match delivery.source_kind:
            case DeliverySource.DOCUMENT:
                return self._dispatcher.build_request("POST", path, content=delivery.body, headers=JSON_HEADERS)
            case DeliverySource.MESSAGE:
                sequence = int(delivery.source_id)
                ((_, message),) = stored_messages(after=sequence - 1, through=sequence)
                body = LocalMessage(
                    data=message.data,
                    attributes=message.attributes,
                    message_id=message.message_id,
                    publish_time=message.publish_time,
                ).model_dump_json()
                return self._dispatcher.build_request("POST", path, content=body, headers=JSON_HEADERS)
            case DeliverySource.TASK:
                sequence = int(delivery.source_id)
                ((_, task),) = self._task_queue.stored(after=sequence - 1, through=sequence)
                headers = httpx.Headers(task.headers)
                headers[DELIVERY_ATTEMPT_HEADER] = str(delivery.attempts)
                return self._dispatcher.build_request("POST", path, params=task.params, json=task.body, headers=headers)

    def __bury(self, delivery: Delivery, /, *, last_status: str) -> None:
        self._deliveries.bury(delivery)
        self._logger.error(
            f"{self.__path(delivery)} failed {MAXIMUM_ATTEMPTS} times and will not be tried again. "
            f"Last status: {last_status}"
        )

    def __path(self, delivery: Delivery, /) -> str:
        return self._subscriptions[delivery.consumer].path


class LocalPoolDriver:
    def __init__(
        self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC), handler_timeout: timedelta = HANDLER_TIMEOUT
    ) -> None:
        self._now = now
        self._handler_timeout = handler_timeout
        self._logger = logging.getLogger(SIMPLE_LOGGER_NAME)

    async def __call__(self, *, app: FastAPI, routes: dict[str, str]) -> None:
        stopping = asyncio.Event()
        self.__listen_for_shutdown(stopping)
        async with (
            self.pool(app=app, routes=routes) as pool,
            app.router.lifespan_context(app),
            asyncio.TaskGroup() as handlers,
        ):
            while not stopping.is_set():
                try:
                    pool.deliver_due(handlers)
                except ApplicationError as error:
                    if error.error_type != ApplicationErrorType.TRANSACTION_CONFLICT:
                        raise
                    self._logger.warning(f"Looking for deliveries failed; trying again: {error}")
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stopping.wait(), timeout=POLL_SECONDS)

    @contextlib.asynccontextmanager
    async def pool(self, *, app: FastAPI, routes: dict[str, str]) -> AsyncGenerator[LocalPool]:
        deployable = os.getenv("SERVICE")
        if not deployable:
            raise _environment_error("SERVICE is not set, so this pool cannot tell which deliveries are its own")
        subscriptions = _subscriptions(app=app, routes=routes)
        if len(subscriptions) == 0:
            raise _environment_error(f"No route this pool serves takes deliveries: {sorted(routes)}")

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=POOL_BASE_URL) as dispatcher:
            yield LocalPool(
                deployable=deployable,
                subscriptions=subscriptions,
                dispatcher=dispatcher,
                now=self._now,
                handler_timeout=self._handler_timeout,
            )

    def __listen_for_shutdown(self, stopping: asyncio.Event, /) -> None:
        loop = asyncio.get_running_loop()
        for received in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(received, stopping.set)


def _subscriptions(*, app: FastAPI, routes: dict[str, str]) -> dict[str, Subscription]:
    declared = {route.path: route for route in app.routes if isinstance(route, APIRoute)}
    found: dict[str, Subscription] = {}
    for name, path in routes.items():
        if path.startswith(f"{TRIGGER_PATH_PREFIX}/"):
            found[name] = Subscription(path=path, source_kind=DeliverySource.DOCUMENT)
        elif path.startswith(f"{COMMAND_PATH_PREFIX}/"):
            found[name] = Subscription(path=path, source_kind=DeliverySource.TASK)
        elif path.startswith(f"{EVENT_PATH_PREFIX}/") and not path.endswith(DEAD_LETTER_PATH_SUFFIX):
            found[name] = Subscription(
                path=path, source_kind=DeliverySource.MESSAGE, event_names=_event_names(declared[path])
            )
    return found


def _event_names(listener: APIRoute, /) -> frozenset[str]:
    parsers = list(_message_parsers(listener.dependant))
    if len(parsers) == 0:
        raise _environment_error(
            f"The listener {listener.name!r} depends on no message parser, so the events it accepts are unknown"
        )
    return frozenset[str]().union(*(parser.event_names for parser in parsers))


def _message_parsers(dependant: Dependant, /) -> Iterator[MessageParser[Any]]:
    for dependency in dependant.dependencies:
        if isinstance(dependency.call, MessageParser):
            yield dependency.call
        yield from _message_parsers(dependency)


def _environment_error(message: str, /) -> InfrastructureError:
    return InfrastructureError(error_type=InfrastructureErrorType.ENVIRONMENT_ERROR, message=message)
