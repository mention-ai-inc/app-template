import json
import sys
import tomllib
from argparse import ArgumentParser
from pathlib import Path
from typing import TypedDict

import git
from mention_template.setup import services

LAST_DEPLOYED_TAG = "demo-deployed"
PYTHON_MANIFEST = "pyproject.toml"


class Diff(TypedDict):
    services: list[str]
    python_apps: list[str]
    internal: list[str]
    control_plane: bool
    providers: bool
    library: bool
    web: bool
    mcp: bool
    admin: bool
    backfills: bool


def resolve_baseline(*, repo: git.Repo, compare_to: str) -> str | None:
    candidates = _baseline_candidates(repo=repo, compare_to=compare_to)
    return next((candidate for candidate in candidates if _resolves(repo=repo, revision=candidate)), None)


def _baseline_candidates(*, repo: git.Repo, compare_to: str) -> list[str]:
    if compare_to == "previous":
        return ["HEAD~1"]
    if compare_to == "main":
        return ["origin/main", "main"]
    if compare_to == "last-deployed":
        if any(tag.name == LAST_DEPLOYED_TAG for tag in repo.tags):
            return [LAST_DEPLOYED_TAG]
        return ["HEAD~1"]
    raise ValueError("Invalid comparison")


def _resolves(*, repo: git.Repo, revision: str) -> bool:
    try:
        repo.commit(revision)
    except (git.BadName, ValueError):
        return False
    return True


def every_path(*, repo: git.Repo, include_uncommitted: bool) -> set[str]:
    tracked = set(repo.git.ls_files().splitlines())
    if not include_uncommitted:
        return tracked
    return tracked | set(repo.untracked_files)


def changed_paths(*, repo: git.Repo, baseline: str, include_uncommitted: bool) -> set[str]:
    """Every path that differs from the baseline, optionally counting work nobody has committed.

    `index.diff` compares the index alone, so a working tree full of edits that were never staged
    reads as no change at all — which is how a local run selects nothing to test and says so as if
    it were good news. Diffing the baseline commit against the working tree covers staged and
    unstaged edits alike, and untracked files are folded in because a brand new test file is a
    change too.

    Deployment target selection deliberately does not ask for this: what ships should be decided by
    what is committed, not by whatever happens to be lying around in the tree.
    """
    if not include_uncommitted:
        staged: list[git.Diff] = list(repo.index.diff(baseline))
        return _paths_of(diffs=staged)

    uncommitted: list[git.Diff] = list(repo.commit(baseline).diff(None))
    return _paths_of(diffs=uncommitted) | set(repo.untracked_files)


def changed_services(*, root: Path, paths: set[str]) -> list[str]:
    changed = {parts[1] for parts in (path.split("/") for path in paths) if len(parts) >= 3 and parts[0] == "services"}
    return sorted(changed & set(services(root)))


def affected_python_packages(*, root: Path, parent: str, paths: set[str]) -> list[str]:
    affected: dict[Path, bool] = {}
    return sorted(
        package.name
        for package in _python_packages(root=root / parent)
        if _is_affected(package=package, root=root, paths=paths, affected=affected)
    )


def _python_packages(*, root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(manifest.parent for manifest in root.glob(f"*/{PYTHON_MANIFEST}"))


def _is_affected(*, package: Path, root: Path, paths: set[str], affected: dict[Path, bool]) -> bool:
    package = package.resolve()
    if package in affected:
        return affected[package]
    affected[package] = False
    if not package.is_relative_to(root.resolve()):
        return False
    prefix = f"{package.relative_to(root.resolve()).as_posix()}/"
    result = any(path.startswith(prefix) for path in paths) or any(
        _is_affected(package=dependency, root=root, paths=paths, affected=affected)
        for dependency in _path_dependencies(package=package)
    )
    affected[package] = result
    return result


def _path_dependencies(*, package: Path) -> list[Path]:
    manifest = package / PYTHON_MANIFEST
    if not manifest.is_file():
        return []
    sources = tomllib.loads(manifest.read_text()).get("tool", {}).get("uv", {}).get("sources", {})
    return [
        (package / source["path"]).resolve()
        for source in sources.values()
        if isinstance(source, dict) and isinstance(source.get("path"), str)
    ]


def _paths_of(*, diffs: list[git.Diff]) -> set[str]:
    return {path for item in diffs for path in (item.a_path, item.b_path) if path is not None}


def main() -> None:
    parser = ArgumentParser()
    parser.add_argument("--compare-to", type=str)
    parser.add_argument("--include-uncommitted", action="store_true")
    args = parser.parse_args()

    repo = git.Repo(search_parent_directories=True)
    root = Path(repo.working_tree_dir or ".")
    baseline = resolve_baseline(repo=repo, compare_to=args.compare_to)
    if baseline is None:
        print(
            f"No baseline commit for --compare-to={args.compare_to}; treating every file as changed.",
            file=sys.stderr,
        )
        paths = every_path(repo=repo, include_uncommitted=args.include_uncommitted)
    else:
        paths = changed_paths(repo=repo, baseline=baseline, include_uncommitted=args.include_uncommitted)

    diff: Diff = {
        "services": changed_services(root=root, paths=paths),
        "python_apps": affected_python_packages(root=root, parent="apps", paths=paths),
        "internal": affected_python_packages(root=root, parent="internal", paths=paths),
        "control_plane": any(path.startswith("control-plane/") for path in paths),
        "providers": any(path.startswith("control-plane/providers/") for path in paths),
        "library": any(path.startswith(("library/", "control-plane/")) for path in paths),
        "web": any(path.startswith("apps/web/") for path in paths),
        "mcp": any(path.startswith("apps/mcp/") for path in paths),
        "admin": any(path.startswith("internal/admin/") for path in paths),
        "backfills": any(path.startswith(("backfills/", "control-plane/")) for path in paths),
    }
    print(json.dumps(diff))


if __name__ == "__main__":
    main()
