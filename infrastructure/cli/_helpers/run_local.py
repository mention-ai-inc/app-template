from __future__ import annotations

import argparse
import contextlib
import fcntl
import http.client
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import FrameType
from typing import IO, Any

ROOT = Path(__file__).resolve().parents[3]
LANGUAGE_SLOT = ROOT / "infrastructure/cli/language"
SERVICE_COMPONENTS = LANGUAGE_SLOT / "service-components"
RUN_COMPONENT = LANGUAGE_SLOT / "run-component"
WEB_APP = ROOT / "apps/web"
LOCAL_DIRECTORY = ROOT / ".local"
LOG_DIRECTORY = LOCAL_DIRECTORY / "logs"
LOCK_FILE = LOCAL_DIRECTORY / "run.lock"
STATE_FILE = LOCAL_DIRECTORY / "state.sqlite3"
STATE_FILE_SUFFIXES = ("", "-wal", "-shm")

LOOPBACK = "127.0.0.1"
LOOPBACK_ADDRESSES = (LOOPBACK, "::1")
WEB_PORT = 3000
WEB_ADDRESS = f"http://localhost:{WEB_PORT}"
ENVIRONMENT_NAME = "local"
REST_SERVER = "rest"

REQUIRED_VARIABLES = ("CLERK_SECRET_KEY", "CLERK_JWKS_URL", "VITE_CLERK_PUBLISHABLE_KEY", "GEMINI_API_KEY")
DEVELOPMENT_KEY_PREFIXES = {
    "CLERK_SECRET_KEY": "sk_test_",
    "VITE_CLERK_PUBLISHABLE_KEY": "pk_test_",
    "CLERK_PUBLISHABLE_KEY": "pk_test_",
}
WITHHELD_VARIABLES = (
    "GOOGLE_APPLICATION_CREDENTIALS",
    "LOGFIRE_TOKEN",
    "LOGFIRE_WRITE_TOKEN",
    "SENTRY_DSN",
    "REDIS_TLS",
    "COMPONENT_NAME",
    "PORT",
)
MACOS_ALLOW_NETWORK_CALLS_AFTER_FORK = {"OBJC_DISABLE_INITIALIZE_FORK_SAFETY": "YES"}
PNPM_STOP_SIGNAL = signal.SIGKILL
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

READY_SECONDS = 60
STOP_SECONDS = 10
KILL_SECONDS = 2
PROBE_SECONDS = 2
POLL_SECONDS = 0.1
LOG_TAIL_LINES = 30

ASSIGNMENT = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)")


@dataclass(frozen=True)
class Probe:
    port: int
    path: str


@dataclass(frozen=True)
class Program:
    name: str
    command: list[str]
    environment: dict[str, str]
    directory: Path = ROOT
    standard_input: str = ""
    stop_signal: signal.Signals = signal.SIGTERM
    probe: Probe | None = None


@dataclass
class RunningProgram:
    program: Program
    process: subprocess.Popen[str]
    output: threading.Thread
    is_ready: bool = field(default=False)


class Failure(Exception):
    def __init__(self, message: str, *, name: str) -> None:
        super().__init__(message)
        self.name = name


class Supervisor:
    def __init__(self) -> None:
        self._running: list[RunningProgram] = []
        self._received: int | None = None
        self._parent = os.getppid()
        self._terminal = threading.Lock()

    def run(self, programs: list[Program], /) -> int:
        self.__listen_for_stop()
        LOG_DIRECTORY.mkdir(parents=True, exist_ok=True)
        width = max(len(program.name) for program in programs)
        failure: Failure | None = None
        try:
            for program in programs:
                if self.__is_stopping():
                    break
                self.__start(program, width=width)
            self.__watch()
        except Failure as raised:
            failure = raised
        finally:
            self.__stop()
        if failure is None:
            return 128 + (self._received or signal.SIGTERM)
        self.__say(f"\n{failure}\nThe end of {log_file(failure.name).relative_to(ROOT)}:")
        self.__say(log_tail(failure.name))
        return 1

    def __listen_for_stop(self) -> None:
        for stop_signal in STOP_SIGNALS:
            if stop_signal == signal.SIGHUP and signal.getsignal(stop_signal) == signal.SIG_IGN:
                continue
            signal.signal(stop_signal, self.__receive)

    def __receive(self, received: int, frame: FrameType | None, /) -> None:  # noqa: ARG002
        self._received = received

    def __is_stopping(self) -> bool:
        return self._received is not None or os.getppid() != self._parent

    def __start(self, program: Program, /, *, width: int) -> None:
        process = subprocess.Popen(
            program.command,
            cwd=program.directory,
            env=program.environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
        )
        output = threading.Thread(
            target=self.__copy_output, args=(program.name, process), kwargs={"width": width}, daemon=True
        )
        self._running.append(RunningProgram(program=program, process=process, output=output))
        output.start()
        with contextlib.suppress(BrokenPipeError):
            assert process.stdin is not None
            process.stdin.write(program.standard_input)
            process.stdin.close()

    def __copy_output(self, name: str, process: subprocess.Popen[str], /, *, width: int) -> None:
        assert process.stdout is not None
        with log_file(name).open("w", encoding="utf-8") as log:
            for line in process.stdout:
                log.write(line)
                log.flush()
                self.__say(f"{name:<{width}} | {line.rstrip()}")

    def __say(self, message: str, /) -> None:
        with self._terminal, contextlib.suppress(OSError):
            print(message, flush=True)

    def __watch(self) -> None:
        deadline = time.monotonic() + READY_SECONDS
        is_announced = False
        while not self.__is_stopping():
            for running in self._running:
                exit_code = running.process.poll()
                if exit_code is not None:
                    raise Failure(
                        f"{running.program.name} exited with {exit_code}, so everything was stopped.",
                        name=running.program.name,
                    )
            if not is_announced:
                is_announced = self.__is_everything_ready(deadline=deadline)
            time.sleep(POLL_SECONDS)

    def __is_everything_ready(self, *, deadline: float) -> bool:
        waiting = [running for running in self._running if running.program.probe and not running.is_ready]
        for running in waiting:
            running.is_ready = running.program.probe is not None and answers(running.program.probe)
        waiting = [running for running in waiting if not running.is_ready]
        if len(waiting) == 0:
            self.__say(f"\nReady: {WEB_ADDRESS}\n")
            return True
        if time.monotonic() > deadline:
            names = ", ".join(running.program.name for running in waiting)
            raise Failure(
                f"No answer within {READY_SECONDS} seconds from {names}, so everything was stopped.",
                name=waiting[0].program.name,
            )
        return False

    def __stop(self) -> None:
        for is_forced, seconds in ((False, STOP_SECONDS), (True, KILL_SECONDS)):
            remaining = [running for running in self._running if is_group_alive(running.process)]
            for running in remaining:
                stop_signal = signal.SIGKILL if is_forced else running.program.stop_signal
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(running.process.pid, stop_signal)
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline and any(is_group_alive(running.process) for running in remaining):
                time.sleep(POLL_SECONDS)
        for running in self._running:
            running.output.join(timeout=KILL_SECONDS)


def is_group_alive(process: subprocess.Popen[str], /) -> bool:
    process.poll()
    try:
        os.killpg(process.pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return has_living_member(process.pid)


def has_living_member(group: int, /) -> bool:
    try:
        listed = subprocess.run(["ps", "-A", "-o", "pgid=,stat="], text=True, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return True
    members = [line.split() for line in listed.stdout.splitlines()]
    return any(member[0] == str(group) and not member[1].startswith("Z") for member in members)


def answers(probe: Probe, /) -> bool:
    connection = http.client.HTTPConnection(LOOPBACK, probe.port, timeout=PROBE_SECONDS)
    try:
        connection.request("GET", probe.path)
        return connection.getresponse().status == http.client.OK
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def log_file(name: str, /) -> Path:
    return LOG_DIRECTORY / f"{name}.log"


def log_tail(name: str, /) -> str:
    lines = log_file(name).read_text(encoding="utf-8").splitlines()
    return "\n".join(lines[-LOG_TAIL_LINES:]) or "(it wrote nothing)"


def read_dotenv(path: Path, /) -> dict[str, str]:
    if not path.is_file():
        return {}
    variables: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        assignment = ASSIGNMENT.match(line)
        if assignment is None:
            continue
        name, value = assignment.groups()
        variables[name] = dotenv_value(value)
    return variables


def dotenv_value(text: str, /) -> str:
    text = text.strip() if text.strip()[:1] in ("'", '"') else re.split(r"\s#", text, maxsplit=1)[0].strip()
    quote = text[:1]
    if quote not in ("'", '"'):
        return text
    end = text.find(quote, 1)
    return text[1:end] if end > 0 else text


def is_port_taken(port: int, /) -> bool:
    for address in LOOPBACK_ADDRESSES:
        with contextlib.suppress(OSError), socket.create_connection((address, port), timeout=1):
            return True
    return False


def take_lock() -> IO[str] | None:
    LOCAL_DIRECTORY.mkdir(exist_ok=True)
    lock = LOCK_FILE.open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        return None
    return lock


def free_ports(count: int, /) -> list[int]:
    with contextlib.ExitStack() as listeners:
        sockets = [listeners.enter_context(socket.socket()) for _ in range(count)]
        for listener in sockets:
            listener.bind(("", 0))
        return [listener.getsockname()[1] for listener in sockets]


def read_service_components(environment: dict[str, str], /, *, problems: list[str]) -> dict[str, dict[str, list[str]]]:
    if not SERVICE_COMPONENTS.is_file() or not RUN_COMPONENT.is_file():
        problems.append(
            "No backend language is installed: infrastructure/cli/language has no service-components or no "
            "run-component. Run this in a product, or on a template branch that has a language."
        )
        return {}
    listed = subprocess.run([str(SERVICE_COMPONENTS)], cwd=ROOT, env=environment, text=True, capture_output=True)
    if listed.returncode != 0:
        problems.append(f"Listing the services failed; run m init first. {listed.stderr.strip()}")
        return {}
    return json.loads(listed.stdout)


def find_configuration_problems(environment: dict[str, str], /) -> list[str]:
    problems: list[str] = []
    if shutil.which("redis-server", path=environment.get("PATH")) is None:
        problems.append(
            "redis-server is not installed. macOS: brew install redis. Ubuntu: sudo apt-get install redis-server."
        )
    if shutil.which("pnpm", path=environment.get("PATH")) is None:
        problems.append("pnpm is not installed: https://pnpm.io/installation.")
    unset = [name for name in REQUIRED_VARIABLES if not environment.get(name)]
    if len(unset) > 0:
        problems.append(f"Not set in the environment or .env: {', '.join(unset)}.")
    for name, prefix in DEVELOPMENT_KEY_PREFIXES.items():
        value = environment.get(name)
        if value and not value.startswith(prefix):
            problems.append(f"{name} does not start with {prefix}: only a Clerk development instance is allowed here.")
    return problems


def find_running_problems(*, is_locked: bool) -> list[str]:
    if not is_locked:
        return ["Another m run-local is running in this checkout. Stop it first."]
    if is_port_taken(WEB_PORT):
        return [
            f"Port {WEB_PORT} is already in use. An earlier m run-local that was killed outright may have left its "
            f"processes running. What holds the port: lsof -nP -iTCP:{WEB_PORT} -sTCP:LISTEN. The rest: "
            f"ps -A -o pid,args | grep -E '{ROOT}/(services|apps/web)/|redis-server'."
        ]
    return []


def delete_state() -> None:
    for suffix in STATE_FILE_SUFFIXES:
        STATE_FILE.with_name(f"{STATE_FILE.name}{suffix}").unlink(missing_ok=True)


def redis_program(environment: dict[str, str], /, *, port: int, password: str) -> Program:
    settings = (
        f"bind {LOOPBACK}",
        f"port {port}",
        f"requirepass {password}",
        'save ""',
        "appendonly no",
        "daemonize no",
        f'dir "{LOCAL_DIRECTORY}"',
    )
    return Program(
        name="redis",
        command=["redis-server", "-"],
        environment=environment,
        standard_input="\n".join(settings) + "\n",
    )


def service_programs(
    service: str, components: dict[str, list[str]], /, *, environment: dict[str, str], port: int
) -> list[Program]:
    service_environment = {**environment, "SERVICE": service}
    programs: list[Program] = []
    if REST_SERVER in components["server"]:
        programs.append(
            Program(
                name=f"{service}-{REST_SERVER}",
                command=[str(RUN_COMPONENT), service, f"run-server-{REST_SERVER}"],
                environment={
                    **service_environment,
                    "COMPONENT_TYPE": "server",
                    "COMPONENT_NAME": REST_SERVER,
                    "PORT": str(port),
                },
                probe=Probe(port=port, path=f"/rest/{service}/health"),
            )
        )
    for pool in components["pool"]:
        programs.append(
            Program(
                name=f"{service}-{pool}",
                command=[str(RUN_COMPONENT), service, f"run-pool-{pool}"],
                environment={**service_environment, "COMPONENT_TYPE": pool.removesuffix("s")},
            )
        )
    return programs


def web_program(environment: dict[str, str], /, *, service_ports: dict[str, int]) -> Program:
    return Program(
        name="web",
        command=["pnpm", "dev", "--host", LOOPBACK, "--port", str(WEB_PORT), "--strictPort"],
        environment={
            **environment,
            "FEATURE_ENVIRONMENT": ENVIRONMENT_NAME,
            "VITE_FEATURE_ENVIRONMENT": ENVIRONMENT_NAME,
            "VITE_API_URL": WEB_ADDRESS,
            "LOCAL_SERVICE_PORTS": json.dumps(service_ports),
        },
        directory=WEB_APP,
        stop_signal=PNPM_STOP_SIGNAL,
        probe=Probe(port=WEB_PORT, path="/"),
    )


def plan_programs(environment: dict[str, str], services: dict[str, dict[str, list[str]]], /) -> list[Program]:
    redis_port, *ports = free_ports(1 + len(services))
    redis_password = secrets.token_hex(32)
    backend_environment = {
        **environment,
        "CLOUD_PROVIDER": ENVIRONMENT_NAME,
        "FEATURE_ENVIRONMENT": ENVIRONMENT_NAME,
        "LOCAL_STATE_PATH": str(STATE_FILE),
        "REDIS_HOST": LOOPBACK,
        "REDIS_PORT": str(redis_port),
        "REDIS_PASSWORD": redis_password,
        "CONFIRMATION_TOKEN_SECRET": secrets.token_hex(32),
        "GUNICORN_HOST": LOOPBACK,
        "GUNICORN_ERROR_LOG": "-",
        **MACOS_ALLOW_NETWORK_CALLS_AFTER_FORK,
    }
    service_ports = dict(zip(services, ports))
    programs = [redis_program(environment, port=redis_port, password=redis_password)]
    for service, components in services.items():
        programs.extend(
            service_programs(service, components, environment=backend_environment, port=service_ports[service])
        )
    served = {service: port for service, port in service_ports.items() if REST_SERVER in services[service]["server"]}
    return [*programs, web_program(environment, service_ports=served)]


def parse_arguments() -> Any:
    parser = argparse.ArgumentParser(prog="m run-local --", description="Run the web app and the backend locally.")
    parser.add_argument("--reset", action="store_true", help="delete the stored local state first")
    return parser.parse_args()


def main() -> int:
    arguments = parse_arguments()
    environment = {**read_dotenv(ROOT / ".env"), **os.environ}
    for name in WITHHELD_VARIABLES:
        environment.pop(name, None)

    lock = take_lock()
    problems = [*find_configuration_problems(environment), *find_running_problems(is_locked=lock is not None)]
    services = read_service_components(environment, problems=problems)
    if len(problems) > 0:
        print("m run-local cannot start:", *(f"- {problem}" for problem in problems), sep="\n", file=sys.stderr)
        return 1

    if arguments.reset:
        delete_state()
    return Supervisor().run(plan_programs(environment, services))


if __name__ == "__main__":
    raise SystemExit(main())
