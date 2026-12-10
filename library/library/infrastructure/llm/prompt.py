import json

import yaml
from pydantic import BaseModel


def context_to_prompt(*, context: BaseModel, exclude_none: bool = False) -> str:
    return str(yaml.safe_dump(json.loads(context.model_dump_json(exclude_none=exclude_none))))
