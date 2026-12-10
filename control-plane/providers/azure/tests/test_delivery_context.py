from control_plane_provider_azure.identity import AzureRuntimeContext
from control_plane_provider_azure.messaging import ServiceBusTaskQueue


class TestDeliveryAttempt:
    def test_the_attempt_is_the_delivery_count_the_pool_passed_on(self) -> None:
        assert ServiceBusTaskQueue().delivery_attempt({"x-servicebus-delivery-count": "3"}) == 3

    def test_a_request_the_pool_did_not_deliver_is_attempt_one(self) -> None:
        assert ServiceBusTaskQueue().delivery_attempt({}) == 1

    def test_an_unreadable_delivery_count_is_attempt_one(self) -> None:
        assert ServiceBusTaskQueue().delivery_attempt({"x-servicebus-delivery-count": "many"}) == 1


class TestRequestTraceId:
    def test_the_trace_id_is_front_door_s_reference(self) -> None:
        trace_id = AzureRuntimeContext().request_trace_id(
            {
                "x-azure-ref": "0zxV+XAAAAABKMMOjBv2NT4TY6SQVjC0zV1NURURHRTA2MTkANDM3YzgyY2QtMzYwYS00YTU0LTk0YzMtNWZmNzA3NjQ3Nzgz"
            }
        )

        assert (
            trace_id
            == "0zxV+XAAAAABKMMOjBv2NT4TY6SQVjC0zV1NURURHRTA2MTkANDM3YzgyY2QtMzYwYS00YTU0LTk0YzMtNWZmNzA3NjQ3Nzgz"
        )

    def test_a_request_without_the_header_has_no_trace_id(self) -> None:
        assert AzureRuntimeContext().request_trace_id({}) is None
