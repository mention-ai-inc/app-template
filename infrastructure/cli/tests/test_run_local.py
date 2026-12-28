from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
SUPERVISOR = "infrastructure/cli/_helpers/run_local.py"
RUN_LOCAL = "infrastructure/cli/local/run-local"
SCRIPTS = (
    SUPERVISOR,
    RUN_LOCAL,
    "infrastructure/cli/Makefile",
    "infrastructure/cli/_bin/m",
    "infrastructure/cli/_helpers/link-main-env",
)
SERVICE_COMPONENTS = "infrastructure/cli/language/service-components"
RUN_COMPONENT = "infrastructure/cli/language/run-component"
COMPONENTS = {
    "billing": {"server": ["rest", "webhooks"], "pool": [], "job": []},
    "notes": {"server": ["rest"], "pool": ["executors", "listeners", "triggers"], "job": ["purge-notes"]},
}
KEYS = {
    "CLERK_SECRET_KEY": "sk_test_placeholder",
    "CLERK_JWKS_URL": "https://clerk.example.com/.well-known/jwks.json",
    "VITE_CLERK_PUBLISHABLE_KEY": "pk_test_placeholder",
    "GEMINI_API_KEY": "placeholder",
}
PROGRAMS = {
    "redis",
    "billing-rest",
    "notes-rest",
    "notes-executors",
    "notes-listeners",
    "notes-triggers",
    "web",
}
STOP_SECONDS = 30
FAKE_PROGRAM = """#!{python}
import http.server, json, os, pathlib, signal, subprocess, sys, time

executable = pathlib.Path(sys.argv[0]).name
if executable == "redis-server":
    name = "redis"
elif executable == "pnpm":
    name = "web"
else:
    name = sys.argv[1] + "-" + sys.argv[2].split("-", 2)[2]

records = pathlib.Path({records!r})
if (records / (name + ".stubborn")).exists():
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
elif name == "web":
    signal.signal(signal.SIGTERM, lambda *arguments: (records / "web.reinstalls").touch())
child = subprocess.Popen(["sleep", "600"])
record = {{
    "pids": [os.getpid(), child.pid],
    "arguments": sys.argv[1:],
    "directory": os.getcwd(),
    "environment": dict(os.environ),
    "input": sys.stdin.read(),
}}
(records / (name + ".tmp")).write_text(json.dumps(record))
(records / (name + ".tmp")).rename(records / (name + ".json"))
print("hello from", name, flush=True)
if (records / (name + ".broken")).exists():
    print("something broke", flush=True)
    raise SystemExit(3)

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        healthy = name == "web" or self.path == "/rest/" + os.environ["SERVICE"] + "/health"
        self.send_response(200 if healthy else 404)
        self.end_headers()
    def log_message(self, *arguments):
        pass

port = sys.argv[sys.argv.index("--port") + 1] if name == "web" else os.environ.get("PORT")
if port:
    http.server.HTTPServer(("127.0.0.1", int(port)), Handler).serve_forever()
time.sleep(600)
"""


class Local:
    def __init__(self, repository: Path, port: int) -> None:
        self.repository = repository
        self.records = repository.parent / "records"
        self.output = repository.parent / "output"
        self.port = port
        self.environment = {
            "PATH": f"{repository.parent / 'bin'}{os.pathsep}/usr/bin{os.pathsep}/bin",
            "HOME": str(repository.parent),
            **KEYS,
        }

    def start(self, *command: str) -> subprocess.Popen[bytes]:
        with self.output.open("wb") as output:
            return subprocess.Popen(
                command or (RUN_LOCAL,),
                cwd=self.repository,
                env=self.environment,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )

    def refuse(self, *arguments: str) -> str:
        process = self.start(RUN_LOCAL, *arguments)
        assert process.wait(timeout=STOP_SECONDS) == 1
        assert self.recorded() == {}
        return self.output.read_text()

    def recorded(self) -> dict[str, dict[str, Any]]:
        return {path.stem: json.loads(path.read_text()) for path in self.records.glob("*.json")}

    def wait_until_ready(self) -> dict[str, dict[str, Any]]:
        wait_for(lambda: f"Ready: http://localhost:{self.port}" in self.output.read_text(), self.output)
        wait_for(lambda: self.recorded().keys() == PROGRAMS, self.output)
        return self.recorded()

    def running(self) -> list[int]:
        return [pid for record in self.recorded().values() for pid in record["pids"] if is_running(pid)]


def executable(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(0o755)


def is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def wait_for(condition: Callable[[], bool], output: Path) -> None:
    deadline = time.monotonic() + STOP_SECONDS
    while not condition():
        assert time.monotonic() < deadline, output.read_text()
        time.sleep(0.05)


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@pytest.fixture
def local(tmp_path: Path) -> Iterator[Local]:
    repository = tmp_path / "repository"
    for script in SCRIPTS:
        (repository / script).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / script, repository / script)
    port = free_port()
    supervisor = (repository / SUPERVISOR).read_text()
    assert "WEB_PORT = 3000\n" in supervisor
    (repository / SUPERVISOR).write_text(supervisor.replace("WEB_PORT = 3000\n", f"WEB_PORT = {port}\n"))
    (repository / "apps/web").mkdir(parents=True)
    (repository / ".agents").mkdir()
    (tmp_path / "records").mkdir()
    program = FAKE_PROGRAM.format(python=sys.executable, records=str(tmp_path / "records"))
    executable(tmp_path / "bin/redis-server", program)
    executable(tmp_path / "bin/pnpm", program)
    executable(tmp_path / "bin/python3", f'#!/bin/bash\nexec "{sys.executable}" "$@"\n')
    executable(repository / RUN_COMPONENT, program)
    executable(repository / SERVICE_COMPONENTS, f"#!/bin/bash\necho '{json.dumps(COMPONENTS)}'\n")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repository, check=True)
    started = Local(repository, port)
    yield started
    for pid in started.running():
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


def test_every_problem_is_reported_together(local: Local) -> None:
    (local.repository / RUN_COMPONENT).unlink()
    tools = local.repository.parent / "tools"
    executable(tools / "python3", f'#!/bin/bash\nexec "{sys.executable}" "$@"\n')
    local.environment = {"PATH": str(tools), "CLERK_SECRET_KEY": "sk_live_secret", "GEMINI_API_KEY": ""}

    with socket.create_server(("127.0.0.1", local.port)):
        output = local.refuse()

    assert "No backend language is installed" in output
    assert "brew install redis" in output
    assert "pnpm is not installed" in output
    assert "apt-get install redis-server" in output
    assert "CLERK_JWKS_URL, VITE_CLERK_PUBLISHABLE_KEY, GEMINI_API_KEY" in output
    assert "CLERK_SECRET_KEY does not start with sk_test_" in output
    assert f"Port {local.port} is already in use" in output
    assert f"lsof -nP -iTCP:{local.port} -sTCP:LISTEN" in output
    assert "sk_live_secret" not in output


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CLERK_SECRET_KEY", "sk_live_x"),
        ("VITE_CLERK_PUBLISHABLE_KEY", "pk_live_x"),
        ("CLERK_PUBLISHABLE_KEY", "pk_live_x"),
        ("CLERK_SECRET_KEY", "pk_test_x"),
    ],
)
@pytest.mark.parametrize("is_in_dotenv", [False, True])
def test_a_key_of_a_production_clerk_instance_is_refused(
    local: Local, name: str, value: str, is_in_dotenv: bool
) -> None:
    local.environment.pop(name, None)
    if is_in_dotenv:
        (local.repository / ".env").write_text(f"{name}='{value}'\n")
    else:
        local.environment[name] = value

    output = local.refuse()

    assert f"{name} does not start with" in output
    assert value not in output


def test_services_that_cannot_be_listed_are_a_problem(local: Local) -> None:
    executable(local.repository / SERVICE_COMPONENTS, "#!/bin/bash\necho 'uv is broken' >&2\nexit 1\n")

    output = local.refuse()

    assert "run m init first" in output
    assert "uv is broken" in output


def test_each_program_gets_its_own_environment(local: Local) -> None:
    (local.repository / ".env").write_text(
        "# development\n"
        "GEMINI_API_KEY=from-dotenv\n"
        'export CLERK_WEBHOOK_SECRET="from dotenv" # quoted\n'
        "BILLING_KEY=plain # comment\n"
        "SENTRY_DSN=https://sentry.example.com/1\n"
    )
    local.environment |= {
        "GOOGLE_APPLICATION_CREDENTIALS": "/nowhere.json",
        "LOGFIRE_WRITE_TOKEN": "token",
        "FEATURE_ENVIRONMENT": "demo",
        "CLOUD_PROVIDER": "gcp",
        "REDIS_HOST": "cache.example.com",
        "REDIS_TLS": "true",
    }

    process = local.start()
    recorded = local.wait_until_ready()
    process.terminate()
    process.wait(timeout=STOP_SECONDS)

    environments = {name: record["environment"] for name, record in recorded.items()}
    backend = {name: environment for name, environment in environments.items() if name not in ("redis", "web")}
    identities = {
        name: (environment["SERVICE"], environment["COMPONENT_TYPE"], environment.get("COMPONENT_NAME"))
        for name, environment in backend.items()
    }
    assert identities == {
        "billing-rest": ("billing", "server", "rest"),
        "notes-rest": ("notes", "server", "rest"),
        "notes-executors": ("notes", "executor", None),
        "notes-listeners": ("notes", "listener", None),
        "notes-triggers": ("notes", "trigger", None),
    }
    assert recorded["notes-triggers"]["arguments"] == ["notes", "run-pool-triggers"]
    assert {name for name, environment in backend.items() if "PORT" in environment} == {"billing-rest", "notes-rest"}
    redis_settings = recorded["redis"]["input"].splitlines()
    for environment in backend.values():
        assert environment["CLOUD_PROVIDER"] == environment["FEATURE_ENVIRONMENT"] == "local"
        assert environment["LOCAL_STATE_PATH"] == str((local.repository / ".local/state.sqlite3").resolve())
        assert environment["GUNICORN_ERROR_LOG"] == "-"
        assert environment["GUNICORN_HOST"] == "127.0.0.1"
        assert environment["OBJC_DISABLE_INITIALIZE_FORK_SAFETY"] == "YES"
        assert environment["REDIS_HOST"] == "127.0.0.1"
        assert f"port {environment['REDIS_PORT']}" in redis_settings
        assert f"requirepass {environment['REDIS_PASSWORD']}" in redis_settings
        assert {name: environment[name] for name in KEYS} == KEYS
        assert environment["CLERK_WEBHOOK_SECRET"] == "from dotenv"
        assert environment["BILLING_KEY"] == "plain"
    assert len({environment["CONFIRMATION_TOKEN_SECRET"] for environment in backend.values()}) == 1
    for environment in environments.values():
        assert environment.keys().isdisjoint(
            {"GOOGLE_APPLICATION_CREDENTIALS", "LOGFIRE_WRITE_TOKEN", "SENTRY_DSN", "REDIS_TLS"}
        )

    assert "bind 127.0.0.1" in redis_settings
    assert 'save ""' in redis_settings
    assert environments["redis"].get("REDIS_PASSWORD") is None
    assert recorded["redis"]["arguments"] == ["-"]

    assert recorded["web"]["arguments"] == [
        "dev",
        "--host",
        "127.0.0.1",
        "--port",
        str(local.port),
        "--strictPort",
    ]
    assert Path(recorded["web"]["directory"]).name == "web"
    assert environments["web"]["VITE_FEATURE_ENVIRONMENT"] == "local"
    assert environments["web"]["VITE_API_URL"] == f"http://localhost:{local.port}"
    assert json.loads(environments["web"]["LOCAL_SERVICE_PORTS"]) == {
        "billing": int(environments["billing-rest"]["PORT"]),
        "notes": int(environments["notes-rest"]["PORT"]),
    }


def test_output_goes_to_the_terminal_and_to_one_log_each(local: Local) -> None:
    process = local.start()
    local.wait_until_ready()
    process.terminate()
    process.wait(timeout=STOP_SECONDS)

    lines = local.output.read_text().splitlines()
    assert "web             | hello from web" in lines
    assert "notes-listeners | hello from notes-listeners" in lines
    assert sum(line.startswith("Ready: ") for line in lines) == 1
    logs = {path.stem: path.read_text() for path in (local.repository / ".local/logs").iterdir()}
    assert logs == {name: f"hello from {name}\n" for name in PROGRAMS}


@pytest.mark.parametrize("broken", ["redis", "notes-listeners", "web"])
def test_everything_stops_when_one_program_fails_to_start(local: Local, broken: str) -> None:
    (local.records / f"{broken}.broken").touch()

    process = local.start()

    assert process.wait(timeout=STOP_SECONDS) == 1
    assert local.running() == []
    output = local.output.read_text()
    assert f"{broken} exited with 3" in output
    assert output.endswith(f"The end of .local/logs/{broken}.log:\nhello from {broken}\nsomething broke\n")


def test_everything_stops_when_one_program_is_killed(local: Local) -> None:
    process = local.start()
    recorded = local.wait_until_ready()

    os.kill(recorded["notes-executors"]["pids"][0], signal.SIGKILL)

    assert process.wait(timeout=STOP_SECONDS) == 1
    assert local.running() == []
    assert "notes-executors exited with -9" in local.output.read_text()


def test_a_program_that_never_answers_stops_everything(local: Local) -> None:
    supervisor = local.repository / SUPERVISOR
    supervisor.write_text(supervisor.read_text().replace("READY_SECONDS = 60\n", "READY_SECONDS = 2\n"))
    executable(local.repository.parent / "bin/pnpm", "#!/bin/bash\necho starting\nexec sleep 600\n")

    process = local.start()

    assert process.wait(timeout=STOP_SECONDS) == 1
    assert local.running() == []
    assert "No answer within 2 seconds from web" in local.output.read_text()


@pytest.mark.parametrize("stop", ["SIGINT to the group", "SIGTERM to m", "SIGKILL to m"])
def test_stopping_m_leaves_no_process_behind(local: Local, stop: str) -> None:
    other = subprocess.Popen(["sleep", "600"])
    process = local.start("infrastructure/cli/_bin/m", "run-local")
    local.wait_until_ready()
    assert len(local.running()) == 2 * len(PROGRAMS)

    if stop == "SIGINT to the group":
        os.killpg(process.pid, signal.SIGINT)
    else:
        process.send_signal(signal.SIGTERM if stop == "SIGTERM to m" else signal.SIGKILL)

    process.wait(timeout=STOP_SECONDS)
    wait_for(lambda: local.running() == [], local.output)
    assert not (local.records / "web.reinstalls").exists()
    assert other.poll() is None
    other.kill()
    other.wait()


def test_a_program_that_ignores_sigterm_is_killed(local: Local) -> None:
    supervisor = local.repository / SUPERVISOR
    supervisor.write_text(supervisor.read_text().replace("\nSTOP_SECONDS = 10\n", "\nSTOP_SECONDS = 1\n"))
    (local.records / "notes-executors.stubborn").touch()
    process = local.start()
    local.wait_until_ready()

    process.terminate()

    assert process.wait(timeout=STOP_SECONDS) == 128 + signal.SIGTERM
    assert local.running() == []


@pytest.mark.parametrize("arguments", [(), ("--", "--reset")])
def test_reset_deletes_only_the_state_files(local: Local, arguments: tuple[str, ...]) -> None:
    directory = local.repository / ".local"
    directory.mkdir()
    state = {"state.sqlite3", "state.sqlite3-wal", "state.sqlite3-shm"}
    others = {"state.sqlite3.bak", "notes.txt"}
    for name in state | others:
        (directory / name).write_text("kept")

    process = local.start("infrastructure/cli/_bin/m", "run-local", *arguments)
    local.wait_until_ready()
    process.terminate()
    process.wait(timeout=STOP_SECONDS)

    left = {path.name for path in directory.iterdir()}
    assert left == others | {"logs", "run.lock"} | (set() if arguments else state)


def test_reset_keeps_the_state_when_it_cannot_start(local: Local) -> None:
    state = local.repository / ".local/state.sqlite3"
    state.parent.mkdir()
    state.write_text("kept")
    local.environment["CLERK_SECRET_KEY"] = "sk_live_x"

    local.refuse("--reset")

    assert state.read_text() == "kept"


def test_a_second_copy_neither_starts_nor_resets(local: Local) -> None:
    supervisor = local.repository / SUPERVISOR
    first = local.start()
    recorded = local.wait_until_ready()
    state = local.repository / ".local/state.sqlite3"
    state.write_text("kept")
    first_output, local.output = local.output, local.output.with_name("second")
    supervisor.write_text(supervisor.read_text().replace(f"WEB_PORT = {local.port}\n", f"WEB_PORT = {free_port()}\n"))

    second = local.start(RUN_LOCAL, "--reset")

    assert second.wait(timeout=STOP_SECONDS) == 1
    assert "Another m run-local is running in this checkout" in local.output.read_text()
    assert state.read_text() == "kept"
    assert local.recorded() == recorded
    assert first.poll() is None, first_output.read_text()
    first.terminate()
    first.wait(timeout=STOP_SECONDS)


def test_a_killed_supervisor_releases_the_lock(local: Local) -> None:
    first = local.start()
    local.wait_until_ready()
    first.kill()
    first.wait()
    for pid in local.running():
        os.kill(pid, signal.SIGKILL)
    wait_for(lambda: local.running() == [], local.output)

    second = local.start()
    local.wait_until_ready()
    second.terminate()

    assert second.wait(timeout=STOP_SECONDS) == 128 + signal.SIGTERM


@pytest.mark.parametrize(("member", "is_alive"), [("true", False), ("sleep 600", True)])
def test_a_group_of_zombies_is_not_alive(member: str, is_alive: bool) -> None:
    specification = importlib.util.spec_from_file_location("run_local", ROOT / SUPERVISOR)
    assert specification is not None and specification.loader is not None
    module = importlib.util.module_from_spec(specification)
    sys.modules[specification.name] = module
    specification.loader.exec_module(module)
    leader = subprocess.Popen(["sleep", "600"], process_group=0)
    other = subprocess.Popen(member.split(), process_group=leader.pid)
    leader.kill()
    time.sleep(0.5)

    alive = module.is_group_alive(leader)

    other.kill()
    other.wait()
    assert alive is is_alive
