import re
import sys
from pathlib import Path

SERVICES_TFVARS = Path("infrastructure/terraform/configurations/services/terraform.tfvars")
DECLARING_MAPS = ("services", "apps")
TOKEN = re.compile(
    r"""
    (?P<space>\s+)
    | (?P<comment>\#[^\n]*|//[^\n]*|/\*.*?\*/)
    | (?P<heredoc><<-?(?P<marker>[A-Za-z_][A-Za-z0-9_]*)\n.*?\n[ \t]*(?P=marker)(?=\n|$))
    | (?P<string>"(?:[^"\\\n]|\\.)*")
    | (?P<word>[A-Za-z0-9_.\-]+)
    | (?P<punctuation>[{}\[\]()=:,?<>!+*/%&|])
    """,
    re.VERBOSE | re.DOTALL,
)
OPENING = {"{": "}", "[": "]", "(": ")"}


def tokens(text: str, /) -> list[str]:
    found: list[str] = []
    position = 0
    while position < len(text):
        match = TOKEN.match(text, position)
        if match is None:
            raise ValueError(f"Cannot read {SERVICES_TFVARS} at offset {position}")
        position = match.end()
        if match.lastgroup in ("space", "comment"):
            continue
        found.append(match.group())
    return found


def key_name(token: str, /) -> str:
    return token[1:-1] if token.startswith('"') else token


def map_keys(found: list[str], start: int, /) -> tuple[list[str], int]:
    if found[start] != "{":
        raise ValueError("The value is not a map")
    keys: list[str] = []
    closing: list[str] = ["}"]
    index = start + 1
    while closing:
        if index >= len(found):
            raise ValueError("A map is not closed")
        token = found[index]
        if token in OPENING:
            closing.append(OPENING[token])
        elif token in ("}", "]", ")"):
            if token != closing.pop():
                raise ValueError(f"Unexpected '{token}'")
        elif len(closing) == 1 and index + 1 < len(found) and found[index + 1] in ("=", ":"):
            keys.append(key_name(token))
        index += 1
    return keys, index


def declared_deployables(text: str, /) -> list[str]:
    found = tokens(text)
    declared: dict[str, list[str]] = {}
    depth = 0
    index = 0
    while index < len(found):
        token = found[index]
        if depth == 0 and token in DECLARING_MAPS and found[index + 1 : index + 2] == ["="]:
            if token in declared:
                raise ValueError(f"'{token}' is assigned twice")
            declared[token], index = map_keys(found, index + 2)
            continue
        if token in OPENING:
            depth += 1
        elif token in ("}", "]", ")"):
            depth -= 1
        index += 1
    if "services" not in declared:
        raise ValueError(f"{SERVICES_TFVARS} assigns no 'services' map")
    names = [name for keys in declared.values() for name in keys]
    repeated = sorted({name for name in names if names.count(name) > 1})
    if repeated:
        raise ValueError(f"Declared more than once: {', '.join(repeated)}")
    return sorted(names)


if __name__ == "__main__":
    try:
        names = declared_deployables(SERVICES_TFVARS.read_text())
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
    for name in names:
        print(name)
