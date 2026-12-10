from typing import Any

WITHHELD_WORDS_EXTENSION = "x-withheld-words"


def withheld_words() -> dict[str, Any]:
    """Mark a route whose words no log, trace or error report may keep.

    The route's body is logged as a placeholder, and its validation errors and exceptions without their values or
    messages. Its URL is still logged, so the route must take its words in the body, never the query.
    Pass as `openapi_extra=withheld_words()`, or merge it into another `openapi_extra` mapping.
    """
    return {WITHHELD_WORDS_EXTENSION: True}


def declares_withheld_words(openapi_extra: dict[str, Any] | None, /) -> bool:
    return bool(openapi_extra and openapi_extra.get(WITHHELD_WORDS_EXTENSION))
