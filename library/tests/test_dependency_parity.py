import tomllib
from importlib.metadata import version
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]
SERVING_PACKAGES = ("fastapi", "starlette")
KERNELS = ("control-plane", "library")
UNSHARED_DIRECTORIES = {"node_modules", ".venv"}


def locked_packages(lock: Path, /) -> dict[str, str]:
    return {package["name"]: package["version"] for package in tomllib.loads(lock.read_text())["package"]}


def kernel_locks() -> list[Path]:
    candidates = {
        lock
        for pattern in ("*/uv.lock", "*/*/uv.lock", "*/*/*/uv.lock")
        for lock in REPOSITORY.glob(pattern)
        if UNSHARED_DIRECTORIES.isdisjoint(lock.relative_to(REPOSITORY).parts)
    }
    return sorted(lock for lock in candidates if any(kernel in locked_packages(lock) for kernel in KERNELS))


@pytest.mark.parametrize("lock", kernel_locks(), ids=lambda lock: str(lock.parent.relative_to(REPOSITORY)))
def test_the_library_is_tested_on_the_web_framework_every_package_on_the_kernel_serves_it_with(lock: Path) -> None:
    locked = {name: found for name, found in locked_packages(lock).items() if name in SERVING_PACKAGES}

    assert locked == {package: version(package) for package in SERVING_PACKAGES}


def backend_package_locks() -> set[Path]:
    return {
        manifest.parent / "uv.lock"
        for pattern in ("services/*/pyproject.toml", "apps/*/pyproject.toml")
        for manifest in REPOSITORY.glob(pattern)
    }


def test_every_package_on_the_kernel_is_checked() -> None:
    checked = set(kernel_locks())

    assert {REPOSITORY / "control-plane/uv.lock", REPOSITORY / "library/uv.lock"} <= checked
    assert backend_package_locks() <= checked
