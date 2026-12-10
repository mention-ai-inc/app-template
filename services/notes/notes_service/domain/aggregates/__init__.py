from typing import Any

from library.domain.aggregates import Aggregate
from notes_service.domain.aggregates.note.aggregate import Note

AGGREGATES: list[type[Aggregate[Any, Any, Any]]] = [
    Note,
]
