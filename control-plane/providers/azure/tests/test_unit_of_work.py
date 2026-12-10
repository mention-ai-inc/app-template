import pytest
from azure.cosmos.exceptions import CosmosHttpResponseError
from pytest_mock import MockerFixture

from control_plane._testutils.deployables import a_service
from control_plane.application.errors import ApplicationError, ApplicationErrorType
from control_plane.infrastructure.errors import InfrastructureError, InfrastructureErrorType
from control_plane_provider_azure.transactions import (
    MAX_BATCH_OPERATIONS,
    MAX_PATCH_OPERATIONS,
    BufferedWrite,
    CosmosTransaction,
)
from control_plane_provider_azure.unit_of_work import azure_unit_of_work, commit, get_current_azure_transaction

SERVICE = a_service().value
CONTAINER = SERVICE
PARTITION = "org_1"


def buffered(
    *, cosmos_id: str, partition_value: str = PARTITION, operation: str = "upsert", etag: str | None = None
) -> BufferedWrite:
    return BufferedWrite(
        container_name=CONTAINER,
        cosmos_id=cosmos_id,
        partition_value=partition_value,
        operation=operation,  # pyright: ignore[reportArgumentType]
        item={"id": cosmos_id},
        patch_operations=None,
        etag=etag,
    )


@pytest.fixture
def batches(mocker: MockerFixture) -> list[tuple[list[tuple[str, tuple[object, ...], dict[str, object]]], str]]:
    recorded: list[tuple[list[tuple[str, tuple[object, ...], dict[str, object]]], str]] = []

    async def execute_item_batch(
        *, batch_operations: list[tuple[str, tuple[object, ...], dict[str, object]]], partition_key: str
    ) -> None:
        recorded.append((batch_operations, partition_key))

    container = mocker.MagicMock()
    container.execute_item_batch = execute_item_batch
    mocker.patch("control_plane_provider_azure.unit_of_work.AzureClients.container", return_value=container)
    return recorded


class TestLifecycle:
    async def test_the_transaction_only_exists_inside_the_block(self, batches: object) -> None:  # noqa: ARG002
        with pytest.raises(InfrastructureError) as before:
            get_current_azure_transaction()

        async with azure_unit_of_work():
            assert isinstance(get_current_azure_transaction(), CosmosTransaction)

        assert before.value.error_type == InfrastructureErrorType.ENVIRONMENT_ERROR

    async def test_a_block_that_buffered_nothing_sends_no_batch(self, batches: list[tuple[list[object], str]]) -> None:
        async with azure_unit_of_work():
            get_current_azure_transaction()

        assert batches == []


class TestTheBatch:
    async def test_every_buffered_write_becomes_one_operation_in_one_partition(
        self, batches: list[tuple[list[tuple[str, tuple[object, ...], dict[str, object]]], str]]
    ) -> None:
        transaction = CosmosTransaction()
        transaction.writes = [buffered(cosmos_id="a"), buffered(cosmos_id="b", operation="delete")]

        await commit(transaction)

        operations, partition_key = batches[0]
        assert [operation for operation, _, _ in operations] == ["upsert", "delete"]
        assert partition_key == PARTITION

    async def test_a_document_read_inside_the_block_is_written_back_with_its_etag(
        self, batches: list[tuple[list[tuple[str, tuple[object, ...], dict[str, object]]], str]]
    ) -> None:
        transaction = CosmosTransaction()
        transaction.writes = [buffered(cosmos_id="a", etag="etag-1")]

        await commit(transaction)

        operations, _ = batches[0]
        assert operations[0][2] == {"if_match_etag": "etag-1"}

    async def test_a_document_seen_absent_is_written_as_a_create_that_fails_if_it_appeared(
        self, batches: list[tuple[list[tuple[str, tuple[object, ...], dict[str, object]]], str]]
    ) -> None:
        transaction = CosmosTransaction()
        transaction.writes = [buffered(cosmos_id="a", operation="create")]

        await commit(transaction)

        operations, _ = batches[0]
        assert operations == [("create", ({"id": "a"},), {})]

    async def test_writing_the_same_document_twice_collapses_to_its_last_state(
        self, batches: list[tuple[list[tuple[str, tuple[object, ...], dict[str, object]]], str]]
    ) -> None:
        transaction = CosmosTransaction()
        transaction.writes = [buffered(cosmos_id="a"), buffered(cosmos_id="a", operation="delete")]

        await commit(transaction)

        operations, _ = batches[0]
        assert [operation for operation, _, _ in operations] == ["delete"]

    async def test_a_patch_buffered_after_a_delete_of_the_same_document_leaves_the_conditional_delete(
        self, batches: list[tuple[list[tuple[str, tuple[object, ...], dict[str, object]]], str]]
    ) -> None:
        transaction = CosmosTransaction()
        transaction.writes = [
            buffered(cosmos_id="a", operation="delete", etag="etag-1"),
            BufferedWrite(
                container_name=CONTAINER,
                cosmos_id="a",
                partition_value=PARTITION,
                operation="patch",
                item=None,
                patch_operations=[{"op": "set", "path": "/name", "value": "renamed"}],
                etag="etag-1",
            ),
        ]

        await commit(transaction)

        operations, _ = batches[0]
        assert operations == [("delete", ("a",), {"if_match_etag": "etag-1"})]


class TestTheSinglePartitionConstraint:
    async def test_a_block_that_spans_two_logical_partitions_refuses_to_commit(
        self, batches: list[tuple[list[object], str]]
    ) -> None:
        transaction = CosmosTransaction()
        transaction.writes = [buffered(cosmos_id="a"), buffered(cosmos_id="b", partition_value="org_2")]

        with pytest.raises(InfrastructureError) as exc_info:
            await commit(transaction)

        assert "one logical partition" in exc_info.value.message
        assert batches == []

    async def test_a_block_larger_than_a_batch_refuses_to_commit(self, batches: list[tuple[list[object], str]]) -> None:
        transaction = CosmosTransaction()
        transaction.writes = [buffered(cosmos_id=f"a{index}") for index in range(MAX_BATCH_OPERATIONS + 1)]

        with pytest.raises(InfrastructureError) as exc_info:
            await commit(transaction)

        assert str(MAX_BATCH_OPERATIONS) in exc_info.value.message
        assert batches == []

    async def test_a_patch_past_cosmos_s_operation_limit_is_split_and_only_its_first_part_is_conditional(
        self, batches: list[tuple[list[tuple[str, tuple[object, ...], dict[str, object]]], str]]
    ) -> None:
        operations = [{"op": "set", "path": f"/f{index}", "value": index} for index in range(MAX_PATCH_OPERATIONS + 3)]
        transaction = CosmosTransaction()
        transaction.writes = [
            BufferedWrite(
                container_name=CONTAINER,
                cosmos_id="a",
                partition_value=PARTITION,
                operation="patch",
                item=None,
                patch_operations=operations,
                etag="etag_1",
            )
        ]

        await commit(transaction)

        sent, _ = batches[0]
        assert [(kind, arguments[1], conditions) for kind, arguments, conditions in sent] == [
            ("patch", operations[:MAX_PATCH_OPERATIONS], {"if_match_etag": "etag_1"}),
            ("patch", operations[MAX_PATCH_OPERATIONS:], {}),
        ]

    async def test_the_batch_limit_counts_the_parts_of_a_split_patch(
        self, batches: list[tuple[list[object], str]]
    ) -> None:
        operations = [{"op": "set", "path": f"/f{index}", "value": index} for index in range(MAX_PATCH_OPERATIONS + 1)]
        transaction = CosmosTransaction()
        transaction.writes = [buffered(cosmos_id=f"a{index}") for index in range(MAX_BATCH_OPERATIONS - 1)] + [
            BufferedWrite(
                container_name=CONTAINER,
                cosmos_id="patched",
                partition_value=PARTITION,
                operation="patch",
                item=None,
                patch_operations=operations,
                etag=None,
            )
        ]

        with pytest.raises(InfrastructureError) as exc_info:
            await commit(transaction)

        assert str(MAX_BATCH_OPERATIONS) in exc_info.value.message
        assert batches == []


class TestContention:
    @pytest.mark.parametrize("status_code", [409, 412, 449, 429])
    async def test_a_contended_batch_becomes_a_transaction_conflict(
        self, mocker: MockerFixture, status_code: int
    ) -> None:
        self.__reject_with(mocker, status_code=status_code)
        transaction = CosmosTransaction()
        transaction.writes = [buffered(cosmos_id="a")]

        with pytest.raises(ApplicationError) as exc_info:
            await commit(transaction)

        assert exc_info.value.error_type == ApplicationErrorType.TRANSACTION_CONFLICT

    async def test_any_other_rejection_stays_an_infrastructure_error(self, mocker: MockerFixture) -> None:
        self.__reject_with(mocker, status_code=400)
        transaction = CosmosTransaction()
        transaction.writes = [buffered(cosmos_id="a")]

        with pytest.raises(InfrastructureError) as exc_info:
            await commit(transaction)

        assert exc_info.value.error_type == InfrastructureErrorType.CLOUD_ERROR

    def __reject_with(self, mocker: MockerFixture, *, status_code: int) -> None:
        error = CosmosHttpResponseError(message="rejected")
        error.status_code = status_code

        async def execute_item_batch(**_: object) -> None:
            raise error

        container = mocker.MagicMock()
        container.execute_item_batch = execute_item_batch
        mocker.patch("control_plane_provider_azure.unit_of_work.AzureClients.container", return_value=container)
