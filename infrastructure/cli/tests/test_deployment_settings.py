import json
import subprocess
from pathlib import Path

import pytest
from mention_template import deployment
from mention_template.deployment import plan
from mention_template.setup import backend_apps, deployables, services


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


@pytest.mark.parametrize("auto", [True, False])
def test_a_push_to_main_deploys_like_a_merge(auto: bool) -> None:
    config = {"surfaces": {"web": True, "mcp": True, "admin": True}, "deployment": {"auto_demo": auto}}
    pushed = plan(config, "push", {"ref": "refs/heads/main", "created": False}, ["billing", "notes"])
    assert pushed == plan(config, "pull_request", {"pull_request": {"merged": True}}, ["billing", "notes"])
    assert pushed["enabled"] == str(auto).lower()


@pytest.mark.parametrize(
    "event", [{"ref": "refs/heads/main", "created": True}, {"ref": "refs/heads/feature", "created": False}]
)
def test_a_push_that_creates_main_or_goes_elsewhere_does_not_deploy(event: dict[str, object]) -> None:
    result = plan({"surfaces": {"web": True, "mcp": True, "admin": True}}, "push", event, ["notes"])
    assert result["enabled"] == "false"
    assert result["services"] == ""


def test_unmerged_pr_does_not_deploy() -> None:
    config = {"surfaces": {"web": True, "mcp": True, "admin": True}}
    result = plan(config, "pull_request", {"pull_request": {"merged": False}}, ["notes"])
    assert result["enabled"] == "false"
    assert result["services"] == ""


def test_invalid_environment_is_rejected() -> None:
    with pytest.raises(ValueError, match="Select"):
        plan({"surfaces": {}}, "workflow_dispatch", {"inputs": {"environment": "unexpected"}}, [])


def _service(root: Path, name: str) -> None:
    if not (root / ".git").exists():
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "services" / name).mkdir(parents=True, exist_ok=True)
    (root / "services" / name / "README.md").write_text(f"{name}\n")


@pytest.mark.parametrize("names", [[], ["notes"], ["billing", "notes"]])
def test_services_are_the_directories_under_services_holding_a_file_git_sees(tmp_path: Path, names: list[str]) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "services").mkdir()
    (tmp_path / "services/README.md").write_text("slot\n")
    (tmp_path / "services/.cache/notes").mkdir(parents=True)
    (tmp_path / "services/.cache/notes/x").write_text("x\n")
    (tmp_path / "services/empty").mkdir()
    for name in names:
        _service(tmp_path, name)
    assert services(tmp_path) == names


def test_a_removed_service_whose_ignored_files_remain_is_not_a_service(tmp_path: Path) -> None:
    _service(tmp_path, "notes")
    _service(tmp_path, "billing")
    (tmp_path / ".gitignore").write_text(".venv/\nnode_modules/\n")
    (tmp_path / "services/notes/.venv/lib").mkdir(parents=True)
    (tmp_path / "services/notes/.venv/lib/site.py").write_text("x\n")
    (tmp_path / "services/notes/node_modules").mkdir()
    (tmp_path / "services/notes/node_modules/x.js").write_text("x\n")
    (tmp_path / "services/notes/README.md").unlink()
    assert services(tmp_path) == ["billing"]


def test_a_service_git_tracks_counts_until_its_files_are_gone(tmp_path: Path) -> None:
    _service(tmp_path, "notes")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    assert services(tmp_path) == ["notes"]
    (tmp_path / "services/notes/README.md").unlink()
    assert services(tmp_path) == []


def test_main_emits_the_derived_services(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("notes", "billing"):
        _service(tmp_path, name)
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
    _service(tmp_path, "notes")
    assert deployables(tmp_path) == ["notes"]
    _app(tmp_path, "channels")
    assert deployables(tmp_path) == ["channels", "notes"]


def test_a_name_that_is_both_a_service_and_an_app_is_refused(tmp_path: Path) -> None:
    _service(tmp_path, "channels")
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
    _service(tmp_path, "notes")
    _app(tmp_path, "channels")
    (tmp_path / "apps/web").mkdir()
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"inputs": {"environment": "production", "services": "channels notes"}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    deployment.main(tmp_path)
    assert "services=channels notes" in capsys.readouterr().out.splitlines()


def test_main_refuses_a_directory_that_is_not_a_backend_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _service(tmp_path, "notes")
    (tmp_path / "apps/web").mkdir(parents=True)
    event = tmp_path / "event.json"
    event.write_text(json.dumps({"inputs": {"environment": "production", "services": "web"}}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    with pytest.raises(ValueError, match="Unknown services or apps: web"):
        deployment.main(tmp_path)


def test_main_outside_github_lists_the_deployables_and_says_it_is_not_a_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _service(tmp_path, "notes")
    _app(tmp_path, "channels")
    monkeypatch.delenv("GITHUB_EVENT_PATH", raising=False)
    monkeypatch.delenv("GITHUB_EVENT_NAME", raising=False)

    deployment.main(tmp_path)

    captured = capsys.readouterr()
    assert captured.out.splitlines() == ["channels", "notes"]
    assert "not a deployment plan" in captured.err
