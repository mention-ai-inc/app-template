import asyncio
import contextlib
import json
import logging
import math
import os
import signal
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, cast

import httpx
from fastapi import FastAPI

from control_plane.conventions import COMMAND_PATH_PREFIX, EVENT_PATH_PREFIX, TRIGGER_PATH_PREFIX
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane.logs import SIMPLE_LOGGER_NAME
from control_plane_provider_aws.clients import client
from control_plane_provider_aws.messaging import MAXIMUM_DELAY_SECONDS, RECEIVE_COUNT_ATTRIBUTE, RECEIVE_COUNT_HEADER

type ComponentKind = Literal["executor", "listener", "trigger"]

QUEUE_ENVIRONMENT_VARIABLES: dict[ComponentKind, str] = {
    "executor": "SQS_EXECUTOR_QUEUES_JSON",
    "listener": "SQS_LISTENER_QUEUES_JSON",
    "trigger": "SQS_TRIGGER_QUEUES_JSON",
}
ROUTE_PATH_PREFIXES: dict[ComponentKind, str] = {
    "executor": COMMAND_PATH_PREFIX,
    "listener": EVENT_PATH_PREFIX,
    "trigger": TRIGGER_PATH_PREFIX,
}
POOL_BASE_URL = "http://pool.invalid"
DEFAULT_CONCURRENCY = 80
DEFAULT_HANDLER_TIMEOUT = 60.0
RECEIVE_WAIT_SECONDS = 20
RECEIVE_BATCH_SIZE = 10
RECEIVE_RETRY_SECONDS = 1.0
RECEIVE_RETRY_MAXIMUM_SECONDS = 20.0
VISIBILITY_EXTENSIONS_PER_TIMEOUT = 3


@dataclass(frozen=True)
class QueueSubscription:
    queue_url: str
    path: str
    kind: ComponentKind


class SqsPoolDriver:
    def __init__(self) -> None:
        self._logger = logging.getLogger(SIMPLE_LOGGER_NAME)

    async def __call__(self, *, app: FastAPI, routes: dict[str, str]) -> None:
        subscriptions = self.subscriptions(routes)
        if len(subscriptions) == 0:
            raise InfrastructureError(
                error_type=InfrastructureErrorType.ENVIRONMENT_ERROR,
                message=(
                    "No SQS queue is declared for any route this pool serves. Expected one of "
                    f"{sorted(QUEUE_ENVIRONMENT_VARIABLES.values())} to name a queue for {sorted(routes)}"
                ),
            )

        stopping = asyncio.Event()
        self.__listen_for_shutdown(stopping)
        permits = asyncio.Semaphore(self.concurrency())

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=POOL_BASE_URL) as dispatcher:
            async with asyncio.TaskGroup() as pollers:
                for subscription in subscriptions:
                    pollers.create_task(
                        self.__poll(subscription, dispatcher=dispatcher, stopping=stopping, permits=permits)
                    )

    def subscriptions(self, routes: dict[str, str], /) -> list[QueueSubscription]:
        found: list[QueueSubscription] = []

        for kind, variable in QUEUE_ENVIRONMENT_VARIABLES.items():
            declared: dict[str, Any] = json.loads(os.getenv(variable, "{}"))
            for key, value in declared.items():
                path = routes.get(key.split(":", 1)[-1])
                if path is None or not path.startswith(f"{ROUTE_PATH_PREFIXES[kind]}/"):
                    continue
                queue_urls: list[Any] = value if isinstance(value, list) else [value]
                found.extend(
                    QueueSubscription(queue_url=str(queue_url), path=path, kind=kind) for queue_url in queue_urls
                )

        return found

    def concurrency(self) -> int:
        return int(os.getenv("CONTAINER_CONCURRENCY", str(DEFAULT_CONCURRENCY)))

    def handler_timeout(self) -> float:
        return float(os.getenv("HANDLER_TIMEOUT", str(DEFAULT_HANDLER_TIMEOUT)))

    async def __poll(
        self,
        subscription: QueueSubscription,
        /,
        *,
        dispatcher: httpx.AsyncClient,
        stopping: asyncio.Event,
        permits: asyncio.Semaphore,
    ) -> None:
        failures = 0
        visibility_timeout: int | None = None
        while not stopping.is_set():
            try:
                if visibility_timeout is None:
                    visibility_timeout = await self.__visibility_timeout(subscription)
                messages = await self.__receive(subscription, stopping=stopping)
            except Exception as error:
                failures += 1
                self._logger.error(
                    f"Receiving from {subscription.queue_url} failed {failures} time(s) in a row: {error}"
                )
                await self.__pause_after(failures, stopping=stopping)
                continue

            failures = 0
            if len(messages) == 0:
                continue

            async with asyncio.TaskGroup() as handlers:
                for message in messages:
                    handlers.create_task(
                        self.__handle(
                            message,
                            subscription=subscription,
                            dispatcher=dispatcher,
                            permits=permits,
                            visibility_timeout=visibility_timeout,
                        )
                    )

    async def __visibility_timeout(self, subscription: QueueSubscription, /) -> int:
        async with client("sqs") as sqs:
            answer = await sqs.get_queue_attributes(
                QueueUrl=subscription.queue_url, AttributeNames=["VisibilityTimeout"]
            )
        return int(answer["Attributes"]["VisibilityTimeout"])

    async def __receive(self, subscription: QueueSubscription, /, *, stopping: asyncio.Event) -> list[dict[str, Any]]:
        async with client("sqs") as sqs:
            receiving = asyncio.ensure_future(
                sqs.receive_message(
                    QueueUrl=subscription.queue_url,
                    MaxNumberOfMessages=RECEIVE_BATCH_SIZE,
                    WaitTimeSeconds=RECEIVE_WAIT_SECONDS,
                    MessageAttributeNames=["All"],
                    MessageSystemAttributeNames=[RECEIVE_COUNT_ATTRIBUTE],
                )
            )
            stopped = asyncio.ensure_future(stopping.wait())
            await asyncio.wait({receiving, stopped}, return_when=asyncio.FIRST_COMPLETED)

            stopped.cancel()
            if not receiving.done():
                receiving.cancel()
                return []

            return list((await receiving).get("Messages", []))

    async def __handle(
        self,
        message: dict[str, Any],
        /,
        *,
        subscription: QueueSubscription,
        dispatcher: httpx.AsyncClient,
        permits: asyncio.Semaphore,
        visibility_timeout: int,
    ) -> None:
        extending = asyncio.create_task(
            self.__keep_invisible(message, subscription=subscription, visibility_timeout=visibility_timeout)
        )
        try:
            async with permits:
                finished = await self.__attempt(message, subscription=subscription, dispatcher=dispatcher)
        finally:
            extending.cancel()
            await asyncio.wait({extending})

        if finished:
            await self.__acknowledge(message, subscription=subscription)

    async def __attempt(
        self, message: dict[str, Any], /, *, subscription: QueueSubscription, dispatcher: httpx.AsyncClient
    ) -> bool:
        handler_timeout = self.handler_timeout()
        try:
            async with asyncio.timeout(handler_timeout):
                if subscription.kind == "executor" and await self.__defer_if_early(message, subscription=subscription):
                    return True
                return await self.__deliver(message, subscription=subscription, dispatcher=dispatcher)
        except TimeoutError:
            self._logger.error(
                f"{subscription.path} did not finish within {handler_timeout} seconds; leaving the message for redrive"
            )
        except Exception as error:
            self._logger.error(f"{subscription.path} raised while handling an SQS message: {error}")
        return False

    async def __keep_invisible(
        self, message: dict[str, Any], /, *, subscription: QueueSubscription, visibility_timeout: int
    ) -> None:
        if visibility_timeout <= 0:
            return

        while True:
            await asyncio.sleep(visibility_timeout / VISIBILITY_EXTENSIONS_PER_TIMEOUT)
            try:
                async with client("sqs") as sqs:
                    await sqs.change_message_visibility(
                        QueueUrl=subscription.queue_url,
                        ReceiptHandle=message["ReceiptHandle"],
                        VisibilityTimeout=visibility_timeout,
                    )
            except Exception as error:
                self._logger.warning(f"Extending a message's visibility on {subscription.queue_url} failed: {error}")

    async def __deliver(
        self, message: dict[str, Any], /, *, subscription: QueueSubscription, dispatcher: httpx.AsyncClient
    ) -> bool:
        body = str(message.get("Body", ""))

        if subscription.kind == "executor":
            receive_count = str(message.get("Attributes", {}).get(RECEIVE_COUNT_ATTRIBUTE, "1"))
            return await self.__post_command(
                body, receive_count=receive_count, subscription=subscription, dispatcher=dispatcher
            )

        for payload in self.__payloads(body, subscription=subscription):
            response = await dispatcher.post(
                subscription.path, content=payload, headers={"content-type": "application/json"}
            )
            if response.is_error:
                self._logger.error(
                    f"{subscription.path} answered {response.status_code}; leaving the message for redrive"
                )
                return False

        return True

    async def __defer_if_early(self, message: dict[str, Any], /, *, subscription: QueueSubscription) -> bool:
        body = str(message.get("Body", ""))
        scheduled_time = json.loads(body).get("scheduled_time")
        if scheduled_time is None:
            return False

        remaining = math.ceil((datetime.fromisoformat(str(scheduled_time)) - datetime.now(UTC)).total_seconds())
        if remaining <= 0:
            return False

        async with client("sqs") as sqs:
            await sqs.send_message(
                QueueUrl=subscription.queue_url,
                MessageBody=body,
                DelaySeconds=min(remaining, MAXIMUM_DELAY_SECONDS),
            )
        return True

    async def __post_command(
        self, body: str, /, *, receive_count: str, subscription: QueueSubscription, dispatcher: httpx.AsyncClient
    ) -> bool:
        envelope: dict[str, Any] = json.loads(body)
        declared: dict[str, str] = envelope.get("headers") or {}
        headers: dict[str, str] = {
            **declared,
            "content-type": "application/json",
            RECEIVE_COUNT_HEADER: receive_count,
        }
        response = await dispatcher.post(
            subscription.path,
            params=envelope.get("params") or {},
            json=envelope.get("body") or {},
            headers=headers,
        )

        if response.is_error:
            self._logger.error(f"{subscription.path} answered {response.status_code}; leaving the message for redrive")
            return False
        return True

    def __payloads(self, body: str, /, *, subscription: QueueSubscription) -> list[str]:
        if subscription.kind != "trigger":
            return [body]

        batch: Any = json.loads(body)
        if not isinstance(batch, list):
            return [body]
        return [json.dumps(record) for record in cast(list[Any], batch)]

    async def __pause_after(self, failures: int, /, *, stopping: asyncio.Event) -> None:
        delay = min(RECEIVE_RETRY_SECONDS * 2 ** (failures - 1), RECEIVE_RETRY_MAXIMUM_SECONDS)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stopping.wait(), timeout=delay)

    async def __acknowledge(self, message: dict[str, Any], /, *, subscription: QueueSubscription) -> None:
        try:
            async with client("sqs") as sqs:
                await sqs.delete_message(QueueUrl=subscription.queue_url, ReceiptHandle=message["ReceiptHandle"])
        except Exception as error:
            self._logger.error(
                f"Deleting a handled message from {subscription.queue_url} failed; it will be delivered again: {error}"
            )

    def __listen_for_shutdown(self, stopping: asyncio.Event, /) -> None:
        loop = asyncio.get_running_loop()
        for received in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(received, stopping.set)
            except (NotImplementedError, ValueError):
                self._logger.warning(f"This platform cannot listen for {received.name}; the pool will not drain")
