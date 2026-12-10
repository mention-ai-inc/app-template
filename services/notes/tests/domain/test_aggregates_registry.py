import notes_service
from library._testutils.aggregates import defined_aggregates
from notes_service.domain.aggregates import AGGREGATES


def test_every_aggregate_the_service_defines_is_registered() -> None:
    assert defined_aggregates(notes_service) == set(AGGREGATES)
