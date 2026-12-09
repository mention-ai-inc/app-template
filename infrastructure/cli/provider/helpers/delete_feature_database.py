import os
from typing import Any

import boto3
from feature_resources import feature_table_name, required_feature_environment

from control_plane_provider_aws.transactions import PARTITION_KEY_ATTRIBUTE, SORT_KEY_ATTRIBUTE


def delete_feature_environment(*, feature_environment: str, configured_table_name: str | None, dynamodb: Any) -> int:
    table_name = feature_table_name(feature_environment, configured=configured_table_name)
    table: Any = dynamodb.Table(table_name)

    print(f"Deleting every document in '{table_name}' for feature environment '{feature_environment}'")

    deleted = 0
    arguments: dict[str, Any] = {"ProjectionExpression": f"{PARTITION_KEY_ATTRIBUTE}, {SORT_KEY_ATTRIBUTE}"}
    while True:
        page: dict[str, Any] = table.scan(**arguments)
        items: list[dict[str, Any]] = page.get("Items", [])
        if items:
            with table.batch_writer() as batch:
                for item in items:
                    batch.delete_item(
                        Key={
                            PARTITION_KEY_ATTRIBUTE: item[PARTITION_KEY_ATTRIBUTE],
                            SORT_KEY_ATTRIBUTE: item[SORT_KEY_ATTRIBUTE],
                        }
                    )
                    deleted += 1
        cursor = page.get("LastEvaluatedKey")
        if not cursor:
            break
        arguments["ExclusiveStartKey"] = cursor

    print(f"Deleted {deleted} documents from '{table_name}'")
    return deleted


if __name__ == "__main__":
    delete_feature_environment(
        feature_environment=required_feature_environment(),
        configured_table_name=os.environ.get("DYNAMODB_TABLE_NAME"),
        dynamodb=boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "us-east-1")),
    )
