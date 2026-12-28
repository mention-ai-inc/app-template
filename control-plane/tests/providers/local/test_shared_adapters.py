import os
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from control_plane.application.ports.eventbus import OutboundMessage
from control_plane.domain.value_objects.common import Service
from control_plane.presentation.auth.tokens import verified_identity_claims
from control_plane.providers.local.messaging import LocalEventBus, LocalTaskQueue
from control_plane.providers.local.provider import LocalProvider
from control_plane.providers.local.state import STATE_PATH_VARIABLE, LocalState, shared_state
from control_plane.providers.local.storage import LocalBlobStore, LocalIdentity
from control_plane.providers.registry import reset_cloud_provider, set_cloud_provider

MESSAGE: OutboundMessage = {"data": "payload", "attributes": {"event": "Happened"}}


@pytest.fixture(autouse=True)
def _state_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    monkeypatch.setenv(STATE_PATH_VARIABLE, f"{tmp_path / 'state.sqlite3'}")
    yield
    shared_state().close()


def _another_process() -> LocalState:
    return LocalState(os.environ[STATE_PATH_VARIABLE])


async def test_a_blob_saved_by_one_process_is_read_by_another() -> None:
    saved = LocalProvider().blob_store(service=next(iter(Service)), bucket="cache")
    await saved.insert(filepath="orgs/a/1.blob", content=b"\x00content")

    state = _another_process()
    read = LocalBlobStore(bucket=saved.bucket, open_state=lambda: state)

    assert await read.get(filepath="orgs/a/1.blob") == b"\x00content"
    assert await read.get_saved_at(filepath="orgs/a/1.blob") == await saved.get_saved_at(filepath="orgs/a/1.blob")
    assert await LocalBlobStore(bucket="another", open_state=lambda: state).list() == []


async def test_a_token_signed_in_one_process_verifies_in_another() -> None:
    state = _another_process()
    signer = LocalIdentity(lambda: state)
    issuer = signer.service_identity(service="notes")
    issued_at = int(datetime.now(UTC).timestamp())
    token = await signer.sign_jwt(
        identity=issuer, payload={"sub": "a", "aud": "b", "iat": issued_at, "exp": issued_at + 60}
    )

    set_cloud_provider(LocalProvider())
    try:
        claims = await verified_identity_claims(token, issuers=[issuer], audience="b")
    finally:
        reset_cloud_provider()

    assert claims["sub"] == "a"


async def test_messages_and_tasks_wait_in_the_file_for_another_process() -> None:
    await LocalEventBus().publish(topic_name="events", messages=[MESSAGE])
    await LocalProvider().task_queue().add_task(handled_by="notes", task="summarize", body={"a": 1})

    state = _another_process()

    with state.connect() as connection:
        assert connection.execute("SELECT topic FROM messages").fetchall() == [("events",)]
    assert [task.body for task in LocalTaskQueue(lambda: state).enqueued] == [{"a": 1}]


async def test_a_named_task_is_stored_once_whichever_process_adds_it() -> None:
    state = _another_process()

    for queue in (LocalProvider().task_queue(), LocalTaskQueue(lambda: state)):
        await queue.add_task(handled_by="notes", task="summarize", body={}, name="cmd_1")

    assert [task.name for task in LocalProvider().task_queue().enqueued] == ["cmd_1"]


async def test_a_queue_made_on_its_own_records_only_its_own_tasks() -> None:
    first, second = LocalTaskQueue(), LocalTaskQueue()

    await first.add_task(handled_by="notes", task="summarize", body={}, name="cmd_1")

    assert len(first.enqueued) == 1
    assert second.enqueued == []
    assert LocalProvider().task_queue().enqueued == []
