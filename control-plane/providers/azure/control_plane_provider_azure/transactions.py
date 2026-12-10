import copy
from dataclasses import dataclass, field, replace
from typing import Any, Literal

BatchOperation = tuple[str, tuple[Any, ...], dict[str, Any]]
MAX_BATCH_OPERATIONS = 100
MAX_PATCH_OPERATIONS = 10


def to_patch_chunks(patch_operations: list[dict[str, Any]], /) -> list[list[dict[str, Any]]]:
    return [
        patch_operations[start : start + MAX_PATCH_OPERATIONS]
        for start in range(0, max(len(patch_operations), 1), MAX_PATCH_OPERATIONS)
    ]


def to_path_segments(path: str, /) -> list[str]:
    return [segment for segment in path.split("/") if segment]


def apply_patch_operations(item: dict[str, Any], patch_operations: list[dict[str, Any]], /) -> dict[str, Any]:
    patched = copy.deepcopy(item)
    for operation in patch_operations:
        *parents, leaf = to_path_segments(operation["path"])
        target = patched
        for segment in parents:
            target = target.setdefault(segment, {})
        if operation["op"] == "incr":
            current = target.get(leaf)
            base = current if isinstance(current, (int, float)) and not isinstance(current, bool) else 0
            target[leaf] = base + operation["value"]
        elif operation["op"] == "remove":
            target.pop(leaf, None)
        else:
            target[leaf] = operation["value"]
    return patched


def compact_patch_operations(patch_operations: list[dict[str, Any]], /) -> list[dict[str, Any]]:
    overwritten_later: set[str] = set()
    kept: list[dict[str, Any]] = []
    for operation in reversed(patch_operations):
        if operation["path"] in overwritten_later:
            continue
        if operation["op"] == "set":
            overwritten_later.add(operation["path"])
        kept.append(operation)
    return list(reversed(kept))


@dataclass
class BufferedWrite:
    container_name: str
    cosmos_id: str
    partition_value: str
    operation: Literal["create", "upsert", "delete", "patch"]
    item: dict[str, Any] | None
    patch_operations: list[dict[str, Any]] | None
    etag: str | None

    def to_batch_operations(self) -> list[BatchOperation]:
        conditions: dict[str, Any] = {} if self.etag is None else {"if_match_etag": self.etag}
        if self.operation == "delete":
            return [("delete", (self.cosmos_id,), conditions)]
        if self.operation == "patch":
            return [
                ("patch", (self.cosmos_id, chunk), conditions if position == 0 else {})
                for position, chunk in enumerate(to_patch_chunks(self.patch_operations or []))
            ]
        if self.operation == "create":
            return [("create", (self.item or {},), {})]
        return [("upsert", (self.item or {},), conditions)]


@dataclass
class CosmosTransaction:
    writes: list[BufferedWrite] = field(default_factory=list[BufferedWrite])
    read_etags: dict[tuple[str, str], str | None] = field(default_factory=dict[tuple[str, str], str | None])
    has_written: bool = False

    def collapsed_writes(self) -> list[BufferedWrite]:
        positions: dict[str, int] = {}
        collapsed: list[BufferedWrite] = []
        for buffered in self.writes:
            position = positions.get(buffered.cosmos_id)
            if position is None:
                positions[buffered.cosmos_id] = len(collapsed)
                collapsed.append(buffered)
            else:
                collapsed[position] = composed(collapsed[position], buffered)
        return collapsed

    def pending_item(self, cosmos_id: str, /, *, stored: dict[str, Any] | None) -> dict[str, Any] | None:
        pending = stored
        for buffered in self.writes:
            if buffered.cosmos_id != cosmos_id:
                continue
            if buffered.operation == "delete":
                pending = None
            elif buffered.operation == "patch":
                pending = apply_patch_operations(pending or {}, buffered.patch_operations or [])
            else:
                pending = buffered.item
        return pending

    def logical_partitions(self) -> set[tuple[str, str]]:
        return {(buffered.container_name, buffered.partition_value) for buffered in self.writes}


def composed(earlier: BufferedWrite, later: BufferedWrite, /) -> BufferedWrite:
    if later.operation != "patch":
        return later
    if earlier.operation == "delete":
        return earlier
    later_operations = later.patch_operations or []
    if earlier.operation == "patch":
        return replace(
            earlier,
            patch_operations=compact_patch_operations([*(earlier.patch_operations or []), *later_operations]),
            etag=earlier.etag if earlier.etag is not None else later.etag,
        )
    return replace(earlier, item=apply_patch_operations(earlier.item or {}, later_operations))
