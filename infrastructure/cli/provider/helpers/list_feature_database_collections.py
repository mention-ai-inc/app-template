import os
from argparse import ArgumentParser
from typing import Any

import boto3
from feature_resources import feature_table_name, required_feature_environment

from control_plane_provider_aws.transactions import COLLECTION_ATTRIBUTE


def list_collections(
    *, feature_environment: str, configured_table_name: str | None, service: str | None, dynamodb: Any
) -> list[str]:
    table: Any = dynamodb.Table(feature_table_name(feature_environment, configured=configured_table_name))
    prefix = f"{feature_environment}{service}_" if service else feature_environment
    collections: set[str] = set()
    arguments: dict[str, Any] = {
        "ProjectionExpression": "#collection",
        "ExpressionAttributeNames": {"#collection": COLLECTION_ATTRIBUTE},
    }
    while True:
        page: dict[str, Any] = table.scan(**arguments)
        for item in page.get("Items", []):
            collection = item.get(COLLECTION_ATTRIBUTE)
            if isinstance(collection, str) and collection.startswith(prefix):
                collections.add(collection)
        cursor = page.get("LastEvaluatedKey")
        if not cursor:
            break
        arguments["ExclusiveStartKey"] = cursor
    return sorted(collections)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--service", type=str)
    args = parser.parse_args()

    print(
        ",".join(
            list_collections(
                feature_environment=required_feature_environment(),
                configured_table_name=os.environ.get("DYNAMODB_TABLE_NAME"),
                service=args.service,
                dynamodb=boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "us-east-1")),
            )
        )
    )
