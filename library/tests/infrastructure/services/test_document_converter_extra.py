import importlib
import sys

import pytest

CONVERTER = "library.infrastructure.services.document_converter"


def test_the_converter_names_the_extra_it_needs_when_markitdown_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "markitdown", None)
    monkeypatch.delitem(sys.modules, CONVERTER, raising=False)

    with pytest.raises(ModuleNotFoundError, match=r"library\[documents\]"):
        importlib.import_module(CONVERTER)
