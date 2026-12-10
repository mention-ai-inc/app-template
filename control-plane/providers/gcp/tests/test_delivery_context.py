from control_plane_provider_gcp.cloud.tasks import Tasks
from control_plane_provider_gcp.identity import GcpRuntimeContext


class TestDeliveryAttempt:
    def test_a_first_delivery_is_attempt_one(self) -> None:
        assert Tasks().delivery_attempt({"x-cloudtasks-taskretrycount": "0"}) == 1

    def test_a_retried_task_is_its_retry_count_plus_one(self) -> None:
        assert Tasks().delivery_attempt({"x-cloudtasks-taskretrycount": "2"}) == 3

    def test_a_request_cloud_tasks_did_not_deliver_is_attempt_one(self) -> None:
        assert Tasks().delivery_attempt({}) == 1

    def test_an_unreadable_retry_count_is_attempt_one(self) -> None:
        assert Tasks().delivery_attempt({"x-cloudtasks-taskretrycount": "many"}) == 1


class TestRequestTraceId:
    def test_the_trace_id_is_the_trace_part_of_the_google_front_end_s_header(self) -> None:
        trace_id = GcpRuntimeContext().request_trace_id(
            {"x-cloud-trace-context": "105445aa7843bc8bf206b120001000/1;o=1"}
        )

        assert trace_id == "105445aa7843bc8bf206b120001000"

    def test_a_request_without_the_header_has_no_trace_id(self) -> None:
        assert GcpRuntimeContext().request_trace_id({}) is None
