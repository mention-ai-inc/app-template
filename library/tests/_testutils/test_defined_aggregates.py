from library._testutils.aggregates import defined_aggregates
from tests._testutils import sample_service
from tests._testutils.sample_service.domain.aggregates import Crate, Parcel
from tests.domain.audit._widget import Widget


def test_every_concrete_aggregate_a_package_defines_in_its_domain_is_found() -> None:
    assert defined_aggregates(sample_service) == {Parcel, Crate}


def test_an_aggregate_another_package_defines_is_not_found() -> None:
    assert Widget not in defined_aggregates(sample_service)
