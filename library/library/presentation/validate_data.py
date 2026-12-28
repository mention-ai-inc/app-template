import asyncio
import importlib
import importlib.util
import json
import os
import sys
from argparse import ArgumentParser
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError

from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.application.ports.documents import DocumentID, IDocumentStore
from control_plane.application.ports.provider import ICloudProvider
from control_plane.application.ports.users import IUsersClient
from control_plane.domain.value_objects.users import OrganizationID
from control_plane.presentation.dependencies import get_users_client
from control_plane.providers.registry import DEFAULT_PROVIDER_NAME, get_cloud_provider
from library.domain.aggregates import Aggregate

REGISTRY_MODULES = ("presentation.registry.aggregates", "domain.aggregates")
REGISTRY_ATTRIBUTE = "AGGREGATES"
EXIT_VALID = 0
EXIT_INVALID = 1
EXIT_CANNOT_RUN = 2

type AggregateType = type[Aggregate[Any, Any, Any]]
type AggregateStore = IDocumentStore[Aggregate[Any, Any, Any], OrganizationID, Any]


class UnknownServiceError(Exception):
    pass


class DocumentError(BaseModel):
    service: str
    table_name: str
    organization_id: OrganizationID
    document_id: str
    error: str


@dataclass
class ServiceReport:
    service: str
    total_collections: int = 0
    total_records_validated: int = 0
    errors: list[DocumentError] = field(default_factory=list[DocumentError])

    def to_json(self) -> str:
        return json.dumps(
            {
                "service": self.service,
                "total_collections": self.total_collections,
                "total_records_validated": self.total_records_validated,
                "errors": [error.model_dump() for error in self.errors],
            }
        )


def stored_aggregates(*, package: str) -> list[AggregateType]:
    for registry in REGISTRY_MODULES:
        module_name = f"{package}.{registry}"
        if not __is_module(module_name):
            continue
        module = importlib.import_module(module_name)
        if hasattr(module, REGISTRY_ATTRIBUTE):
            aggregates: list[AggregateType] = getattr(module, REGISTRY_ATTRIBUTE)
            return aggregates
    registries = " or ".join(f"{package}.{registry}" for registry in REGISTRY_MODULES)
    raise UnknownServiceError(f"No {REGISTRY_ATTRIBUTE} registry in {registries}")


async def validate_service(
    *,
    service: str,
    aggregates: list[AggregateType],
    organization_ids: list[OrganizationID] | None,
    provider: ICloudProvider,
    users_client: IUsersClient,
    feature_environment: str,
) -> ServiceReport:
    report = ServiceReport(service=service)
    organizations = (
        sorted(organization.id for organization in await users_client.list_organizations())
        if organization_ids is None
        else organization_ids
    )

    for aggregate in aggregates:
        store: AggregateStore = provider.document_store(
            collection=aggregate.get_table_name(),
            model=aggregate,
            partition_key_type=OrganizationID,
            service=service,
            feature_environment=feature_environment,
        )
        for organization_id in organizations:
            await __validate_collection(
                store=store, aggregate=aggregate, organization_id=organization_id, report=report
            )

    return report


def main(argv: list[str] | None = None) -> int:
    parser = ArgumentParser(description="Parse every stored document of a service against its aggregates.")
    parser.add_argument("--service", required=True)
    parser.add_argument("--organization-id", action="append", default=[], dest="organization_ids")
    arguments = parser.parse_args(argv)
    service: str = arguments.service

    try:
        aggregates = stored_aggregates(package=f"{service}_service")
        provider = get_cloud_provider()
        report = asyncio.run(
            validate_service(
                service=service,
                aggregates=aggregates,
                organization_ids=__organizations_to_validate(
                    named=[OrganizationID(value) for value in arguments.organization_ids], provider=provider
                ),
                provider=provider,
                users_client=get_users_client(),
                feature_environment=os.getenv("FEATURE_ENVIRONMENT", ""),
            )
        )
    except Exception as error:
        print(f"Cannot validate {service}: {type(error).__name__}: {error}", file=sys.stderr)
        return EXIT_CANNOT_RUN

    print(report.to_json())
    return EXIT_INVALID if report.errors else EXIT_VALID


def __organizations_to_validate(
    *, named: list[OrganizationID], provider: ICloudProvider
) -> list[OrganizationID] | None:
    if named:
        return named
    if provider.name == DEFAULT_PROVIDER_NAME and not os.getenv("CLERK_SECRET_KEY"):
        print(
            "No organizations validated: CLERK_SECRET_KEY is not set, so there is no list of them. "
            "Name one with --organization-id to validate what the local provider stores for it.",
            file=sys.stderr,
        )
        return []
    return None


async def __validate_collection(
    *, store: AggregateStore, aggregate: AggregateType, organization_id: OrganizationID, report: ServiceReport
) -> None:
    with store.connect_to_partition(organization_id) as organization_store:
        document_ids = await organization_store.query_ids()
        if not document_ids:
            return

        report.total_collections += 1
        for document_id in document_ids:
            error = await __parse_error(store=organization_store, document_id=document_id)
            report.total_records_validated += 1
            if error is not None:
                report.errors.append(
                    DocumentError(
                        service=report.service,
                        table_name=aggregate.get_table_name(),
                        organization_id=organization_id,
                        document_id=document_id,
                        error=error,
                    )
                )


async def __parse_error(*, store: AggregateStore, document_id: DocumentID) -> str | None:
    try:
        await store.get(document_id=document_id)
    except PydanticValidationError as error:
        return "; ".join(
            f"{'.'.join(str(part) for part in detail['loc'])}: {detail['type']}"
            for detail in error.errors(include_input=False, include_url=False, include_context=False)
        )
    except ApplicationError as error:
        if error.error_type == ApplicationErrorType.RESOURCE_NOT_FOUND:
            return None
        return error.error_type.value
    return None


def __is_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except ModuleNotFoundError:
        return False


if __name__ == "__main__":
    sys.exit(main())
