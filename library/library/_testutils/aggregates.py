import importlib
import inspect
import pkgutil
from types import ModuleType
from typing import Any

from library.domain.aggregates import Aggregate


def defined_aggregates(package: ModuleType) -> set[type[Aggregate[Any, Any, Any]]]:
    for module in pkgutil.walk_packages(package.__path__, f"{package.__name__}."):
        if ".domain" in module.name:
            importlib.import_module(module.name)
    return {
        aggregate
        for aggregate in __subclasses(Aggregate)
        if aggregate.__module__.startswith(f"{package.__name__}.")
        and "[" not in aggregate.__name__
        and not inspect.isabstract(aggregate)
    }


def __subclasses(parent: type[Aggregate[Any, Any, Any]]) -> set[type[Aggregate[Any, Any, Any]]]:
    found: set[type[Aggregate[Any, Any, Any]]] = set()
    for child in parent.__subclasses__():
        found |= {child, *__subclasses(child)}
    return found
