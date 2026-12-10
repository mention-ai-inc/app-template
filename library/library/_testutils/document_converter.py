from library.domain.interfaces.document_converter import IDocumentConverter


class FakeDocumentConverter(IDocumentConverter):
    async def to_markdown(self, data: bytes, /, *, media_type: str) -> str | None:
        if media_type == "application/octet-stream":
            return None
        return data.decode()
