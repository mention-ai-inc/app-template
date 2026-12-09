from control_plane.domain.value_objects.core import EnumValueObject


class LLMModelName(EnumValueObject):
    GEMINI_36_FLASH = "google:gemini-3.6-flash"
    GEMINI_35_FLASH_LITE = "google:gemini-3.5-flash-lite"


class EmbeddingModelName(EnumValueObject):
    GEMINI_EMBEDDING_001 = "google:gemini-embedding-001"
