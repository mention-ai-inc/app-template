import os
from typing import Any

import boto3
from feature_resources import belongs_to_feature_environment, required_feature_environment


def list_feature_queue_urls(*, feature_environment: str, sqs: Any) -> list[str]:
    urls: list[str] = []
    for page in sqs.get_paginator("list_queues").paginate(QueueNamePrefix=feature_environment):
        for queue_url in page.get("QueueUrls", []):
            tags: dict[str, str] = sqs.list_queue_tags(QueueUrl=queue_url).get("Tags", {})
            if belongs_to_feature_environment(tags, feature_environment):
                urls.append(queue_url)
    return urls


def purge_all_queues(*, feature_environment: str, sqs: Any) -> list[str]:
    if feature_environment == "":
        raise SystemExit("Refusing to purge production's queues: FEATURE_ENVIRONMENT is empty")

    queue_urls = list_feature_queue_urls(feature_environment=feature_environment, sqs=sqs)
    if not queue_urls:
        print(f"No task queues found for feature environment {feature_environment}")
        return []

    for queue_url in queue_urls:
        try:
            sqs.purge_queue(QueueUrl=queue_url)
            print(f"Purged queue: {queue_url}")
        except Exception as error:
            print(f"Failed to purge queue {queue_url}: {error!s}")

    print("Task queue purge complete")
    return queue_urls


if __name__ == "__main__":
    purge_all_queues(
        feature_environment=required_feature_environment(),
        sqs=boto3.client("sqs", region_name=os.environ.get("AWS_REGION", "us-east-1")),
    )
