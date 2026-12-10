from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = (
    "infrastructure/cli/local/compile-api",
    "infrastructure/cli/code-quality/check-api-contract",
    "infrastructure/cli/_helpers/canonicalize_openapi.py",
    "infrastructure/cli/_helpers/generate_tool_manifest.py",
)
GENERATOR = "infrastructure/cli/language/generate-openapi"
SPECIFICATION = "packages/acme-api/openapi.json"
CLIENT = "packages/acme-api/src/api.d.ts"
MANIFEST = "packages/acme-tools/manifest.json"
GENERATOR_RUNS = "generator-runs"
FAKE_PNPX = """#!/bin/bash
while [ $# -gt 0 ]; do
    if [ "$1" = "-o" ]; then
        shift
        printf 'client of %s\\n' "$(shasum < "$SPECIFICATION_ARGUMENT" | cut -c1-12)" > "$1"
    elif [ "${1%.json}" != "$1" ]; then
        SPECIFICATION_ARGUMENT=$1
    fi
    shift
done
"""


def raw_spec() -> dict[str, Any]:
    return {
        "openapi": "3.1.0",
        "info": {"title": "Unified API", "version": "0.1.0"},
        "paths": {
            "/rest/notes/notes": {
                "post": {
                    "operationId": "create_note",
                    "x-tool": {
                        "name": "write_note",
                        "description": "Write a note.",
                        "who_may_call": ["member"],
                        "asks_first": False,
                    },
                    "requestBody": {
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/CreateNoteRequest"}}}
                    },
                    "responses": {"200": {"description": "OK"}},
                }
            }
        },
        "components": {
            "schemas": {
                "CreateNoteRequest": {
                    "title": "CreateNoteRequest",
                    "type": "object",
                    "required": ["body"],
                    "properties": {"body": {"title": "Body", "type": "string", "description": "What to write."}},
                }
            }
        },
    }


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
    executable(tmp_path / "bin" / "pnpx", FAKE_PNPX)
    return repository


def install_language(repository: Path, spec: dict[str, Any]) -> None:
    (repository / "raw.json").write_text(json.dumps(spec))
    executable(repository / GENERATOR, f"#!/bin/bash\necho run >> {GENERATOR_RUNS}\ncat raw.json\n")


def run(repository: Path, script: str, **environment: str) -> subprocess.CompletedProcess[str]:
    path = f"{repository.parent / 'bin'}{os.pathsep}{os.environ['PATH']}"
    return subprocess.run(
        [script], cwd=repository, text=True, capture_output=True, env={**os.environ, "PATH": path, **environment}
    )


def compile_api(repository: Path, **environment: str) -> subprocess.CompletedProcess[str]:
    result = run(repository, "infrastructure/cli/local/compile-api", **environment)
    assert result.returncode == 0, result.stdout + result.stderr
    return result


def test_one_run_of_the_generator_writes_the_contract_and_the_manifest(repository: Path) -> None:
    install_language(repository, raw_spec())

    compile_api(repository)

    assert (repository / GENERATOR_RUNS).read_text() == "run\n"
    specification = json.loads((repository / SPECIFICATION).read_text())
    assert "description" not in specification["components"]["schemas"]["CreateNoteRequest"]["properties"]["body"]
    tool = json.loads((repository / MANIFEST).read_text())["tools"][0]
    assert tool["name"] == "write_note"
    assert tool["input_schema"]["properties"]["body"] == {"type": "string", "description": "What to write."}
    assert (repository / CLIENT).read_text().startswith("client of ")


def test_a_malformed_tool_fails_the_compilation(repository: Path) -> None:
    spec = raw_spec()
    spec["paths"]["/rest/notes/notes"]["post"]["x-tool"]["who_may_call"] = []
    install_language(repository, spec)

    result = run(repository, "infrastructure/cli/local/compile-api")

    assert result.returncode != 0
    assert "write_note" in result.stderr


def test_the_output_can_be_redirected_without_touching_the_packages(repository: Path, tmp_path: Path) -> None:
    install_language(repository, raw_spec())
    output = tmp_path / "output"

    compile_api(repository, API_CONTRACT_OUTPUT=str(output))

    assert not (repository / "packages").exists()
    for file in (SPECIFICATION, CLIENT, MANIFEST):
        assert (output / file).is_file()


def test_without_a_language_the_committed_contract_and_manifest_are_kept(repository: Path, tmp_path: Path) -> None:
    install_language(repository, raw_spec())
    compile_api(repository)
    (repository / GENERATOR).unlink()
    committed = (repository / MANIFEST).read_text()
    output = tmp_path / "output"

    compile_api(repository, API_CONTRACT_OUTPUT=str(output))
    compile_api(repository)

    assert (output / MANIFEST).read_text() == committed
    assert (repository / MANIFEST).read_text() == committed


def test_without_a_language_or_a_committed_manifest_there_is_nothing_to_compile(repository: Path) -> None:
    install_language(repository, raw_spec())
    compile_api(repository)
    (repository / GENERATOR).unlink()
    (repository / MANIFEST).unlink()

    result = run(repository, "infrastructure/cli/local/compile-api")

    assert result.returncode == 1
    assert MANIFEST in result.stdout


def test_the_contract_check_passes_when_everything_is_up_to_date(repository: Path) -> None:
    install_language(repository, raw_spec())
    compile_api(repository)

    result = run(repository, "infrastructure/cli/code-quality/check-api-contract")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "API contract is up to date." in result.stdout


def test_the_contract_check_fails_on_a_stale_manifest(repository: Path) -> None:
    install_language(repository, raw_spec())
    compile_api(repository)
    (repository / MANIFEST).write_text('{\n  "tools": []\n}\n')

    result = run(repository, "infrastructure/cli/code-quality/check-api-contract")

    assert result.returncode == 1
    assert f"{MANIFEST} is out of date." in result.stdout
    assert json.loads((repository / MANIFEST).read_text()) == {"tools": []}


def no_services_spec() -> dict[str, Any]:
    return {"openapi": "3.1.0", "info": {"title": "Unified API", "version": "0.1.0"}, "paths": {}}


def test_a_language_with_no_services_compiles_an_empty_contract_and_no_tools(repository: Path) -> None:
    install_language(repository, no_services_spec())

    compile_api(repository)

    assert json.loads((repository / SPECIFICATION).read_text())["paths"] == {}
    assert json.loads((repository / MANIFEST).read_text()) == {"tools": []}
    assert (repository / CLIENT).is_file()


def test_the_contract_check_passes_on_an_empty_contract(repository: Path) -> None:
    install_language(repository, no_services_spec())
    compile_api(repository)

    result = run(repository, "infrastructure/cli/code-quality/check-api-contract")

    assert result.returncode == 0, result.stdout + result.stderr


def test_a_generator_that_prints_nothing_fails_the_compilation(repository: Path) -> None:
    executable(repository / GENERATOR, "#!/bin/bash\nexit 0\n")

    result = run(repository, "infrastructure/cli/local/compile-api")

    assert result.returncode != 0
    assert "did not print an OpenAPI document" in result.stderr
