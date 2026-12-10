from abc import abstractmethod
from typing import Any

from control_plane.domain.events.base import EventPayload
from control_plane.domain.value_objects.core import IDValueObject
from library.domain.aggregates import Aggregate
from library.domain.commands.base import CommandPayload


class ParcelID(IDValueObject):
    pass


class Parcel(Aggregate[ParcelID, EventPayload, CommandPayload]):
    id: ParcelID


class Shipment(Aggregate[ParcelID, EventPayload, CommandPayload]):
    id: ParcelID

    @abstractmethod
    def destination(self) -> str: ...


class Crate(Shipment):
    def destination(self) -> str:
        return "depot"


AGGREGATES: list[type[Aggregate[Any, Any, Any]]] = [Parcel, Crate]
