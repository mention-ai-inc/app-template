import importlib
import inspect
import pkgutil
from typing import Any

import test_conformance_cloud_tasks
import test_conformance_firestore_emulator
import test_conformance_mocked_apis

from control_plane.application.ports.blobs import IBlobStore
from control_plane.application.ports.documents import IDocumentStore
from control_plane.application.ports.eventbus import IEventBus
from control_plane.application.ports.jobs import IJobRunner
from control_plane.application.ports.logs import ILogReader
from control_plane.application.ports.operators import IOperatorAuth
from control_plane.application.ports.provider import ICloudProvider
from control_plane.application.ports.secrets import ISecretStore
from control_plane.application.ports.taskqueue import ITaskQueue
from control_plane_provider_gcp.blobs import ServiceBucket
from control_plane_provider_gcp.cloud.pubsub import Pubsub
from control_plane_provider_gcp.cloud.secretmanager import SecretManager
from control_plane_provider_gcp.cloud.tasks import Tasks
from control_plane_provider_gcp.firestorage import FireStorage
from control_plane_provider_gcp.firestore import UOW, Firestore
from control_plane_provider_gcp.jobs import CloudRunJobRunner
from control_plane_provider_gcp.logs import CloudLoggingReader
from control_plane_provider_gcp.operators import IapOperatorAuth
from control_plane_provider_gcp.provider import GcpProvider
from tests.application.ports import conformance

REGISTERING_MODULES = (test_conformance_cloud_tasks, test_conformance_firestore_emulator, test_conformance_mocked_apis)
NO_GCS_FAKE = "Cloud Storage has no emulator or fake here"
NO_CLOUD_RUN_JOBS_FAKE = "Cloud Run jobs and Cloud Logging have no emulator or fake here"
NOT_APPLICABLE: dict[str, str] = {
    "TestContent": NO_GCS_FAKE,
    "TestListing": NO_GCS_FAKE,
    "TestPathConventions": NO_GCS_FAKE,
    "TestPresignedUrls": NO_GCS_FAKE,
    "TestReadingAJob": NO_CLOUD_RUN_JOBS_FAKE,
    "TestReadingAnExecution": NO_CLOUD_RUN_JOBS_FAKE,
    "TestRunningAJob": NO_CLOUD_RUN_JOBS_FAKE,
    "test_a_limit_caps_the_lines_returned": NO_CLOUD_RUN_JOBS_FAKE,
    "test_an_execution_serves_back_the_lines_it_wrote": NO_CLOUD_RUN_JOBS_FAKE,
    "test_lines_come_back_oldest_first": NO_CLOUD_RUN_JOBS_FAKE,
    "test_reading_logs_for_a_missing_execution_raises": NO_CLOUD_RUN_JOBS_FAKE,
}


def test_the_gcp_adapters_satisfy_their_ports() -> None:
    document_store: type[IDocumentStore[Any, Any, UOW]] = Firestore
    blob_backed_document_store: type[IDocumentStore[Any, Any, UOW]] = FireStorage
    event_bus: type[IEventBus] = Pubsub
    task_queue: type[ITaskQueue] = Tasks
    secret_store: type[ISecretStore] = SecretManager
    blob_store: type[IBlobStore] = ServiceBucket
    job_runner: type[IJobRunner] = CloudRunJobRunner
    log_reader: type[ILogReader] = CloudLoggingReader
    operator_auth: type[IOperatorAuth] = IapOperatorAuth

    assert (
        len(
            {
                document_store,
                blob_backed_document_store,
                event_bus,
                task_queue,
                secret_store,
                blob_store,
                job_runner,
                log_reader,
                operator_auth,
            }
        )
        == 9
    )


def test_the_gcp_provider_satisfies_the_provider_port() -> None:
    provider: ICloudProvider = GcpProvider()

    assert provider.name == "gcp"


def test_every_conformance_test_on_main_is_registered_or_declared_not_applicable() -> None:
    registered = {name for module in REGISTERING_MODULES for name in module.__all__}

    missing = sorted(set(_conformance_tests_on_main()) - registered - set(NOT_APPLICABLE))

    assert missing == []


def test_nothing_is_both_registered_and_declared_not_applicable() -> None:
    registered = {name for module in REGISTERING_MODULES for name in module.__all__}

    assert registered & set(NOT_APPLICABLE) == set()


def test_every_test_declared_not_applicable_gives_a_reason() -> None:
    assert all(reason.strip() != "" for reason in NOT_APPLICABLE.values())


def _conformance_tests_on_main() -> list[str]:
    found: list[str] = []
    for module_info in pkgutil.iter_modules(conformance.__path__):
        if not module_info.name.startswith("test_"):
            continue
        module = importlib.import_module(f"{conformance.__name__}.{module_info.name}")
        found.extend(
            name
            for name, member in vars(module).items()
            if getattr(member, "__module__", None) == module.__name__
            and (
                (inspect.isclass(member) and name.startswith("Test"))
                or (inspect.isfunction(member) and name.startswith("test_"))
            )
        )
    return found
