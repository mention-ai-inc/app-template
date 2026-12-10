from typing import Any

from library.domain.aggregates import Aggregate
from tests._testutils.shelves_service.stock.domain.shelf import Shelf

AGGREGATES: list[type[Aggregate[Any, Any, Any]]] = [Shelf]
