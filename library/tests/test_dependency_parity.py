import tomllib
from importlib.metadata import version
from pathlib import Path

import pytest

REPOSITORY = Path(__file__).resolve().parents[2]
SERVING_PACKAGES = ("fastapi", "starlette")
KERNELS = ("control-plane", "library")
UNSHARED_DIRECTORIES = {"node_modules", ".venv"}
MAIN_OWNED_DRIFT = {
    "internal/admin": "main-owned lock serves fastapi 0.141.1 and starlette 1.6.0; main must re-lock it",
}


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


def lock_parameter(lock: Path, /) -> object:
    name = str(lock.parent.relative_to(REPOSITORY))
    marks = [pytest.mark.xfail(reason=MAIN_OWNED_DRIFT[name], strict=True)] if name in MAIN_OWNED_DRIFT else []
    return pytest.param(lock, id=name, marks=marks)


@pytest.mark.parametrize("lock", [lock_parameter(lock) for lock in kernel_locks()])
def test_the_library_is_tested_on_the_web_framework_every_package_on_the_kernel_serves_it_with(lock: Path) -> None:
    locked = {name: found for name, found in locked_packages(lock).items() if name in SERVING_PACKAGES}

    assert locked == {package: version(package) for package in SERVING_PACKAGES}


def test_every_package_on_the_kernel_is_checked() -> None:
    checked = {str(lock.parent.relative_to(REPOSITORY)) for lock in kernel_locks()}

    assert {"control-plane", "library", "services/notes"} <= checked
