import json
from pathlib import Path
from typing import Any

import pytest
from mention_template import setup

OTHER_PLUGINS: list[Any] = [
    "expo-router",
    ["expo-build-properties", {"ios": {"deploymentTarget": "26.0"}}],
]
APP = {
    "expo": {
        "name": "Acme",
        "ios": {"bundleIdentifier": "com.example.acme"},
        "android": {"package": "com.example.acme"},
        "plugins": [*OTHER_PLUGINS, "@sentry/react-native"],
    }
}


def rendered_plugins(tmp_path: Path, sentry: bool) -> list[Any]:
    provider = tmp_path / setup.PROVIDER
    provider.parent.mkdir(parents=True)
    provider.write_text(json.dumps({"cloud": "aws", "fields": []}))
    config: dict[str, Any] = {
        "cloud_values": {},
        "github_repository": "",
        "domain": "",
        "clerk": {},
        "slug": "sample",
        "display_name": "Sample",
        "monitoring": {"sentry": sentry, "logfire": False},
    }
    outputs = setup.render(tmp_path, config, {"apps/mobile/app.json": json.dumps(APP)})
    return json.loads(outputs["apps/mobile/app.json"])["expo"]["plugins"]


@pytest.mark.parametrize("sentry", [True, False])
def test_mobile_sentry_plugin_follows_the_monitoring_choice(tmp_path: Path, sentry: bool) -> None:
    plugins = rendered_plugins(tmp_path, sentry)
    assert ("@sentry/react-native" in plugins) is sentry
    assert plugins[: len(OTHER_PLUGINS)] == OTHER_PLUGINS
