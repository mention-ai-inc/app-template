from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from adopt_existing_firestore_indexes import ANSI_ESCAPE, existing_index_addresses

ROOT = Path(__file__).resolve().parents[4]
HELPER = ROOT / "infrastructure/cli/provider/helpers/adopt_existing_firestore_indexes.py"
APPLY_OUTPUT = """\
google_firestore_index.service-indexes["billing-invoices-1"]: Creating...
\x1b[31m│\x1b[0m \x1b[0m\x1b[1m\x1b[31mError: \x1b[0m\x1b[0m\x1b[1mError creating Index: googleapi: Error 409: index already exists with index ID = CICAgOjXh4EK\x1b[0m
\x1b[31m│\x1b[0m \x1b[0m
\x1b[31m│\x1b[0m \x1b[0m  with google_firestore_index.service-indexes["billing-invoices-0"],
\x1b[31m│\x1b[0m \x1b[0m  on persistence.tf line 41, in resource "google_firestore_index" "service-indexes":
\x1b[31m│\x1b[0m Error: Error creating Index: googleapi: Error 409: index already exists with index ID = CICAgJiUpoMK
\x1b[31m│\x1b[0m   with google_firestore_index.service-indexes["billing-invoices-2"],
\x1b[31m│\x1b[0m Error: Error creating Subscription: googleapi: Error 409: Resource already exists
\x1b[31m│\x1b[0m   with module.pubsub-listener-subscription["billing-charge_invoice"].google_pubsub_subscription.listener["0"],
"""


def test_each_existing_index_is_paired_with_the_resource_that_tried_to_create_it() -> None:
    assert existing_index_addresses(apply_output=ANSI_ESCAPE.sub("", APPLY_OUTPUT)) == {
        "CICAgOjXh4EK": 'google_firestore_index.service-indexes["billing-invoices-0"]',
        "CICAgJiUpoMK": 'google_firestore_index.service-indexes["billing-invoices-2"]',
    }


def test_listed_indexes_are_imported_and_unlisted_ones_left_for_the_next_attempt(tmp_path: Path) -> None:
    output = tmp_path / "apply.log"
    output.write_text(APPLY_OUTPUT)
    binary = tmp_path / "bin"
    binary.mkdir()
    listing = [
        {
            "name": "projects/example-feature/databases/(default)/collectionGroups/demobilling_invoices/indexes/CICAgOjXh4EK"
        }
    ]
    (binary / "gcloud").write_text(f"#!/bin/bash\nprintf '%s' '{json.dumps(listing)}'\n")
    (binary / "terraform").write_text('#!/bin/bash\nprintf \'%s\\n\' "$*" >> "$FAKE_TRACE"\n')
    for stub in binary.iterdir():
        stub.chmod(0o755)
    trace = tmp_path / "trace"

    result = subprocess.run(
        [sys.executable, str(HELPER), str(output)],
        env={
            **os.environ,
            "PATH": f"{binary}:{os.environ['PATH']}",
            "GOOGLE_CLOUD_PROJECT": "example-feature",
            "FAKE_TRACE": str(trace),
        },
        capture_output=True,
        text=True,
        check=True,
    )

    assert trace.read_text().splitlines() == [
        'import google_firestore_index.service-indexes["billing-invoices-0"] ' + listing[0]["name"]
    ]
    assert "Firestore lists no index CICAgJiUpoMK" in result.stdout
