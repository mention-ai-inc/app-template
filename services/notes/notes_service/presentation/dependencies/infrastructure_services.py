from typing import Annotated

from fastapi import Depends

from control_plane.application.ports.cache import IAsyncCache
from control_plane.presentation.auth.confirmation import ConfirmationTokens
from library.presentation.dependencies import get_cache
from notes_service.domain.interfaces.summarizer import ISummarizer
from notes_service.infrastructure.services.summarizer.service import Summarizer


def get_summarizer() -> ISummarizer:
    return Summarizer()


def get_confirmation_tokens(cache: Annotated[IAsyncCache, Depends(get_cache)]) -> ConfirmationTokens:
    return ConfirmationTokens(cache=cache)
