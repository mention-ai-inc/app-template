from __future__ import annotations

import re
import sys
from pathlib import Path

SERVICES_CONFIGURATION = Path("infrastructure/terraform/configurations/services/terraform.tfvars")
DEPLOYABLE_MAPS = ("services", "apps")
TOKEN = re.compile(
    r'(?P<skip>\s+|#[^\n]*|//[^\n]*|/\*.*?\*/)'
    r'|(?P<string>"(?:[^"\\]|\\.)*")'
    r"|(?P<name>[A-Za-z_][A-Za-z0-9_-]*)"
    r"|(?P<open>[{\[(])"
    r"|(?P<close>[}\])])"
    r"|(?P<assign>[=:])"
    r"|(?P<other>[^\s])",
    re.DOTALL,
)


class MalformedConfiguration(ValueError):
    pass


def tokens(text: str) -> list[tuple[str, str]]:
    found = []
    for match in TOKEN.finditer(text):
        kind = match.lastgroup
        if kind and kind != "skip":
            value = match.group()
            found.append((kind, value[1:-1] if kind == "string" else value))
    return found


def map_keys(found: list[tuple[str, str]], start: int) -> tuple[list[str], int]:
    keys = []
    depth = 1
    index = start
    while depth:
        if index >= len(found):
            raise MalformedConfiguration("A map is never closed")
        kind, value = found[index]
        if kind == "open":
            depth += 1
        elif kind == "close":
            depth -= 1
        elif (
            depth == 1
            and kind in ("name", "string")
            and index + 1 < len(found)
            and found[index + 1][0] == "assign"
        ):
            keys.append(value)
        index += 1
    return keys, index


def declared_deployables(text: str) -> list[str]:
    found = tokens(text)
    declared: dict[str, list[str]] = {}
    depth = 0
    index = 0
    while index < len(found):
        kind, value = found[index]
        if (
            depth == 0
            and kind == "name"
            and value in DEPLOYABLE_MAPS
            and found[index + 1 : index + 3] == [("assign", "="), ("open", "{")]
        ):
            declared[value], index = map_keys(found, index + 3)
            continue
        if kind == "open":
            depth += 1
        elif kind == "close":
            depth -= 1
        index += 1
    if "services" not in declared:
        raise MalformedConfiguration("The services configuration declares no services map")
    names = [name for keys in declared.values() for name in keys]
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise MalformedConfiguration(f"Declared more than once: {', '.join(repeated)}")
    return sorted(names)


def main(root: Path) -> int:
    try:
        names = declared_deployables((root / SERVICES_CONFIGURATION).read_text())
    except (OSError, MalformedConfiguration) as error:
        print(f"{SERVICES_CONFIGURATION}: {error}", file=sys.stderr)
        return 1
    for name in names:
        print(name)
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()))
