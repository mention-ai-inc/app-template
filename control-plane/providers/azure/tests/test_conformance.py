import importlib
import inspect
import pkgutil
from pathlib import Path
from types import ModuleType
from typing import Any

from control_plane.application.ports.blobs import IBlobStore
from control_plane.application.ports.changefeed import IDocumentChangeFeed
from control_plane.application.ports.documents import IDocumentStore
from control_plane.application.ports.eventbus import IEventBus
from control_plane.application.ports.identity import IIdentity
from control_plane.application.ports.jobs import IJobRunner
from control_plane.application.ports.logs import ILogReader
from control_plane.application.ports.operators import IOperatorAuth
from control_plane.application.ports.pools import IPoolDriver
from control_plane.application.ports.provider import ICloudProvider
from control_plane.application.ports.runtime import IRuntimeContext
from control_plane.application.ports.secrets import ISecretStore
from control_plane.application.ports.taskqueue import ITaskQueue
from control_plane_provider_azure.blobs import BlobContainer
from control_plane_provider_azure.changefeed import CosmosChangeFeedItem
from control_plane_provider_azure.documents import CosmosDocumentStore
from control_plane_provider_azure.identity import AzureIdentity, AzureRuntimeContext
from control_plane_provider_azure.jobs import ContainerAppJobRunner
from control_plane_provider_azure.logs import LogAnalyticsReader
from control_plane_provider_azure.messaging import ServiceBusEventBus, ServiceBusTaskQueue
from control_plane_provider_azure.operators import EasyAuthOperatorAuth
from control_plane_provider_azure.pools import AzurePoolDriver
from control_plane_provider_azure.provider import AzureProvider
from control_plane_provider_azure.secrets import KeyVaultSecretStore
from control_plane_provider_azure.transactions import CosmosTransaction
from tests.application.ports import conformance

NOT_APPLICABLE: dict[str, str] = {
    "TestRunningAJob": "Container Apps jobs have no emulator; test_jobs.py drives the ARM calls against a fake transport",
    "TestReadingAnExecution": "Container Apps jobs have no emulator; test_jobs.py drives the ARM calls against a fake transport",
    "TestReadingAJob": "Container Apps jobs have no emulator; test_jobs.py drives the ARM calls against a fake transport",
    "test_an_execution_serves_back_the_lines_it_wrote": "Log Analytics has no emulator and needs a job that ran",
    "test_lines_come_back_oldest_first": "Log Analytics has no emulator and needs a job that ran",
    "test_a_limit_caps_the_lines_returned": "Log Analytics has no emulator and needs a job that ran",
    "test_reading_logs_for_a_missing_execution_raises": "Log Analytics has no emulator and needs a job that ran",
}


def test_the_azure_adapters_satisfy_their_ports() -> None:
    document_store: type[IDocumentStore[Any, Any, CosmosTransaction]] = CosmosDocumentStore
    event_bus: type[IEventBus] = ServiceBusEventBus
    task_queue: type[ITaskQueue] = ServiceBusTaskQueue
    secret_store: type[ISecretStore] = KeyVaultSecretStore
    blob_store: type[IBlobStore] = BlobContainer
    identity: type[IIdentity] = AzureIdentity
    runtime_context: type[IRuntimeContext] = AzureRuntimeContext
    change_feed: type[IDocumentChangeFeed[Any]] = CosmosChangeFeedItem
    pool_driver: type[IPoolDriver] = AzurePoolDriver
    job_runner: type[IJobRunner] = ContainerAppJobRunner
    log_reader: type[ILogReader] = LogAnalyticsReader
    operator_auth: type[IOperatorAuth] = EasyAuthOperatorAuth

    assert (
        len(
            {
                document_store,
                event_bus,
                task_queue,
                secret_store,
                blob_store,
                identity,
                runtime_context,
                change_feed,
                pool_driver,
                job_runner,
                log_reader,
                operator_auth,
            }
        )
        == 12
    )


def test_the_azure_provider_satisfies_the_provider_port() -> None:
    provider: ICloudProvider = AzureProvider()

    assert provider.name == "azure"


def test_the_azure_provider_returns_a_pool_driver_because_service_bus_cannot_push() -> None:
    assert AzureProvider().pool_driver() is not None


def test_every_conformance_test_on_main_is_registered_or_declared_not_applicable() -> None:
    declared = _registered_conformance_tests() | set(NOT_APPLICABLE)

    missing = sorted(set(_conformance_tests_on_main()) - declared)

    assert missing == []


def test_nothing_is_both_registered_and_declared_not_applicable() -> None:
    assert _registered_conformance_tests() & set(NOT_APPLICABLE) == set()


def test_every_test_declared_not_applicable_gives_a_reason() -> None:
    assert all(reason.strip() != "" for reason in NOT_APPLICABLE.values())


def _is_conformance_test(name: str, member: object, /) -> bool:
    return (inspect.isclass(member) and name.startswith("Test")) or (
        inspect.isfunction(member) and name.startswith("test_")
    )


def _defined_in_main_suite(member: object, /) -> bool:
    return str(getattr(member, "__module__", "")).startswith(f"{conformance.__name__}.test_")


def _registered_conformance_tests() -> set[str]:
    registered: set[str] = set()
    for path in sorted(Path(__file__).parent.glob("test_conformance_*.py")):
        module: ModuleType = importlib.import_module(path.stem)
        registered.update(
            name
            for name, member in vars(module).items()
            if _is_conformance_test(name, member) and _defined_in_main_suite(member)
        )
    return registered


def _conformance_tests_on_main() -> list[str]:
    found: list[str] = []
    for module_info in pkgutil.iter_modules(conformance.__path__):
        if not module_info.name.startswith("test_"):
            continue
        module = importlib.import_module(f"{conformance.__name__}.{module_info.name}")
        found.extend(
            name
            for name, member in vars(module).items()
            if getattr(member, "__module__", None) == module.__name__ and _is_conformance_test(name, member)
        )
    return found
