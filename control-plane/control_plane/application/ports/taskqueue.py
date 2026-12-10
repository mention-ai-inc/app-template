import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any, Protocol

TASK_NAME_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}")


class ITaskQueue(Protocol):
    def get_url(self, *, handled_by: str, task: str, params: dict[str, str] | None = None) -> str: ...

    async def add_task(
        self,
        *,
        handled_by: str,
        task: str,
        body: dict[str, Any],
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        scheduled_time: datetime | None = None,
        name: str | None = None,
    ) -> None: ...

    def delivery_attempt(self, headers: Mapping[str, str], /) -> int: ...
