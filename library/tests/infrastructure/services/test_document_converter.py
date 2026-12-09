import io
from typing import Any

import pytest
from markitdown import FileConversionException, MissingDependencyException
from markitdown._exceptions import FailedConversionAttempt
from openpyxl import Workbook
from pptx import Presentation

from library.infrastructure.services import document_converter
from library.infrastructure.services.document_converter import DocumentConverter


async def test_to_markdown_keeps_plain_text_as_given() -> None:
    text = await DocumentConverter().to_markdown(b"Renews in March.\n", media_type="text/plain")

    assert text == "Renews in March.\n"


async def test_to_markdown_reads_a_spreadsheet_as_a_table() -> None:
    text = await DocumentConverter().to_markdown(
        __workbook([["Contact", "Role"], ["Dana Ruiz", "VP Operations"]]), media_type=__XLSX
    )

    assert text is not None
    assert "Dana Ruiz" in text
    assert "VP Operations" in text


async def test_to_markdown_reads_a_presentation() -> None:
    text = await DocumentConverter().to_markdown(__presentation("Acme account plan"), media_type=__PPTX)

    assert text is not None
    assert "Acme account plan" in text


async def test_to_markdown_returns_none_for_a_type_it_cannot_read() -> None:
    assert await DocumentConverter().to_markdown(b"\x89PNG", media_type="image/png") is None


async def test_to_markdown_returns_none_for_a_file_that_fails_to_convert() -> None:
    assert await DocumentConverter().to_markdown(__BROKEN_PDF, media_type="application/pdf") is None


async def test_to_markdown_raises_when_a_converter_is_missing_a_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(document_converter, "markitdown", lambda: __MissingPdfDependency())

    with pytest.raises(MissingDependencyException):
        await DocumentConverter().to_markdown(b"%PDF-1.7", media_type="application/pdf")


class __MissingPdfDependency:
    def convert_stream(
        self,
        *args: Any,  # noqa: ARG002
        **kwargs: Any,  # noqa: ARG002
    ) -> Any:
        missing = MissingDependencyException("pdfminer is not installed")
        raise FileConversionException(
            attempts=[FailedConversionAttempt(converter=None, exc_info=(MissingDependencyException, missing, None))]
        )


__BROKEN_PDF = b"%PDF-1.7\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n3 0 obj << /Type /Page /Contents 9 0 R >>"
__XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
__PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


def __workbook(rows: list[list[str]], /) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    for row in rows:
        sheet.append(row)
    kept = io.BytesIO()
    workbook.save(kept)
    return kept.getvalue()


def __presentation(title: str, /) -> bytes:
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[0])
    heading = slide.shapes.title
    assert heading is not None
    heading.text = title
    kept = io.BytesIO()
    presentation.save(kept)
    return kept.getvalue()
