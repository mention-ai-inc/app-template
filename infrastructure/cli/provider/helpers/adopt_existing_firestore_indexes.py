import json
import os
import re
import subprocess
import sys
from pathlib import Path

ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")
EXISTING_INDEX = re.compile(r"index already exists with index ID = (\S+)")
RESOURCE_ADDRESS = re.compile(r"with (google_firestore_index\.[^\s,]+),")


def main() -> None:
    apply_output = ANSI_ESCAPE.sub("", Path(sys.argv[1]).read_text())
    addresses_by_index_id = existing_index_addresses(apply_output=apply_output)
    if not addresses_by_index_id:
        return

    names_by_index_id = index_names(project=os.environ["GOOGLE_CLOUD_PROJECT"])
    for index_id, address in addresses_by_index_id.items():
        name = names_by_index_id.get(index_id)
        if name is None:
            print(f"Firestore lists no index {index_id} for {address}; leaving it to the next attempt.")
            continue
        print(f"Adopting the existing index {index_id} as {address}.")
        subprocess.run(["terraform", "import", address, name], check=True)


def existing_index_addresses(*, apply_output: str) -> dict[str, str]:
    addresses_by_index_id: dict[str, str] = {}
    pending_index_id: str | None = None
    for line in apply_output.splitlines():
        existing = EXISTING_INDEX.search(line)
        if existing is not None:
            pending_index_id = existing.group(1)
            continue
        address = RESOURCE_ADDRESS.search(line)
        if address is not None and pending_index_id is not None:
            addresses_by_index_id[pending_index_id] = address.group(1)
            pending_index_id = None
    return addresses_by_index_id


def index_names(*, project: str) -> dict[str, str]:
    listing = subprocess.run(
        ["gcloud", "firestore", "indexes", "composite", "list", f"--project={project}", "--format=json"],
        check=True,
        capture_output=True,
        text=True,
    )
    indexes: list[dict[str, str]] = json.loads(listing.stdout)
    return {index["name"].rsplit("/", 1)[-1]: index["name"] for index in indexes}


if __name__ == "__main__":
    main()
