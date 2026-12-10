import os

TABLE_BASE_NAME = "acme"
ENVIRONMENT_TAG = "Environment"


def required_feature_environment() -> str:
    feature_environment = os.environ.get("FEATURE_ENVIRONMENT", "")
    if feature_environment == "":
        raise SystemExit("Refusing to clear production: FEATURE_ENVIRONMENT is empty")
    return feature_environment


def feature_table_name(feature_environment: str, /, *, configured: str | None) -> str:
    if feature_environment == "":
        raise SystemExit("Refusing to touch production's table: FEATURE_ENVIRONMENT is empty")

    table_name = f"{feature_environment}{TABLE_BASE_NAME}"
    if configured and configured != table_name:
        raise SystemExit(
            f"Refusing to use '{configured}' from DYNAMODB_TABLE_NAME: "
            f"feature environment '{feature_environment}' owns '{table_name}'"
        )
    return table_name


def belongs_to_feature_environment(tags: dict[str, str], feature_environment: str, /) -> bool:
    return feature_environment != "" and tags.get(ENVIRONMENT_TAG) == feature_environment
