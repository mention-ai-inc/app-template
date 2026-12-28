from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from mention_template.setup import configuration, deployables


def _merged_into_main(event_name: str, event: dict[str, Any]) -> bool:
    if event_name == "push":
        return event.get("ref") == "refs/heads/main" and not event.get("created", False)
    return event_name == "pull_request" and event.get("pull_request", {}).get("merged") is True


def plan(config: dict[str, Any], event_name: str, event: dict[str, Any], available: list[str]) -> dict[str, str]:
    merged = _merged_into_main(event_name, event)
    manual = event_name == "workflow_dispatch"
    inputs: dict[str, Any] = event.get("inputs") or {}
    target = "demo" if merged else inputs.get("environment", "production")
    if target not in ("demo", "production"):
        raise ValueError("Select demo or production")

    def selected(name: str) -> bool:
        value = inputs.get(name, False)
        if type(value) is bool:
            return value
        if value in ("true", "false"):
            return value == "true"
        raise ValueError("Deployment selections must be booleans")

    enabled = manual or (merged and config.get("deployment", {"auto_demo": True})["auto_demo"])
    selections = {
        surface: enabled and config["surfaces"][surface] and (merged or selected(surface))
        for surface in ("web", "mcp", "admin")
    }
    requested = inputs.get("services", "")
    if not isinstance(requested, str):
        raise ValueError("Select services as a space-separated list of names")
    names = requested.replace(",", " ").split()
    unknown = sorted(set(names) - set(available))
    if unknown:
        raise ValueError(f"Unknown services or apps: {', '.join(unknown)}")
    deployed = [service for service in available if enabled and (merged or service in names)]
    operations = enabled and manual and selected("terraform_operations")
    full_demo = (
        enabled
        and target == "demo"
        and deployed == available
        and all(not config["surfaces"][surface] or selections[surface] for surface in selections)
    )
    result = {
        "enabled": enabled,
        "merged": merged,
        "terraform_operations": operations,
        "full_demo": full_demo,
        **selections,
    }
    return {
        "target": target,
        "services": " ".join(deployed),
        **{key: str(value).lower() for key, value in result.items()},
    }


def main(root: Path) -> None:
    config = (
        configuration(root)
        if (root / "project.json").exists()
        else {"surfaces": dict.fromkeys(("web", "mcp", "admin"), True), "deployment": {"auto_demo": True}}
    )
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if not event_path:
        print(
            "No GitHub event (GITHUB_EVENT_PATH is unset), so this is not a deployment plan. "
            "The services and backend apps a deployment can name:",
            file=sys.stderr,
        )
        for name in deployables(root):
            print(name)
        return
    event = json.loads(Path(event_path).read_text())
    for key, value in plan(config, os.environ["GITHUB_EVENT_NAME"], event, deployables(root)).items():
        print(f"{key}={value}")
