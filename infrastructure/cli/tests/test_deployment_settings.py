import json
from pathlib import Path

import pytest
from mention_template import deployment
from mention_template.deployment import backend_apps, deployables, plan
from mention_template.setup import services


@pytest.mark.parametrize("auto", [True, False])
@pytest.mark.parametrize("target", ["demo", "production"])
def test_manual_overrides_pause(auto: bool, target: str) -> None:
    config = {"deployment": {"auto_demo": auto}, "surfaces": {"web": True, "mcp": False, "admin": False}}
    result = plan(
        config,
        "workflow_dispatch",
        {"inputs": {"environment": target, "services": "notes", "web": "true", "mcp": "true"}},
        ["notes"],
    )
    assert result["enabled"] == "true"
    assert result["target"] == target
    assert result["mcp"] == "false"
    assert result["services"] == "notes"
    assert result["full_demo"] == str(target == "demo").lower()


@pytest.mark.parametrize("auto", [True, False, None])
def test_merge_respects_pause(auto: bool | None) -> None:
    config = {"surfaces": {"web": True, "mcp": True, "admin": True}}
    if auto is not None:
        config["deployment"] = {"auto_demo": auto}
    result = plan(config, "pull_request", {"pull_request": {"merged": True}}, ["billing", "notes"])
    assert result["enabled"] == str(auto is not False).lower()
    assert result["full_demo"] == result["enabled"]
    assert result["services"] == ("billing notes" if auto is not False else "")
    assert result["terraform_operations"] == "false"


def test_manual_defaults_to_production_and_partial_demo_keeps_baseline() -> None:
    config = {"surfaces": {"web": True, "mcp": False, "admin": False}}
    assert plan(config, "workflow_dispatch", {"inputs": {}}, ["notes"])["target"] == "production"
    result = plan(config, "workflow_dispatch", {"inputs": {"environment": "demo", "services": "notes"}}, ["notes"])
    assert result["full_demo"] == "false"
    assert result["services"] == "notes"
    assert result["web"] == "false"


@pytest.mark.parametrize(
    ("available", "requested", "expected", "full_demo"),
    [
        ([], "", "", "true"),
        (["notes"], "", "", "false"),
        (["notes"], "notes", "notes", "true"),
        (["billing", "notes"], "notes", "notes", "false"),
        (["billing", "notes"], "notes, billing", "billing notes", "true"),
        (["billing", "notes"], " billing  notes ", "billing notes", "true"),
    ],
)
def test_manual_selection_names_services(available: list[str], requested: str, expected: str, full_demo: str) -> None:
    config = {"surfaces": {"web": True, "mcp": False, "admin": False}}
    result = plan(
        config,
        "workflow_dispatch",
        {"inputs": {"environment": "demo", "services": requested, "web": True}},
        available,
    )
    assert result["services"] == expected
    assert result["full_demo"] == full_demo


def test_unknown_service_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unknown services or apps: billing"):
        plan(
            {"surfaces": {"web": True, "mcp": False, "admin": False}},
            "workflow_dispatch",
            {"inputs": {"services": "notes billing"}},
            ["notes"],
        )


def test_unmerged_pr_does_not_deploy() -> None:
    config = {"surfaces": {"web": True, "mcp": True, "admin": True}}
    result = plan(config, "pull_request", {"pull_request": {"merged": False}}, ["notes"])
    assert result["enabled"] == "false"
    assert result["services"] == ""


def test_invalid_environment_is_rejected() -> None:
    with pytest.raises(ValueError, match="Select"):
        plan({"surfaces": {}}, "workflow_dispatch", {"inputs": {"environment": "unexpected"}}, [])


@pytest.mark.parametrize("names", [[], ["notes"], ["billing", "notes"]])
def test_services_are_the_directories_under_services(tmp_path: Path, names: list[str]) -> None:
    (tmp_path / "services").mkdir()
    (tmp_path / "services/README.md").write_text("slot\n")
    (tmp_path / "services/.cache").mkdir()
    for name in names:
        (tmp_path / "services" / name).mkdir()
    assert services(tmp_path) == names


def test_main_emits_the_derived_services(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("notes", "billing"):
        (tmp_path / "services" / name).mkdir(parents=True)
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"pull_request": {"merged": True}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    deployment.main(tmp_path)
    lines = capsys.readouterr().out.splitlines()
    assert "services=billing notes" in lines
    assert not any(line.startswith("notes=") for line in lines)


def test_main_without_services_emits_an_empty_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"inputs": {"environment": "demo", "web": "true", "mcp": "true", "admin": "true"}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    deployment.main(tmp_path)
    lines = capsys.readouterr().out.splitlines()
    assert "services=" in lines
    assert "full_demo=true" in lines


def _app(root: Path, name: str) -> None:
    (root / "apps" / name).mkdir(parents=True)
    (root / "apps" / name / "pyproject.toml").write_text("[project]\n")


def test_backend_apps_are_the_apps_with_a_python_manifest(tmp_path: Path) -> None:
    assert backend_apps(tmp_path) == []
    (tmp_path / "apps/web").mkdir(parents=True)
    (tmp_path / "apps/web/package.json").write_text("{}\n")
    assert backend_apps(tmp_path) == []
    _app(tmp_path, "channels")
    assert backend_apps(tmp_path) == ["channels"]


def test_deployables_are_services_and_backend_apps(tmp_path: Path) -> None:
    (tmp_path / "services/notes").mkdir(parents=True)
    assert deployables(tmp_path) == ["notes"]
    _app(tmp_path, "channels")
    assert deployables(tmp_path) == ["channels", "notes"]


def test_a_name_that_is_both_a_service_and_an_app_is_refused(tmp_path: Path) -> None:
    (tmp_path / "services/channels").mkdir(parents=True)
    _app(tmp_path, "channels")
    with pytest.raises(ValueError, match="Both a service and an app: channels"):
        deployables(tmp_path)


def test_a_manual_run_names_a_backend_app() -> None:
    result = plan(
        {"surfaces": {"web": True, "mcp": False, "admin": False}},
        "workflow_dispatch",
        {"inputs": {"environment": "production", "services": "channels"}},
        ["channels", "notes"],
    )
    assert result["services"] == "channels"


def test_main_emits_services_and_backend_apps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "services/notes").mkdir(parents=True)
    _app(tmp_path, "channels")
    (tmp_path / "apps/web").mkdir()
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"inputs": {"environment": "production", "services": "channels notes"}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    deployment.main(tmp_path)
    assert "services=channels notes" in capsys.readouterr().out.splitlines()


def test_main_refuses_a_directory_that_is_not_a_backend_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "services/notes").mkdir(parents=True)
    (tmp_path / "apps/web").mkdir(parents=True)
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"inputs": {"environment": "production", "services": "web"}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    with pytest.raises(ValueError, match="Unknown services or apps: web"):
        deployment.main(tmp_path)
