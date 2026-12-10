from datetime import UTC, datetime, timedelta

import pytest

from control_plane._testutils.deployables import a_service
from control_plane.application.ports.documents import ArrayRemove, ArrayUnion, DocumentID, Increment, QueryFilter
from control_plane.domain.entities import Entity
from control_plane.infrastructure.errors import InfrastructureError
from control_plane_provider_azure.documents import (
    DOCUMENT_ID_FIELD,
    DOCUMENT_TYPE_FIELD,
    ENTITY_ID_FIELD,
    EXPIRES_AT_FIELD,
    NEVER_EXPIRES,
    PARTITION_KEY_FIELD,
    CosmosDocumentStore,
    to_cosmos_id,
    to_cosmos_item,
    to_cosmos_value,
    to_expiry_fields,
    to_field_adapters,
    to_partition_value,
    to_patch_operations,
    to_projected_fields,
    to_record,
    to_selected_fields,
    to_sql_condition,
    to_subcollection_type,
    to_typed_fields,
)
from control_plane_provider_azure.provider import AzureProvider
from tests.infrastructure.persistence.mocks import CompositeSubId, IntSubId, MainEntity, MainId, MockPartitionKey

SERVICE = a_service().value


class StampedEntity(Entity[MainId]):
    name: str
    stamped_at: datetime
    stamps: list[datetime] = []


ORGANIZATION_ID = "org_1"
DOCUMENT_ID = DocumentID("main_1")
NOW = datetime(2026, 1, 1, 12, 0, 0, 400000, tzinfo=UTC)
EXPIRES_AT = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)


def store(*, collection: str = "simple") -> CosmosDocumentStore[MainEntity, MockPartitionKey]:
    return CosmosDocumentStore(
        collection=collection, model=MainEntity, partition_key_type=MockPartitionKey, service=a_service()
    )


class TestTheContainer:
    def test_every_document_type_of_a_service_shares_the_service_container(self) -> None:
        assert store(collection="simple").container_name == store(collection="main").container_name == SERVICE

    def test_a_store_without_a_service_has_no_container_to_reach(self) -> None:
        with pytest.raises(InfrastructureError, match="one container per service"):
            CosmosDocumentStore(
                collection="simple", model=MainEntity, partition_key_type=MockPartitionKey, service=""
            ).container_name


class TestTheItem:
    def test_the_collection_id_becomes_the_document_type_discriminator(self) -> None:
        item = to_cosmos_item(
            document_type=f"{SERVICE}_simple", document_id=DOCUMENT_ID, partition_value=ORGANIZATION_ID, record={}
        )

        assert item[DOCUMENT_TYPE_FIELD] == f"{SERVICE}_simple"

    def test_the_item_id_carries_the_document_type_so_two_collections_cannot_collide(self) -> None:
        simple = to_cosmos_id(document_type=f"{SERVICE}_simple", document_id=DOCUMENT_ID)
        main = to_cosmos_id(document_type=f"{SERVICE}_main", document_id=DOCUMENT_ID)

        assert simple == f"{SERVICE}_simple:main_1"
        assert simple != main

    def test_an_item_id_that_cosmos_cannot_hold_is_refused(self) -> None:
        with pytest.raises(InfrastructureError, match="cannot contain"):
            to_cosmos_id(document_type=f"{SERVICE}_simple", document_id=DocumentID("a/b"))

    def test_the_entity_identity_is_kept_beside_the_item_id_in_its_own_json_shape(self) -> None:
        item = to_cosmos_item(
            document_type=f"{SERVICE}_simple",
            document_id=DocumentID("7"),
            partition_value=ORGANIZATION_ID,
            record={"id": 7},
        )

        assert item[ENTITY_ID_FIELD] == 7
        assert item[DOCUMENT_ID_FIELD] == "7"

    def test_the_partition_value_is_a_field_rather_than_a_path(self) -> None:
        item = to_cosmos_item(
            document_type=f"{SERVICE}_simple", document_id=DOCUMENT_ID, partition_value=ORGANIZATION_ID, record={}
        )

        assert item[PARTITION_KEY_FIELD] == ORGANIZATION_ID

    def test_an_item_round_trips_back_to_the_record_it_was_built_from(self) -> None:
        record = {"id": "main_1", "name": "hammer"}

        item = to_cosmos_item(
            document_type=f"{SERVICE}_simple",
            document_id=DOCUMENT_ID,
            partition_value=ORGANIZATION_ID,
            record=record,
        )

        assert to_record({**item, "_etag": "etag-1", "_ts": 1}) == record

    def test_a_subcollection_is_a_document_type_of_its_own_inside_the_same_container(self) -> None:
        subcollection_type = to_subcollection_type(
            collection_id=f"{SERVICE}_main", document_id=DOCUMENT_ID, subentity_name="int_subs"
        )

        assert subcollection_type == f"{SERVICE}_main|main_1|int_subs"
        assert "/" not in to_cosmos_id(document_type=subcollection_type, document_id=DocumentID("1"))


class TestPartitioning:
    def test_a_connected_partition_is_the_partition_value(self) -> None:
        partition_key = MockPartitionKey()

        with store().connect_to_partition(partition_key) as scoped:
            assert scoped.active_partition_key == partition_key

    def test_an_unpartitioned_collection_takes_the_organization_off_the_document(self) -> None:
        value = to_partition_value(collection_id=f"{SERVICE}_commands", record={"organization_id": ORGANIZATION_ID})

        assert value == ORGANIZATION_ID

    def test_a_document_that_names_no_organization_shares_the_partition_of_its_collection(self) -> None:
        assert to_partition_value(collection_id=f"{SERVICE}_simple", record={}) == f"{SERVICE}_simple"


class TestIdentities:
    def test_an_integer_identity_survives_as_a_decimal_document_id(self) -> None:
        assert store().to_document_id(IntSubId(7)) == "7"

    def test_a_composite_identity_becomes_an_id_a_cosmos_item_can_hold(self) -> None:
        document_id = store().to_document_id(CompositeSubId(org="acme", user="nash"))

        assert all(character not in document_id for character in ("/", "\\", "?", "#"))
        assert CompositeSubId.from_id(id=document_id) == CompositeSubId(org="acme", user="nash")


class TestFieldUpdates:
    def test_an_increment_is_cosmos_s_own_increment_rather_than_the_value_that_was_read_plus_one(self) -> None:
        operations = to_patch_operations({"counter": Increment(3)}, item={"counter": 4}, now=NOW)

        assert operations == [{"op": "incr", "path": "/counter", "value": 3}]

    def test_an_array_union_does_not_duplicate_a_member_that_is_already_there(self) -> None:
        operations = to_patch_operations({"tags": ArrayUnion(["x", "y"])}, item={"tags": ["x"]}, now=NOW)

        assert operations == [{"op": "set", "path": "/tags", "value": ["x", "y"]}]

    def test_an_array_remove_drops_the_named_members(self) -> None:
        operations = to_patch_operations({"tags": ArrayRemove(["x"])}, item={"tags": ["x", "y"]}, now=NOW)

        assert operations == [{"op": "set", "path": "/tags", "value": ["y"]}]

    def test_an_array_union_of_a_datetime_already_stored_does_not_add_it_again(self) -> None:
        stored = {"seen_at": [EXPIRES_AT.isoformat()]}

        operations = to_patch_operations({"seen_at": ArrayUnion([EXPIRES_AT, NOW])}, item=stored, now=NOW)

        assert operations == [{"op": "set", "path": "/seen_at", "value": [EXPIRES_AT.isoformat(), NOW.isoformat()]}]

    def test_an_array_remove_of_a_datetime_drops_its_stored_form(self) -> None:
        stored = {"seen_at": [EXPIRES_AT.isoformat(), NOW.isoformat()]}

        operations = to_patch_operations({"seen_at": ArrayRemove([EXPIRES_AT])}, item=stored, now=NOW)

        assert operations == [{"op": "set", "path": "/seen_at", "value": [NOW.isoformat()]}]


class TestExpiry:
    def test_the_expiry_becomes_whole_seconds_to_live_beside_the_absolute_instant(self) -> None:
        fields = to_expiry_fields(EXPIRES_AT, now=NOW)

        assert fields == {"ttl": 86400, EXPIRES_AT_FIELD: "2026-01-02T12:00:00+00:00"}

    def test_an_expiry_already_past_lives_the_shortest_time_cosmos_allows(self) -> None:
        assert to_expiry_fields(NOW - timedelta(hours=1), now=NOW)["ttl"] == 1

    def test_no_expiry_never_expires(self) -> None:
        assert to_expiry_fields(None, now=NOW) == {"ttl": NEVER_EXPIRES, EXPIRES_AT_FIELD: None}

    def test_an_item_reads_back_the_absolute_instant_rather_than_the_seconds(self) -> None:
        item = to_cosmos_item(
            document_type=f"{SERVICE}_expiring",
            document_id=DOCUMENT_ID,
            partition_value=ORGANIZATION_ID,
            record={"id": "main_1", "ttl": "2026-01-02T12:00:00Z"},
        )

        assert isinstance(item["ttl"], int)
        assert to_record({**item, "_ts": 1})["ttl"] == EXPIRES_AT

    def test_an_item_written_with_an_iso_string_ttl_still_reads_back_its_instant(self) -> None:
        item = {ENTITY_ID_FIELD: "main_1", "ttl": "2026-01-02T12:00:00+00:00", "_ts": 1}

        assert to_record(item)["ttl"] == EXPIRES_AT

    def test_an_item_holding_only_seconds_to_live_reads_back_from_its_last_write(self) -> None:
        item = {ENTITY_ID_FIELD: "main_1", "ttl": 60, "_ts": int(EXPIRES_AT.timestamp()) - 60}

        assert to_record(item)["ttl"] == EXPIRES_AT

    def test_a_patch_that_leaves_the_expiry_alone_restarts_only_its_seconds_from_now(self) -> None:
        stored = {"ttl": 5, EXPIRES_AT_FIELD: "2026-01-02T12:00:00+00:00"}

        operations = to_patch_operations({"name": "renamed"}, item=stored, now=NOW)

        assert operations == [
            {"op": "set", "path": "/name", "value": "renamed"},
            {"op": "set", "path": "/ttl", "value": 86400},
        ]

    def test_a_patch_of_a_document_that_never_expires_spends_nothing_on_expiry(self) -> None:
        stored = {"name": "x", "ttl": NEVER_EXPIRES, EXPIRES_AT_FIELD: None}

        assert to_patch_operations({"name": "renamed"}, item=stored, now=NOW) == [
            {"op": "set", "path": "/name", "value": "renamed"}
        ]

    def test_a_patch_of_a_document_holding_only_seconds_to_live_also_keeps_the_instant(self) -> None:
        stored = {"ttl": 60, "_ts": int(EXPIRES_AT.timestamp()) - 60}

        operations = to_patch_operations({"name": "renamed"}, item=stored, now=NOW)

        assert operations == [
            {"op": "set", "path": "/name", "value": "renamed"},
            {"op": "set", "path": "/ttl", "value": 86400},
            {"op": "set", "path": f"/{EXPIRES_AT_FIELD}", "value": "2026-01-02T12:00:00+00:00"},
        ]

    def test_a_patch_of_a_document_without_expiry_adds_none(self) -> None:
        assert to_patch_operations({"name": "renamed"}, item={"name": "x"}, now=NOW) == [
            {"op": "set", "path": "/name", "value": "renamed"}
        ]

    def test_a_patch_that_clears_the_expiry_stores_never_expires(self) -> None:
        stored = {"ttl": 5, EXPIRES_AT_FIELD: "2026-01-02T12:00:00+00:00"}

        assert to_patch_operations({"ttl": None}, item=stored, now=NOW) == [
            {"op": "set", "path": "/ttl", "value": NEVER_EXPIRES},
            {"op": "set", "path": f"/{EXPIRES_AT_FIELD}", "value": None},
        ]

    def test_a_patch_that_sets_the_expiry_stores_it_natively(self) -> None:
        operations = to_patch_operations({"ttl": EXPIRES_AT}, item={}, now=NOW)

        assert operations == [
            {"op": "set", "path": "/ttl", "value": 86400},
            {"op": "set", "path": f"/{EXPIRES_AT_FIELD}", "value": "2026-01-02T12:00:00+00:00"},
        ]


class TestFieldSelection:
    def test_the_entity_id_and_the_expiry_are_projected_from_where_they_are_stored(self) -> None:
        assert to_projected_fields(["id", "ttl", "name"]) == [ENTITY_ID_FIELD, EXPIRES_AT_FIELD, "ttl", "_ts", "name"]

    def test_a_projected_item_comes_back_in_the_port_form(self) -> None:
        item = {ENTITY_ID_FIELD: "main_1", EXPIRES_AT_FIELD: "2026-01-02T12:00:00+00:00", "ttl": 9, "_ts": 1}

        assert to_selected_fields(item, fields=["id", "ttl", "name"]) == {"id": "main_1", "ttl": EXPIRES_AT}

    def test_a_datetime_stored_as_an_iso_string_comes_back_as_the_datetime_the_entity_holds(self) -> None:
        fields = ["name", "stamped_at", "stamps"]
        stored = StampedEntity(id=MainId(), name="kept", stamped_at=EXPIRES_AT, stamps=[NOW]).model_dump(mode="json")

        typed = to_typed_fields(
            {field: stored[field] for field in fields}, adapters=to_field_adapters(StampedEntity, fields=fields)
        )

        assert typed == {"name": "kept", "stamped_at": EXPIRES_AT, "stamps": [NOW]}

    def test_a_field_the_entity_does_not_declare_comes_back_as_stored(self) -> None:
        assert to_typed_fields({"extra": "2026-01-02T12:00:00+00:00"}, adapters={}) == {
            "extra": "2026-01-02T12:00:00+00:00"
        }


class TestQueryTranslation:
    @pytest.mark.parametrize(
        ("operator", "expected"),
        [
            ("==", "c.name = @p"),
            ("!=", "c.name != @p"),
            (">", "c.name > @p"),
            (">=", "c.name >= @p"),
            ("<", "c.name < @p"),
            ("<=", "c.name <= @p"),
            ("in", "ARRAY_CONTAINS(@p, c.name)"),
            ("not_in", "NOT ARRAY_CONTAINS(@p, c.name)"),
            ("array_contains", "ARRAY_CONTAINS(c.name, @p)"),
        ],
    )
    def test_every_query_operator_has_a_cosmos_sql_form(self, operator: str, expected: str) -> None:
        assert to_sql_condition(field="name", operator=operator, name="@p") == expected

    def test_an_operator_cosmos_cannot_express_is_refused(self) -> None:
        with pytest.raises(InfrastructureError, match="no SQL comparison"):
            to_sql_condition(field="name", operator="~=", name="@p")

    def test_a_datetime_filter_becomes_an_iso_string_cosmos_can_compare(self) -> None:
        query_filter = QueryFilter(field="created_at", operator=">", value=datetime(2026, 1, 1, tzinfo=UTC))

        assert to_cosmos_value(query_filter.value) == "2026-01-01T00:00:00+00:00"


def test_the_provider_hands_back_a_cosmos_document_store() -> None:
    assert isinstance(
        AzureProvider().document_store(
            collection="simple", model=MainEntity, partition_key_type=MockPartitionKey, service=a_service()
        ),
        CosmosDocumentStore,
    )
