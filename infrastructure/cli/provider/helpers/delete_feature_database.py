import os
from typing import Any, cast

from azure.cosmos import CosmosClient, DatabaseProxy
from azure.identity import DefaultAzureCredential

DATABASE_NAME_SUFFIX = "acme"


def feature_database_name(feature_environment: str, /) -> str:
    return f"{feature_environment}{DATABASE_NAME_SUFFIX}"


def refusal(*, feature_environment: str, database_name: str) -> str | None:
    if not feature_environment:
        return f"Refusing to empty '{database_name}': that is production, not a feature environment"
    if database_name != feature_database_name(feature_environment):
        return (
            f"Refusing to empty '{database_name}': feature environment '{feature_environment}' owns exactly "
            f"'{feature_database_name(feature_environment)}'"
        )
    return None


def partition_key_field(container_properties: dict[str, Any], /) -> str:
    paths = cast(list[str], container_properties["partitionKey"]["paths"])
    return paths[0].removeprefix("/")


def database(*, endpoint: str, database_name: str) -> DatabaseProxy:
    client = CosmosClient(url=endpoint, credential=DefaultAzureCredential())
    return client.get_database_client(database_name)


def delete_feature_environment(*, feature_environment: str, database_name: str, endpoint: str) -> None:
    refused = refusal(feature_environment=feature_environment, database_name=database_name)
    if refused is not None:
        raise SystemExit(refused)

    print(f"Deleting every document in '{database_name}' for feature environment '{feature_environment}'")

    feature_database = database(endpoint=endpoint, database_name=database_name)
    deleted = 0
    for container_properties in feature_database.list_containers():
        container_name = cast(str, container_properties["id"])
        container = feature_database.get_container_client(container_name)
        field = partition_key_field(cast(dict[str, Any], container_properties))
        query = f'SELECT c.id, c["{field}"] AS partition_value FROM c'
        items = list(cast(Any, container.query_items(query=query, enable_cross_partition_query=True)))
        for item in items:
            container.delete_item(item=cast(str, item["id"]), partition_key=item["partition_value"])
            deleted += 1
        print(f"Deleted {len(items)} documents from container '{container_name}'")

    print(f"Deleted {deleted} documents from '{database_name}'")


if __name__ == "__main__":
    environment = os.environ["FEATURE_ENVIRONMENT"]
    delete_feature_environment(
        feature_environment=environment,
        database_name=os.environ.get("COSMOS_DATABASE") or feature_database_name(environment),
        endpoint=os.environ["COSMOS_ENDPOINT"],
    )
