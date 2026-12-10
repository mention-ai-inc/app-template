import asyncio
import io
from functools import cache

from control_plane.infrastructure.service import InfrastructureService
from library.domain.interfaces.document_converter import IDocumentConverter

try:
    from markitdown import FileConversionException, MarkItDown, MissingDependencyException, UnsupportedFormatException
except ModuleNotFoundError as error:
    raise ModuleNotFoundError(
        "library.infrastructure.services.document_converter needs the `documents` extra: "
        "depend on `library[documents]`.",
        name=error.name,
    ) from error


@cache
def markitdown() -> MarkItDown:
    return MarkItDown(enable_plugins=False)


class DocumentConverter(IDocumentConverter, InfrastructureService):
    TEXT_MEDIA_TYPES = ("text/plain", "text/markdown", "text/x-markdown", "text/csv")
    EXTENSIONS = {
        "application/pdf": "pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
        "text/html": "html",
    }

    async def to_markdown(self, data: bytes, /, *, media_type: str) -> str | None:
        if media_type in self.TEXT_MEDIA_TYPES:
            return data.decode(errors="replace")
        extension = self.EXTENSIONS.get(media_type)
        if extension is None:
            return None
        try:
            result = await asyncio.to_thread(markitdown().convert_stream, io.BytesIO(data), file_extension=extension)
        except UnsupportedFormatException:
            return None
        except FileConversionException as error:
            missing = self.__missing_dependency(error)
            if missing is not None:
                raise missing from error
            return None
        return result.text_content

    @staticmethod
    def __missing_dependency(error: FileConversionException, /) -> MissingDependencyException | None:
        for attempt in error.attempts or []:
            if attempt.exc_info is not None and isinstance(attempt.exc_info[1], MissingDependencyException):
                return attempt.exc_info[1]
        return None
