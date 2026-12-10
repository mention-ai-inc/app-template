from typing import Any

from control_plane.domain.value_objects.users import UserRole

TOOL_EXTENSION = "x-tool"


def tool(*, name: str, description: str, who_may_call: tuple[UserRole, ...], asks_first: bool) -> dict[str, Any]:
    """Declare a route as a tool an agent may call.

    `asks_first` marks a route that changes something a person must confirm: it answers a preview and a confirmation
    token until it is called again with that token (see `ConfirmationTokens.ask_first`).
    Pass as `openapi_extra=tool(...)`, or merge it with `withheld_words()` into one `openapi_extra` mapping.
    """
    if not who_may_call:
        raise ValueError(f"Tool {name} names no one who may call it.")
    return {
        TOOL_EXTENSION: {
            "name": name,
            "description": description,
            "who_may_call": [role.value for role in who_may_call],
            "asks_first": asks_first,
        }
    }
