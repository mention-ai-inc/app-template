import importlib
import inspect
import pkgutil
from typing import Any

import test_conformance_suite

from control_plane.application.ports.blobs import IBlobStore
from control_plane.application.ports.documents import IDocumentStore
from control_plane.application.ports.eventbus import IEventBus
from control_plane.application.ports.jobs import IJobRunner
from control_plane.application.ports.logs import ILogReader
from control_plane.application.ports.operators import IOperatorAuth
from control_plane.application.ports.pools import IPoolDriver
from control_plane.application.ports.provider import ICloudProvider
from control_plane.application.ports.secrets import ISecretStore
from control_plane.application.ports.taskqueue import ITaskQueue
from control_plane_provider_aws.blobs import S3Bucket
from control_plane_provider_aws.dynamodb import DynamoDbDocumentStore
from control_plane_provider_aws.jobs import EcsJobRunner
from control_plane_provider_aws.logs import CloudWatchLogReader
from control_plane_provider_aws.messaging import SnsEventBus, SqsTaskQueue
from control_plane_provider_aws.operators import AlbOperatorAuth
from control_plane_provider_aws.pools import SqsPoolDriver
from control_plane_provider_aws.provider import AwsProvider
from control_plane_provider_aws.secrets import SecretsManager
from control_plane_provider_aws.transactions import AwsTransaction
from tests.application.ports import conformance


def test_the_aws_adapters_satisfy_their_ports() -> None:
    document_store: type[IDocumentStore[Any, Any, AwsTransaction]] = DynamoDbDocumentStore
    event_bus: type[IEventBus] = SnsEventBus
    task_queue: type[ITaskQueue] = SqsTaskQueue
    secret_store: type[ISecretStore] = SecretsManager
    blob_store: type[IBlobStore] = S3Bucket
    pool_driver: type[IPoolDriver] = SqsPoolDriver
    job_runner: type[IJobRunner] = EcsJobRunner
    log_reader: type[ILogReader] = CloudWatchLogReader
    operator_auth: type[IOperatorAuth] = AlbOperatorAuth

    assert (
        len(
            {
                document_store,
                event_bus,
                task_queue,
                secret_store,
                blob_store,
                pool_driver,
                job_runner,
                log_reader,
                operator_auth,
            }
        )
        == 9
    )


def test_the_aws_provider_satisfies_the_provider_port() -> None:
    provider: ICloudProvider = AwsProvider()

    assert provider.name == "aws"


def test_the_aws_provider_hands_back_a_pool_driver() -> None:
    assert AwsProvider().pool_driver() is not None


def test_every_conformance_test_on_main_is_registered_or_declared_not_applicable() -> None:
    declared = set(test_conformance_suite.__all__) | set(test_conformance_suite.NOT_APPLICABLE)

    missing = sorted(set(_conformance_tests_on_main()) - declared)

    assert missing == []


def test_every_test_declared_not_applicable_gives_a_reason() -> None:
    assert all(reason.strip() != "" for reason in test_conformance_suite.NOT_APPLICABLE.values())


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
