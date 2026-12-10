from control_plane.domain.events.base import EventPayload
from control_plane.domain.value_objects.core import IDValueObject
from library.domain.aggregates import Aggregate
from library.domain.commands.base import CommandPayload


class ShelfID(IDValueObject):
    PREFIX = "shelf_"


class Shelf(Aggregate[ShelfID, EventPayload, CommandPayload]):
    label: str
    neighbour_id: ShelfID | None
