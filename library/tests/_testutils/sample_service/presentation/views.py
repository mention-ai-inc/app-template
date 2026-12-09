from control_plane.domain.events.base import EventPayload
from library.domain.aggregates import Aggregate
from library.domain.commands.base import CommandPayload
from tests._testutils.sample_service.domain.aggregates import ParcelID


class ParcelView(Aggregate[ParcelID, EventPayload, CommandPayload]):
    id: ParcelID
