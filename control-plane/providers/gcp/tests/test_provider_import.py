import json
import os
import subprocess
import sys

IMPORT_WITHOUT_NETWORK = """
import json
import socket

attempts = []

def refuse_lookup(host, *args, **kwargs):
    attempts.append(str(host))
    raise OSError("network disabled")

def refuse_connect(self, address):
    attempts.append(str(address))
    raise OSError("network disabled")

socket.getaddrinfo = refuse_lookup
socket.socket.connect = refuse_connect

from control_plane_provider_gcp.cloud.project import get_project_id
from control_plane_provider_gcp.provider import PROVIDER

print(json.dumps({"name": PROVIDER.name, "attempts": attempts, "resolved": get_project_id.cache_info().currsize}))
"""


def test_importing_the_provider_without_a_project_makes_no_network_request() -> None:
    environment = {key: value for key, value in os.environ.items() if key != "GOOGLE_CLOUD_PROJECT"}

    completed = subprocess.run(
        [sys.executable, "-c", IMPORT_WITHOUT_NETWORK],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    outcome = json.loads(completed.stdout.strip().splitlines()[-1])
    assert outcome == {"name": "gcp", "attempts": [], "resolved": 0}
