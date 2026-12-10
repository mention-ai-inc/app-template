from library._testutils.document_converter import FakeDocumentConverter


async def test_the_fake_converter_reads_bytes_as_text() -> None:
    assert await FakeDocumentConverter().to_markdown(b"Renews in March.", media_type="text/plain") == "Renews in March."


async def test_the_fake_converter_cannot_read_opaque_bytes() -> None:
    assert await FakeDocumentConverter().to_markdown(b"\x00", media_type="application/octet-stream") is None
