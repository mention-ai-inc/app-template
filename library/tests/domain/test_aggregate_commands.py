from typing import ClassVar

from control_plane._testutils.deployables import a_service
from control_plane.domain.events.base import EventPayload
from control_plane.domain.value_objects.common import App, Service
from control_plane.domain.value_objects.core import IDValueObject
from control_plane.domain.value_objects.users import OrganizationID
from library.domain.aggregates import Aggregate
from library.domain.commands.base import CommandID, CommandPayload


class ThingID(IDValueObject):
    PREFIX = "thing_"


class DoSomething(CommandPayload):
    HANDLED_BY: ClassVar[Service | App] = a_service()

    note: str


class Thing(Aggregate[ThingID, EventPayload, DoSomething]):
    pass


def test_a_command_added_with_an_id_keeps_that_id() -> None:
    thing = Thing(id=ThingID(), organization_id=OrganizationID("org_1"))
    command_id = CommandID.from_json("window:1")

    thing.add_command(DoSomething(note="once"), command_id=command_id, delay_seconds=30)

    assert [(command.id, command.delay_seconds) for command in thing.commands] == [(command_id, 30)]


def test_a_command_added_twice_with_one_id_is_pending_once() -> None:
    thing = Thing(id=ThingID(), organization_id=OrganizationID("org_1"))
    command_id = CommandID.from_json("window:1")

    thing.add_command(DoSomething(note="first"), command_id=command_id)
    thing.add_command(DoSomething(note="second"), command_id=command_id)
    thing.add_command(DoSomething(note="unnamed"))

    assert sorted(command.payload.note for command in thing.commands) == ["first", "unnamed"]


def test_a_command_is_handled_by_the_deployable_its_payload_names() -> None:
    thing = Thing(id=ThingID(), organization_id=OrganizationID("org_1"))

    thing.add_command(DoSomething(note="routed"))

    assert [command.handled_by for command in thing.commands] == [a_service()]
