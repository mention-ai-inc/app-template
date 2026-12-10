from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from mention_template import setup


def commit(root: Path, message: str, files: dict[str, str]) -> None:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    setup.run(root, "git", "add", ".")
    setup.run(root, "git", "commit", "-m", message)


@pytest.fixture(params=["gcp", "aws", "azure"])
def template(tmp_path: Path, request: pytest.FixtureRequest) -> tuple[Path, str]:
    cloud = str(request.param)
    root = tmp_path / "template"
    root.mkdir()
    setup.run(root, "git", "init", "--initial-branch=main")
    setup.run(root, "git", "config", "user.name", "Setup test")
    setup.run(root, "git", "config", "user.email", "test@example.com")
    setup.run(root, "git", "remote", "add", "origin", "https://example.com/template.git")
    commit(
        root,
        "Base",
        {
            ".agents/rules.json": "{}",
            "infrastructure/cli/Makefile": "init:\n\t@true\n",
            "packages/acme-api/package.json": '{"name":"@packages/acme-api"}',
            "packages/acme-api-client/package.json": '{"name":"@packages/acme-api-client"}',
            "packages/acme-tools/pyproject.toml": '[project]\nname = "acme-tools"\n',
            "packages/acme-tools/acme_tools/__init__.py": "",
            "internal/admin/pyproject.toml": '[project]\ndependencies = ["acme-tools"]\n',
            "apps/web/index.html": "<title>acme</title>",
            "apps/mobile/app.json": '{"expo":{"name":"Acme","slug":"acme"}}',
            "README.md": "Acme uses acme at mention-ai-inc/app-template",
            ".github/workflows/pull-request-checks.yaml": "jobs:\n  run-checks: {}\n",
            ".github/workflows/template-checks.yaml": "jobs:\n  launcher: {}\n",
            ".github/workflows/template-release.yaml": "jobs:\n  build: {}\n",
            "docs/template-releases.md": "# Template launcher releases\n",
        },
    )
    setup.run(root, "git", "branch", "lang/python")
    setup.run(root, "git", "branch", f"cloud/{cloud}")
    setup.run(root, "git", "switch", "lang/python")
    commit(
        root,
        "Python backend",
        {
            "library/settings.py": 'DOMAIN = "acme.example.com"\n',
            setup.LANGUAGE: json.dumps({"language": "python"}),
        },
    )
    setup.run(root, "git", "switch", f"cloud/{cloud}")
    metadata = {
        "cloud": cloud,
        "fields": [
            {
                "key": "account",
                "pattern": "[0-9]{12}",
                "description": "Account",
                "mappings": [{"placeholder": "000000000000", "paths": ["infrastructure/terraform/settings.tf"]}],
            }
        ],
        "checks": [],
    }
    commit(
        root,
        f"{cloud} provider",
        {
            f"control-plane/providers/{cloud}/pyproject.toml": '[project]\nname = "provider"\n',
            "infrastructure/terraform/settings.tf": 'account = "000000000000"\n',
            "infrastructure/cli/provider/helpers/acr-login": "TOKEN_LOGIN_USERNAME=00000000-0000-0000-0000-000000000000\n",
            "infrastructure/terraform/modules/environment/feature.tf": 'clerk_publishable_key = "pk_test_REPLACE_ME"\nclerk_jwks_url = "https://feature.clerk.example.com/.well-known/jwks.json"\n',
            setup.PROVIDER: json.dumps(metadata, indent=2) + "\n",
        },
    )
    setup.run(root, "git", "switch", "-c", f"python/{cloud}", "main")
    setup.run(root, "git", "merge", "--no-edit", "lang/python")
    setup.run(root, "git", "merge", "--no-edit", f"cloud/{cloud}")
    setup.run(root, "git", "switch", "main")
    (root / ".env").write_text("SECRET=never-export-this")
    (root / "README.md").write_text("Uncommitted change")
    return root, cloud


@pytest.fixture
def product(template: tuple[Path, str], tmp_path: Path) -> Path:
    root, cloud = template
    destination = tmp_path / "new-product"
    setup.new_project(root, "python", cloud, destination)
    config = setup.load(destination / setup.CONFIG)
    config.update(display_name="New Product", domain="product.example.org", github_repository="example/new-product")
    config["cloud_values"]["account"] = "123456789012"
    config["clerk"]["feature"] = {
        "publishable_key": "pk_test_example",
        "jwks_url": "https://feature.example.org/.well-known/jwks.json",
    }
    setup.save(destination / setup.CONFIG, config)
    return destination


def test_export_uses_committed_snapshot_without_credentials_or_history(
    product: Path, template: tuple[Path, str]
) -> None:
    root, cloud = template
    config = setup.load(product / setup.CONFIG)
    assert config["source"]["revision"] == setup.run(root, "git", "rev-parse", f"python/{cloud}")
    assert config["language"] == "python"
    assert config["cloud"] == cloud
    assert (product / "README.md").read_text().startswith("Acme")
    assert not (product / ".env").exists()
    assert (root / "README.md").read_text() == "Uncommitted change"
    assert setup.run(product, "git", "symbolic-ref", "--short", "HEAD") == "main"
    assert setup.run(product, "git", "remote") == ""
    assert [path.parent.name for path in (product / "control-plane/providers").glob("*/pyproject.toml")] == [cloud]
    assert (product / "library/settings.py").is_file()
    assert f"using python on {cloud}" in (product / "docs/setup-verification.md").read_text()


MAINTAINER_TARGETS = (
    "test-template-launcher",
    "test-template-release",
    "build-template-release",
    "test-project-exports",
    "sync-branches",
    "check-branches",
)


def test_a_generated_product_leaves_out_the_template_maintainer_material(product: Path) -> None:
    for relative in setup.TEMPLATE_ONLY:
        assert not (product / relative).exists(), relative
    assert (product / ".github/workflows/pull-request-checks.yaml").is_file()


def test_every_workflow_that_runs_a_maintainer_target_is_left_out_of_products() -> None:
    root = Path(__file__).resolve().parents[3]
    for workflow in sorted((root / ".github/workflows").glob("*.y*ml")):
        relative = workflow.relative_to(root).as_posix()
        targets = [target for target in MAINTAINER_TARGETS if f"m {target}" in workflow.read_text()]
        assert not targets or relative in setup.TEMPLATE_ONLY, f"{relative} runs {', '.join(targets)}"


def test_missing_leaf_is_reported(template: tuple[Path, str], tmp_path: Path) -> None:
    root, cloud = template
    with pytest.raises(ValueError, match=f"Fetch ts/{cloud} before creating a project"):
        setup.new_project(root, "ts", cloud, tmp_path / "ts-product")
    assert not (tmp_path / "ts-product").exists()


def test_parent_branches_are_not_exportable(template: tuple[Path, str], tmp_path: Path) -> None:
    root, cloud = template
    setup.run(root, "git", "branch", f"ts/{cloud}", f"cloud/{cloud}")
    with pytest.raises(ValueError, match="No backend language found"):
        setup.new_project(root, "ts", cloud, tmp_path / "ts-product")
    assert not (tmp_path / "ts-product").exists()


def test_nonempty_destination_is_untouched(template: tuple[Path, str], tmp_path: Path) -> None:
    root, cloud = template
    destination = tmp_path / "existing"
    destination.mkdir()
    (destination / "keep").write_text("mine")
    with pytest.raises(ValueError, match="absent or empty"):
        setup.new_project(root, "python", cloud, destination)
    assert (destination / "keep").read_text() == "mine"


def test_preview_does_not_mutate(product: Path) -> None:
    before = {path: path.read_bytes() for path in product.rglob("*") if path.is_file()}
    setup.configure(product, False)
    assert before == {path: path.read_bytes() for path in product.rglob("*") if path.is_file()}


def test_apply_renames_and_preserves_protocol_constants(product: Path) -> None:
    with patch.object(setup, "regenerate") as regeneration:
        setup.configure(product, True)
        assert regeneration.call_count == 1
    assert (
        json.loads((product / "packages/new-product-api/package.json").read_text())["name"]
        == "@packages/new-product-api"
    )
    assert not (product / "packages/acme-api/package.json").exists()
    assert not (product / "packages/acme-tools/pyproject.toml").exists()
    assert (product / "packages/new-product-tools/pyproject.toml").read_text() == (
        '[project]\nname = "new-product-tools"\n'
    )
    assert (product / "packages/new-product-tools/acme_tools/__init__.py").is_file()
    assert (product / "packages/new-product-api-client/package.json").is_file()
    assert not (product / "packages/acme-api").exists()
    assert not (product / "packages/acme-tools").exists()
    assert '"new-product-tools"' in (product / "internal/admin/pyproject.toml").read_text()
    assert 'account = "123456789012"' in (product / "infrastructure/terraform/settings.tf").read_text()
    assert (
        "00000000-0000-0000-0000-000000000000"
        in (product / "infrastructure/cli/provider/helpers/acr-login").read_text()
    )
    assert (product / "apps/web/index.html").read_text() == "<title>New Product</title>"
    assert "feature.example.org" in (product / "infrastructure/terraform/modules/environment/feature.tf").read_text()
    assert setup.load(product / "infrastructure/terraform/configurations/services/project.auto.tfvars.json") == {
        "enable_sentry": False,
        "enable_logfire": False,
    }


def test_repeat_apply_is_noop_and_allows_unrelated_product_edits(product: Path) -> None:
    with patch.object(setup, "regenerate") as regeneration:
        setup.configure(product, True)
        path = product / "library/settings.py"
        path.write_text(path.read_text() + 'PRODUCT_SETTING = "mine"\n')
        setup.configure(product, True)
        assert regeneration.call_count == 1
        assert "PRODUCT_SETTING" in path.read_text()


def test_changed_input_reports_conflicting_manual_edit(product: Path) -> None:
    with patch.object(setup, "regenerate"):
        setup.configure(product, True)
    path = product / "library/settings.py"
    path.write_text(path.read_text() + "CUSTOM = True\n")
    config = setup.load(product / setup.CONFIG)
    config["domain"] = "changed.example.org"
    setup.save(product / setup.CONFIG, config)
    with pytest.raises(ValueError, match="Manual edits conflict"):
        setup.configure(product, True)
    assert "CUSTOM" in path.read_text()


def test_interrupted_write_rolls_back_on_next_apply(product: Path) -> None:
    original = Path.write_bytes
    failed = False

    def fail_once(path: Path, data: bytes) -> int:
        nonlocal failed
        if path.name == "index.html" and not failed:
            failed = True
            raise OSError("interrupted")
        return original(path, data)

    with patch.object(Path, "write_bytes", fail_once), pytest.raises(OSError, match="interrupted"):
        setup.configure(product, True)
    assert not (product / setup.JOURNAL).exists()
    assert (product / "apps/web/index.html").read_text() == "<title>acme</title>"
    with patch.object(setup, "regenerate"):
        setup.configure(product, True)
    assert (product / "apps/web/index.html").read_text() == "<title>New Product</title>"


def test_regeneration_failure_is_resumable(product: Path) -> None:
    with patch.object(setup, "regenerate", side_effect=ValueError("install failed")), pytest.raises(ValueError):
        setup.configure(product, True)
    assert setup.load(product / setup.STATE)["regenerate_pending"]
    with patch.object(setup, "regenerate") as regeneration:
        setup.configure(product, True)
        assert regeneration.call_count == 1
    assert not setup.load(product / setup.STATE)["regenerate_pending"]


def test_enable_optional_integrations(product: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with patch.object(setup, "regenerate"):
        setup.configure(product, True)
        config = setup.load(product / setup.CONFIG)
        config["monitoring"] = {"sentry": True, "logfire": True}
        config["surfaces"].update(admin=True, mcp=True, mobile=True)
        setup.save(product / setup.CONFIG, config)
        setup.configure(product, True)
    setup.settings(product, True)
    assert "mcp=true" in capsys.readouterr().out
    assert setup.load(product / "infrastructure/terraform/configurations/admin/project.auto.tfvars.json")[
        "enable_sentry"
    ]


def test_secret_fields_are_rejected(product: Path) -> None:
    config = setup.load(product / setup.CONFIG)
    config["clerk"]["feature"]["secret_key"] = "never-record"
    setup.save(product / setup.CONFIG, config)
    with pytest.raises(ValueError, match="Only public Clerk"):
        setup.configuration(product)


def test_local_doctor_reports_missing_tools_without_cloud_calls(
    product: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    with patch.object(setup.shutil, "which", return_value=None), patch.object(setup, "run") as command:
        assert setup.doctor(product, "local", True) == 1
        command.assert_not_called()
    result = json.loads(capsys.readouterr().out)
    assert any(check["status"] == "blocked" for check in result["checks"])


@pytest.mark.parametrize("names", [[], ["notes"], ["billing", "notes"]])
def test_demo_doctor_checks_the_health_of_every_service(
    product: Path, capsys: pytest.CaptureFixture[str], names: list[str]
) -> None:
    for name in names:
        (product / "services" / name).mkdir(parents=True)
        (product / "services" / name / "README.md").write_text(f"{name}\n")
    with (product / ".gitignore").open("a") as ignored:
        ignored.write(".venv/\n")
    (product / "services/removed/.venv").mkdir(parents=True)
    (product / "services/removed/.venv/pyvenv.cfg").write_text("home = /usr\n")
    capsys.readouterr()
    with (
        patch.object(setup, "provider_diagnostics", return_value=[]),
        patch.object(setup.urllib.request, "urlopen", side_effect=OSError("offline")),
    ):
        setup.doctor(product, "demo", True)
    checks = json.loads(capsys.readouterr().out)["checks"]
    health = {check["check"]: check["detail"] for check in checks if check["check"].endswith("-health")}
    assert health == {f"{name}-health": f"https://demoapi.product.example.org/rest/{name}/health" for name in names}


def test_regeneration_stops_on_first_failed_command(product: Path) -> None:
    with patch.object(setup.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)) as command:
        with pytest.raises(ValueError, match="m init failed"):
            setup.regenerate(product)
        assert command.call_count == 1


def test_regeneration_formats_the_rewritten_python_files_once_tools_are_installed(product: Path) -> None:
    with patch.object(setup.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as command:
        setup.regenerate(product, ["library/settings.py"])

    assert [call.args[0][-2:] if call.args[0][0] == "uv" else call.args[0][-1:] for call in command.call_args_list] == [
        ["init"],
        ["format", "library/settings.py"],
        ["compile-api"],
        ["sync-agent-parity"],
    ]


def test_a_failed_format_stops_regeneration(product: Path) -> None:
    results = [subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 1)]
    with (
        patch.object(setup.subprocess, "run", side_effect=results) as command,
        pytest.raises(ValueError, match="Formatting"),
    ):
        setup.regenerate(product, ["library/settings.py"])
    assert command.call_count == 2


def _format(root: Path, python_files: list[str] | None = None) -> None:
    for relative in python_files or []:
        path = root / relative
        path.write_text(path.read_text().replace('"', "'"))


def test_configure_formats_the_python_files_it_rewrites_and_keeps_them_its_own(product: Path) -> None:
    with patch.object(setup, "regenerate", side_effect=_format) as regeneration:
        setup.configure(product, True)
        assert "library/settings.py" in regeneration.call_args.args[1]
        assert (product / "library/settings.py").read_text() == "DOMAIN = 'product.example.org'\n"

        config = setup.load(product / setup.CONFIG)
        config["domain"] = "changed.example.org"
        setup.save(product / setup.CONFIG, config)
        setup.configure(product, True)

    assert (product / "library/settings.py").read_text() == "DOMAIN = 'changed.example.org'\n"


def test_a_formatted_file_edited_by_hand_still_conflicts(product: Path) -> None:
    with patch.object(setup, "regenerate", side_effect=_format):
        setup.configure(product, True)
    path = product / "library/settings.py"
    path.write_text(path.read_text() + "CUSTOM = True\n")
    config = setup.load(product / setup.CONFIG)
    config["domain"] = "changed.example.org"
    setup.save(product / setup.CONFIG, config)
    with patch.object(setup, "regenerate"), pytest.raises(ValueError, match="Manual edits conflict"):
        setup.configure(product, True)


@pytest.mark.parametrize("value", [True, False, None])
def test_auto_demo_compatibility(product: Path, capsys: pytest.CaptureFixture[str], value: bool | None) -> None:
    config = setup.load(product / setup.CONFIG)
    if value is None:
        config.pop("deployment")
    else:
        config["deployment"] = {"auto_demo": value}
    setup.save(product / setup.CONFIG, config)
    setup.settings(product, True)
    assert f"auto_demo={str(value is not False).lower()}" in capsys.readouterr().out


@pytest.mark.parametrize("value", ["false", 0, None, {}, {"auto_demo": True, "unknown": True}])
def test_invalid_deployment_settings(product: Path, value: object) -> None:
    config = setup.load(product / setup.CONFIG)
    config["deployment"] = value if isinstance(value, dict) or value is None else {"auto_demo": value}
    setup.save(product / setup.CONFIG, config)
    with pytest.raises(ValueError, match="deployment"):
        setup.configuration(product)


def test_verification_checkpoint_preserved(product: Path) -> None:
    checkpoint = product / "docs/setup-verification.md"
    assert "unverified" in checkpoint.read_text()
    assert "Standalone launcher beta" not in checkpoint.read_text()
    original = checkpoint.read_text()
    with patch.object(setup, "regenerate"):
        setup.configure(product, True)
        assert checkpoint.read_text() == original
        checkpoint.write_text("# Setup verification\n\nSigned-in summary verified.\n")
        setup.configure(product, True)
    assert "Signed-in summary verified" in checkpoint.read_text()


def test_provider_diagnostics_rejects_unstructured_output(tmp_path: Path) -> None:
    helper = tmp_path / "infrastructure/cli/provider/helpers/doctor.py"
    helper.parent.mkdir(parents=True)
    helper.touch()
    with patch.object(setup, "run", return_value='{"token": "never-print"}'):
        result = setup.provider_diagnostics(tmp_path, "cloud")
    assert result[0]["status"] == "blocked"
    assert "never-print" not in str(result)


@pytest.mark.parametrize("name", ["north-star 2", "North-Star-2", "north_star2", "2north", "north--star"])
def test_a_directory_name_that_cannot_be_a_slug_is_refused_by_name(
    template: tuple[Path, str], tmp_path: Path, name: str
) -> None:
    root, cloud = template
    with pytest.raises(ValueError, match=f"The directory name '{name}' becomes the product's slug"):
        setup.new_project(root, "python", cloud, tmp_path / name)
    assert not (tmp_path / name).exists()


def test_a_hyphenated_name_with_digits_is_a_valid_directory(template: tuple[Path, str], tmp_path: Path) -> None:
    root, cloud = template
    setup.new_project(root, "python", cloud, tmp_path / "north-star-2")
    assert setup.load(tmp_path / "north-star-2" / setup.CONFIG)["slug"] == "north-star-2"


@pytest.mark.parametrize(
    ("source", "recorded"),
    [
        ("https://github.com/example/template.git", "https://github.com/example/template.git"),
        ("git@github.com:example/template.git", "git@github.com:example/template.git"),
        ("/Users/someone/code/template", "a local template checkout"),
        ("../template", "a local template checkout"),
    ],
)
def test_the_verification_checkpoint_never_records_a_local_path(source: str, recorded: str) -> None:
    assert setup.published_source(source) == recorded


def _declare(product: Path, *names: str) -> None:
    hook = product / setup.DECLARED_DEPLOYABLES
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/bash\n" + "".join(f"echo {name}\n" for name in names))
    hook.chmod(0o755)


def _service(product: Path, name: str) -> None:
    (product / "services" / name).mkdir(parents=True, exist_ok=True)
    (product / "services" / name / "README.md").write_text(f"{name}\n")


def _declaration_check(product: Path) -> dict[str, str]:
    [check] = setup.deployment_declarations(product)
    return check


def test_every_service_and_backend_app_declared_for_deployment_passes(product: Path) -> None:
    _service(product, "billing")
    (product / "apps/channels").mkdir(parents=True)
    (product / "apps/channels/pyproject.toml").write_text("[project]\n")
    _declare(product, "billing", "channels")

    assert _declaration_check(product)["status"] == "pass"


def test_a_service_missing_from_the_deployment_declarations_blocks(product: Path) -> None:
    _service(product, "billing")
    _service(product, "ledger")
    _declare(product, "billing", "notes")

    check = _declaration_check(product)

    assert check["status"] == "blocked"
    assert "not declared for deployment: ledger" in check["detail"]
    assert "declared but no such service or backend app: notes" in check["detail"]


def test_without_the_cloud_hook_there_is_no_declaration_check(product: Path) -> None:
    assert setup.deployment_declarations(product) == []


def _cloud_check(product: Path, capsys: pytest.CaptureFixture[str], **declared: object) -> dict[str, str]:
    metadata = setup.load(product / setup.PROVIDER)
    metadata["checks"] = [{"name": "cloud-account", "requires": [], "remedy": "Sign in", "stage": "cloud", **declared}]
    setup.save(product / setup.PROVIDER, metadata)
    capsys.readouterr()
    with patch.object(setup, "provider_diagnostics", return_value=[]):
        setup.doctor(product, "cloud", True)
    checks = json.loads(capsys.readouterr().out)["checks"]
    return next(check for check in checks if check["check"] == "cloud-account")


def test_a_failed_cloud_check_reports_the_command_s_own_error_beside_its_remedy(
    product: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    check = _cloud_check(
        product, capsys, command=["sh", "-c", "echo 'The config profile (product) could not be found' >&2; exit 255"]
    )

    assert check["status"] == "blocked"
    assert check["detail"].startswith("Sign in. ")
    assert "The config profile (product) could not be found" in check["detail"]


def test_a_cloud_check_answering_for_another_account_names_both(
    product: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    check = _cloud_check(product, capsys, command=["echo", "999999999999"], equals="{account}")

    assert check["status"] == "blocked"
    assert "'999999999999'" in check["detail"]
    assert "'123456789012'" in check["detail"]


def test_a_passing_cloud_check_passes(product: Path, capsys: pytest.CaptureFixture[str]) -> None:
    check = _cloud_check(product, capsys, command=["echo", "123456789012"], equals="{account}")

    assert check["status"] == "pass"
