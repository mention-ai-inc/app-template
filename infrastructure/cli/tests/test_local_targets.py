from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = (
    "infrastructure/cli/local/run-mobile",
    "infrastructure/cli/local/run-walk",
    "infrastructure/cli/local/run-web",
    "infrastructure/cli/local/validate-data",
    "infrastructure/cli/_bin/m",
    "infrastructure/cli/_helpers/link-main-env",
    "infrastructure/cli/_helpers/set-feature-environment",
    "infrastructure/cli/_helpers/validation_outcome.py",
)
VALIDATE_HOOK = "infrastructure/cli/language/validate-data"
HELPER = "infrastructure/cli/_helpers/set-feature-environment"
PROVIDER_HOOK = "infrastructure/cli/provider/feature-environment"
REPORT_ENVIRONMENT = (
    f'source {HELPER}\necho "[$FEATURE_ENVIRONMENT][$RESOLVED_ENVIRONMENT][$VITE_FEATURE_ENVIRONMENT]"\n'
)
INHERITED = ("FEATURE_ENVIRONMENT", "RESOLVED_ENVIRONMENT", "MAKEFLAGS", "MAKELEVEL", "MFLAGS")
REFUSAL = ("FEATURE_ENVIRONMENT=demo m ...", "FEATURE_ENVIRONMENT=production m ...")
FAKE_PNPM = '#!/bin/bash\necho "pnpm $* in $(basename "$PWD") with $CLERK_PUBLISHABLE_KEY"\n'


def executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    repository = tmp_path / "repository"
    for script in SCRIPTS:
        (repository / script).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / script, repository / script)
    (repository / "apps/web").mkdir(parents=True)
    (repository / "apps/web/package.json").write_text(json.dumps({"scripts": {"dev": "vite"}}))
    executable(tmp_path / "bin" / "pnpm", FAKE_PNPM)
    return repository


def run(repository: Path, script: str, *arguments: str, **environment: str) -> subprocess.CompletedProcess[str]:
    path = f"{repository.parent / 'bin'}{os.pathsep}{os.environ['PATH']}"
    return subprocess.run(
        [script, *arguments],
        cwd=repository,
        text=True,
        capture_output=True,
        env={**os.environ, "PATH": path, "FEATURE_ENVIRONMENT": "walk", **environment},
    )


def install_walk(repository: Path) -> None:
    (repository / "apps/web/package.json").write_text(json.dumps({"scripts": {"walk": "playwright test"}}))
    executable(repository / "apps/web/node_modules/.bin/playwright", "#!/bin/bash\n")


def check_out(repository: Path, branch: str) -> None:
    identity = ["-c", "user.name=Walker", "-c", "user.email=walker@example.com"]
    named = "issue-1" if branch == "HEAD" else branch
    subprocess.run(["git", "init", "-q", "-b", named], cwd=repository, check=True)
    subprocess.run(["git", *identity, "commit", "-q", "--allow-empty", "-m", "x"], cwd=repository, check=True)
    if branch == "HEAD":
        subprocess.run(["git", "checkout", "-q", "--detach"], cwd=repository, check=True)


def resolve(
    repository: Path, environment: dict[str, str], *, interactive: bool = False, command: list[str] | None = None
) -> subprocess.CompletedProcess[str]:
    executable(repository / "report", f"#!/bin/bash\n{REPORT_ENVIRONMENT}")
    if interactive:
        command = ["bash", "--norc", "--noprofile", "-ic", f"{REPORT_ENVIRONMENT}echo survived"]
    else:
        command = command or ["./report"]
    inherited = {key: value for key, value in os.environ.items() if key not in INHERITED}
    return subprocess.run(
        command, cwd=repository, text=True, capture_output=True, stdin=subprocess.DEVNULL, env=inherited | environment
    )


def assert_refused(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode != 0
    assert all(line in result.stderr for line in REFUSAL), result.stderr


@pytest.mark.parametrize("environment", [{}, {"FEATURE_ENVIRONMENT": ""}])
def test_without_a_name_the_branch_names_the_environment(repository: Path, environment: dict[str, str]) -> None:
    check_out(repository, "issue-12")

    result = resolve(repository, environment)

    assert result.stdout == "[issue12][issue12][issue12]\n", result.stderr


@pytest.mark.parametrize("branch", ["main", "production", "default", "claude/x-1", "issue_12", "HEAD"])
@pytest.mark.parametrize("environment", [{}, {"FEATURE_ENVIRONMENT": ""}])
def test_a_branch_that_names_no_environment_is_refused(
    repository: Path, branch: str, environment: dict[str, str]
) -> None:
    check_out(repository, branch)

    result = resolve(repository, environment)

    assert_refused(result)
    assert f"the branch '{branch}' does not name an environment" in result.stderr
    assert result.stdout == ""


def test_outside_a_repository_nothing_names_an_environment(repository: Path) -> None:
    result = resolve(repository, {"GIT_CEILING_DIRECTORIES": str(repository.parent)})

    assert_refused(result)
    assert "there is no branch to take an environment from" in result.stderr


@pytest.mark.parametrize("branch", ["main", "issue-12"])
def test_production_is_named_explicitly_and_empty_inside_scripts(repository: Path, branch: str) -> None:
    check_out(repository, branch)

    result = resolve(repository, {"FEATURE_ENVIRONMENT": "production"})

    assert result.stdout == "[][production][]\n", result.stderr


@pytest.mark.parametrize(
    "environment", ["main", "default", "pro-duction", "wip/x", "Issue12", "12issue", "issue_12", "-", "a b", "a\nb"]
)
def test_an_invalid_name_is_refused_even_where_the_branch_is_valid(repository: Path, environment: str) -> None:
    check_out(repository, "issue-12")

    result = resolve(repository, {"FEATURE_ENVIRONMENT": environment})

    assert_refused(result)
    assert f"FEATURE_ENVIRONMENT is '{environment}', which is not an environment name" in result.stderr


@pytest.mark.parametrize("options", ["", "set -euo pipefail"])
@pytest.mark.parametrize(
    ("environment", "expected"), [("production", "[][production][]"), ("demo", "[demo][demo][demo]")]
)
def test_a_nested_script_receives_the_environment(
    repository: Path, options: str, environment: str, expected: str
) -> None:
    check_out(repository, "issue-12")
    executable(repository / "outer", f"#!/bin/bash\n{options}\n{REPORT_ENVIRONMENT}./report\n")
    executable(repository / "report", f"#!/bin/bash\n{options}\n{REPORT_ENVIRONMENT}")

    result = run(repository, "./outer", FEATURE_ENVIRONMENT=environment)

    assert result.stdout.splitlines() == [expected, expected], result.stderr


def test_a_name_given_to_a_nested_script_wins(repository: Path) -> None:
    result = resolve(repository, {"FEATURE_ENVIRONMENT": "demo", "RESOLVED_ENVIRONMENT": "production"})

    assert result.stdout == "[demo][demo][demo]\n", result.stderr


def test_the_provider_sees_production_as_empty_and_nothing_after_a_refusal(repository: Path) -> None:
    executable(repository / PROVIDER_HOOK, 'echo "provider [$FEATURE_ENVIRONMENT]"\n')

    production = resolve(repository, {"FEATURE_ENVIRONMENT": "production"})
    refused = resolve(repository, {"FEATURE_ENVIRONMENT": "main"})

    assert production.stdout.splitlines()[0] == "provider []"
    assert refused.stdout == ""


def test_a_refusal_does_not_end_an_interactive_shell(repository: Path) -> None:
    result = resolve(repository, {"FEATURE_ENVIRONMENT": "main"}, interactive=True)

    assert "survived" in result.stdout
    assert all(line in result.stderr for line in REFUSAL)


@pytest.mark.parametrize("environment", ["production", "demo"])
@pytest.mark.parametrize("resolved", [None, "production", "demo"])
def test_an_interactive_shell_never_keeps_or_uses_the_resolved_environment(
    repository: Path, environment: str, resolved: str | None
) -> None:
    check_out(repository, "issue-12")
    stale = {"RESOLVED_ENVIRONMENT": resolved} if resolved else {}

    named = resolve(repository, {"FEATURE_ENVIRONMENT": environment} | stale, interactive=True)
    unnamed = resolve(repository, stale, interactive=True)

    value = "" if environment == "production" else environment
    assert f"[{value}][][{value}]" in named.stdout
    assert "[issue12][][issue12]" in unnamed.stdout


def install_m(repository: Path) -> None:
    (repository / ".agents").mkdir()
    (repository / "infrastructure/cli/Makefile").write_text(".PHONY: report\nreport:\n\t@./report\n")


@pytest.mark.parametrize("stale", ["production", "demo"])
def test_m_ignores_a_stale_resolved_environment(repository: Path, stale: str) -> None:
    install_m(repository)
    check_out(repository, "issue-12")

    result = resolve(repository, {"RESOLVED_ENVIRONMENT": stale}, command=["infrastructure/cli/_bin/m", "report"])

    assert result.stdout == "[issue12][issue12][issue12]\n", result.stderr


@pytest.mark.parametrize("stale", ["production", "demo"])
def test_m_refuses_when_only_a_stale_resolved_environment_is_left(repository: Path, stale: str) -> None:
    install_m(repository)
    check_out(repository, "main")

    assert_refused(
        resolve(repository, {"RESOLVED_ENVIRONMENT": stale}, command=["infrastructure/cli/_bin/m", "report"])
    )


def test_m_reaches_production_and_its_nested_scripts_when_named(repository: Path) -> None:
    install_m(repository)
    check_out(repository, "main")
    executable(repository / "outer", f"#!/bin/bash\n{REPORT_ENVIRONMENT}./report\n")
    (repository / "infrastructure/cli/Makefile").write_text("nested:\n\t@./outer\n")

    result = resolve(repository, {"FEATURE_ENVIRONMENT": "production"}, command=["infrastructure/cli/_bin/m", "nested"])

    assert result.stdout.splitlines() == ["[][production][]"] * 2, result.stderr


@pytest.mark.parametrize("target", ["run-web", "validate-data", "run-walk"])
def test_a_target_without_an_environment_stops_before_doing_anything(repository: Path, target: str) -> None:
    install_walk(repository)
    install_hook(repository, [service("notes", 0)], 0)
    check_out(repository, "main")

    result = run(repository, f"infrastructure/cli/local/{target}", FEATURE_ENVIRONMENT="", RESOLVED_ENVIRONMENT="")

    assert_refused(result)
    assert "pnpm" not in result.stdout


def test_validation_without_an_environment_could_not_run(repository: Path) -> None:
    install_hook(repository, [service("notes", 0)], 0)

    result = run(repository, "infrastructure/cli/local/validate-data", FEATURE_ENVIRONMENT="main")

    assert result.returncode == 1
    assert len(result.stdout.splitlines()) == 1
    assert summary(result)["outcome"] == "could_not_run"


def test_the_walk_never_targets_production(repository: Path) -> None:
    install_walk(repository)

    result = run(repository, "infrastructure/cli/local/run-walk", FEATURE_ENVIRONMENT="production")

    assert result.returncode == 1
    assert "never targets production" in result.stderr


@pytest.mark.parametrize("environment", ["main", "wip/x", "Issue12"])
def test_the_walk_refuses_a_name_that_is_not_an_environment(repository: Path, environment: str) -> None:
    install_walk(repository)

    result = run(repository, "infrastructure/cli/local/run-walk", FEATURE_ENVIRONMENT=environment)

    assert result.returncode == 1
    assert "is not an environment name" in result.stderr


def test_the_walk_defaults_to_the_branchs_environment(repository: Path) -> None:
    install_walk(repository)
    check_out(repository, "issue-12")

    result = run(repository, "infrastructure/cli/local/run-walk", FEATURE_ENVIRONMENT="", RESOLVED_ENVIRONMENT="")

    assert result.returncode == 0, result.stderr


def test_without_a_walk_script_the_walk_says_so(repository: Path) -> None:
    result = run(repository, "infrastructure/cli/local/run-walk")

    assert result.returncode == 1
    assert "no 'walk' script" in result.stderr


def test_without_playwright_the_walk_says_how_to_install_it(repository: Path) -> None:
    (repository / "apps/web/package.json").write_text(json.dumps({"scripts": {"walk": "playwright test"}}))

    result = run(repository, "infrastructure/cli/local/run-walk")

    assert result.returncode == 1
    assert "Playwright is not installed in apps/web" in result.stderr


def test_the_walk_runs_the_web_apps_script_with_the_arguments(repository: Path) -> None:
    install_walk(repository)

    result = run(
        repository, "infrastructure/cli/local/run-walk", "--grep", "sign in", VITE_CLERK_PUBLISHABLE_KEY="pk_test"
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "pnpm run walk --grep sign in in web with pk_test"


REPORT_API_URLS = '#!/bin/bash\necho "[$VITE_API_URL][$EXPO_PUBLIC_API_URL]"\n'


REPORT_WALK_ADDRESSES = '#!/bin/bash\necho "[$VITE_API_URL][$WALK_BASE_URL]"\n'
RUN_LOCAL_ANSWERS = "printf 'm run-local'"
NOTHING_ANSWERS = "exit 7"
WEB_APP_ANSWERS = "echo '<!doctype html>'"


def install_curl(repository: Path, *, ipv4: str, ipv6: str) -> None:
    executable(
        repository.parent / "bin/curl",
        f'#!/bin/bash\n[ "${{@: -1}}" = http://localhost:3000/__run-local ] || exit 3\n'
        f'if [ "$1" = --ipv4 ]; then {ipv4}; else {ipv6}; fi\n',
    )


@pytest.mark.parametrize("ipv6", [NOTHING_ANSWERS, RUN_LOCAL_ANSWERS])
def test_the_local_walk_uses_only_the_local_address(repository: Path, ipv6: str) -> None:
    install_walk(repository)
    executable(repository.parent / "bin/pnpm", REPORT_WALK_ADDRESSES)
    install_curl(repository, ipv4=RUN_LOCAL_ANSWERS, ipv6=ipv6)

    result = run(
        repository,
        "infrastructure/cli/local/run-walk",
        FEATURE_ENVIRONMENT="local",
        VITE_API_URL="https://demoapi.acme.example.com",
        WALK_BASE_URL="https://demo.acme.example.com",
    )

    assert result.stdout == "[http://localhost:3000][]\n", result.stderr


def test_the_walk_of_a_feature_environment_needs_no_local_server(repository: Path) -> None:
    install_walk(repository)
    executable(repository.parent / "bin/pnpm", REPORT_WALK_ADDRESSES)
    install_curl(repository, ipv4=NOTHING_ANSWERS, ipv6=NOTHING_ANSWERS)

    result = run(repository, "infrastructure/cli/local/run-walk", VITE_API_URL="", WALK_BASE_URL="https://x")

    assert result.stdout == "[][https://x]\n", result.stderr


@pytest.mark.parametrize(
    ("ipv4", "ipv6", "complaint"),
    [
        (NOTHING_ANSWERS, NOTHING_ANSWERS, "start `m run-local` first"),
        (WEB_APP_ANSWERS, NOTHING_ANSWERS, "is not `m run-local`"),
        (RUN_LOCAL_ANSWERS, WEB_APP_ANSWERS, "is not `m run-local`"),
        ("exit 28", NOTHING_ANSWERS, "is not `m run-local`"),
    ],
)
def test_the_local_walk_refuses_any_other_server(repository: Path, ipv4: str, ipv6: str, complaint: str) -> None:
    install_walk(repository)
    install_curl(repository, ipv4=ipv4, ipv6=ipv6)

    result = run(repository, "infrastructure/cli/local/run-walk", FEATURE_ENVIRONMENT="local")

    assert result.returncode == 1
    assert complaint in result.stderr
    assert "pnpm" not in result.stdout


READ_WALK_ENVIRONMENT = """
const typescript = require("./apps/web/node_modules/typescript");
const source = require("fs").readFileSync("apps/web/e2e/support/environment.ts", "utf8");
const { outputText } = typescript.transpileModule(source, { compilerOptions: { module: "ESNext", target: "ES2022" } });
import("data:text/javascript," + encodeURIComponent(outputText)).then((module) => console.log(JSON.stringify(module)));
"""


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        ("local", {"IS_LOCAL": True, "BASE_URL": "http://localhost:3000", "API_BASE": "http://localhost:3000"}),
        ("demo", {"IS_LOCAL": False, "BASE_URL": "https://demo.example.com", "API_BASE": "https://prod.example.com"}),
    ],
)
def test_the_local_walks_own_calls_cannot_leave_the_machine(environment: str, expected: dict[str, object]) -> None:
    result = subprocess.run(
        ["node", "-e", READ_WALK_ENVIRONMENT],
        cwd=ROOT,
        text=True,
        capture_output=True,
        env={
            **os.environ,
            "VITE_FEATURE_ENVIRONMENT": environment,
            "VITE_API_URL": "https://prod.example.com",
            "WALK_BASE_URL": "https://demo.example.com",
        },
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == expected


@pytest.mark.parametrize("address", ["", "http://192.0.2.1:3000"])
def test_the_mobile_app_gets_the_api_address_it_was_given(repository: Path, address: str) -> None:
    (repository / "apps/mobile").mkdir()
    executable(repository.parent / "bin/pnpm", REPORT_API_URLS)

    result = run(
        repository, "infrastructure/cli/local/run-mobile", EXPO_PUBLIC_API_URL=address, VITE_API_URL="http://web"
    )

    assert result.stdout == f"[http://web][{address}]\n"


def summary(result: subprocess.CompletedProcess[str]) -> dict[str, object]:
    return json.loads(result.stdout.splitlines()[-1])


def install_hook(repository: Path, report: list[dict[str, object]], exit_code: int) -> None:
    lines = "".join(f"echo '{json.dumps(line)}'\n" for line in report)
    executable(
        repository / VALIDATE_HOOK, f'#!/bin/bash\necho "$FEATURE_ENVIRONMENT $*" >&2\n{lines}exit {exit_code}\n'
    )


def service(name: str, errors: int) -> dict[str, object]:
    error = {"service": name, "table_name": "t", "organization_id": "o", "document_id": "d", "error": "missing title"}
    return {"service": name, "total_collections": 2, "total_records_validated": 5, "errors": [error] * errors}


def test_without_a_language_there_is_no_data_to_validate(repository: Path) -> None:
    result = run(repository, "infrastructure/cli/local/validate-data", "--service", "notes")

    assert result.returncode == 0
    assert "No backend language installed" in result.stderr
    assert result.stdout.splitlines() == [
        json.dumps(
            {
                "outcome": "valid",
                "hook_exit_code": 0,
                "services": 0,
                "total_collections": 0,
                "total_records_validated": 0,
                "total_errors": 0,
            }
        )
    ]


def test_the_language_hook_validates_with_the_arguments(repository: Path) -> None:
    install_hook(repository, [service("notes", 0)], 0)

    result = run(repository, "infrastructure/cli/local/validate-data", "--service", "notes", FEATURE_ENVIRONMENT="a-b")

    assert result.returncode == 0
    assert result.stderr.strip() == "ab --service notes"
    assert result.stdout.splitlines()[0] == json.dumps(service("notes", 0))
    assert summary(result) == {
        "outcome": "valid",
        "hook_exit_code": 0,
        "services": 1,
        "total_collections": 2,
        "total_records_validated": 5,
        "total_errors": 0,
    }


@pytest.mark.parametrize("exit_code", [0, 1])
def test_errors_in_the_report_are_invalid_data(repository: Path, exit_code: int) -> None:
    install_hook(repository, [service("notes", 2), service("billing", 0)], exit_code)

    result = run(repository, "infrastructure/cli/local/validate-data")

    assert result.returncode == 1
    assert len(result.stdout.splitlines()) == 3
    assert summary(result)["outcome"] == "invalid"
    assert summary(result)["total_errors"] == 2
    assert summary(result)["services"] == 2


@pytest.mark.parametrize(
    ("report", "exit_code"),
    [
        ([], 2),
        ([service("notes", 1)], 2),
        ([], 1),
        ([service("notes", 0)], 1),
        ([service("notes", 0)], 137),
        ([{"service": "notes"}], 0),
    ],
)
def test_a_hook_that_could_not_finish_is_never_read_as_valid_or_invalid(
    repository: Path, report: list[dict[str, object]], exit_code: int
) -> None:
    install_hook(repository, report, exit_code)

    result = run(repository, "infrastructure/cli/local/validate-data")

    assert result.returncode == 1
    assert summary(result)["outcome"] == "could_not_run"
    assert summary(result)["hook_exit_code"] == exit_code


def test_output_that_is_not_json_could_not_run(repository: Path) -> None:
    executable(repository / VALIDATE_HOOK, "#!/bin/bash\nprintf 'Traceback'\nexit 0\n")

    result = run(repository, "infrastructure/cli/local/validate-data")

    assert result.returncode == 1
    assert result.stdout.splitlines()[0] == "Traceback"
    assert summary(result)["outcome"] == "could_not_run"
