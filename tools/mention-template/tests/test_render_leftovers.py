import io
import json
import re
import subprocess
import tarfile
from pathlib import Path
from unittest.mock import patch

import pytest
from mention_template import setup

ROOT = Path(__file__).resolve().parents[3]
PLACEHOLDER = re.compile(r"acme", re.IGNORECASE)
TEMPLATE_NAME = re.compile(r"mention", re.IGNORECASE)
LAUNCHER_NAMES = re.compile(r"mention[-_]template", re.IGNORECASE)
ALLOWED = (
    "tools/mention-template/**",
    "infrastructure/cli/_helpers/project_setup.py",
    "infrastructure/cli/provider/project.json",
    "infrastructure/cli/tests/test_project_setup.py",
    "infrastructure/cli/tests/test_project_exports.py",
    setup.STATE,
    "LICENSE",
    "uv.lock",
    "**/uv.lock",
    "pnpm-lock.yaml",
)


def tracked_files() -> dict[str, bytes]:
    names = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout.split(b"\0")
    return {
        name.decode(): (ROOT / name.decode()).read_bytes()
        for name in names
        if name and (ROOT / name.decode()).is_file() and not (ROOT / name.decode()).is_symlink()
    }


def snapshot(files: dict[str, bytes]) -> tuple[bytes, str, str]:
    files = dict(files)
    if setup.PROVIDER not in files:
        files[setup.PROVIDER] = json.dumps({"cloud": "aws", "fields": [], "checks": []}).encode()
    if setup.LANGUAGE not in files:
        files[setup.LANGUAGE] = json.dumps({"language": "python"}).encode()
    cloud = json.loads(files[setup.PROVIDER])["cloud"]
    language = json.loads(files[setup.LANGUAGE])["language"]
    files.setdefault(f"control-plane/providers/{cloud}/pyproject.toml", b'[project]\nname = "provider"\n')
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tree:
        for name, content in files.items():
            member = tarfile.TarInfo(name)
            member.size = len(content)
            member.mode = 0o755 if (ROOT / name).exists() and (ROOT / name).stat().st_mode & 0o111 else 0o644
            tree.addfile(member, io.BytesIO(content))
    return buffer.getvalue(), language, cloud


@pytest.fixture(scope="module")
def product(tmp_path_factory: pytest.TempPathFactory) -> Path:
    archive, language, cloud = snapshot(tracked_files())
    destination = tmp_path_factory.mktemp("render") / "harbor"
    setup.initialize_project(archive, "https://example.com/template.git", "a" * 40, language, cloud, destination)
    config = setup.load(destination / setup.CONFIG)
    config.update(display_name="Harbor", domain="harbor.example.org", github_repository="example/harbor")
    setup.save(destination / setup.CONFIG, config)
    with patch.object(setup, "regenerate"):
        setup.configure(destination, True)
    subprocess.run(
        ["python3", "infrastructure/cli/_helpers/agent_parity.py", "--sync"],
        cwd=destination,
        capture_output=True,
        check=True,
    )
    return destination


def is_allowed(relative: str, allowed: str) -> bool:
    if allowed.endswith("/**"):
        return relative.startswith(allowed[:-2])
    if allowed.startswith("**/"):
        return relative == allowed[3:] or relative.endswith(allowed[2:])
    return relative == allowed


def leftovers(product: Path, pattern: re.Pattern[str], *, ignoring: re.Pattern[str] | None = None) -> list[str]:
    found: list[str] = []
    for path in sorted(product.rglob("*")):
        relative = path.relative_to(product).as_posix()
        if not path.is_file() or relative.startswith(".git/"):
            continue
        if any(is_allowed(relative, allowed) for allowed in ALLOWED):
            continue
        try:
            text = path.read_text()
        except UnicodeDecodeError:
            continue
        if ignoring is not None:
            text = ignoring.sub("", text)
        found.extend(
            f"{relative}:{number}: {line.strip()}"
            for number, line in enumerate(text.splitlines(), start=1)
            if pattern.search(line)
        )
    return found


def test_no_placeholder_survives_a_render(product: Path) -> None:
    assert leftovers(product, PLACEHOLDER) == []


def test_no_template_name_survives_a_render_outside_the_launchers_own(product: Path) -> None:
    assert leftovers(product, TEMPLATE_NAME, ignoring=LAUNCHER_NAMES) == []


def test_no_placeholder_package_directory_is_left_behind(product: Path) -> None:
    assert sorted(path.name for path in (product / "packages").glob("acme-*")) == []
