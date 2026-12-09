from typing import Protocol


class IDocumentConverter(Protocol):
    async def to_markdown(self, data: bytes, /, *, media_type: str) -> str | None: ...
