from control_plane_provider_aws.identity import AwsRuntimeContext
from control_plane_provider_aws.messaging import SqsTaskQueue


class TestDeliveryAttempt:
    def test_the_attempt_is_the_receive_count_the_pool_passed_on(self) -> None:
        assert SqsTaskQueue().delivery_attempt({"x-sqs-approximate-receive-count": "3"}) == 3

    def test_a_request_the_pool_did_not_deliver_is_attempt_one(self) -> None:
        assert SqsTaskQueue().delivery_attempt({}) == 1

    def test_an_unreadable_receive_count_is_attempt_one(self) -> None:
        assert SqsTaskQueue().delivery_attempt({"x-sqs-approximate-receive-count": "many"}) == 1


class TestRequestTraceId:
    def test_the_trace_id_is_the_root_of_the_load_balancer_s_header(self) -> None:
        trace_id = AwsRuntimeContext().request_trace_id(
            {"x-amzn-trace-id": "Self=1-67891234-12456789abcdef012345678;Root=1-67891233-abcdef012345678912345678"}
        )

        assert trace_id == "1-67891233-abcdef012345678912345678"

    def test_a_request_without_the_header_has_no_trace_id(self) -> None:
        assert AwsRuntimeContext().request_trace_id({}) is None
