from control_plane.application.ports.jobs import JobExecution
from control_plane.providers.local.jobs import LocalJobRunner

JOB_NAME = "a-job"


async def test_inside_a_job_the_current_execution_is_the_one_running() -> None:
    runner = LocalJobRunner()
    seen: list[JobExecution | None] = []

    async def handler(args: list[str]) -> None:  # noqa: ARG001
        seen.append(await runner.current_execution())

    runner.register(job_name=JOB_NAME, handler=handler)
    execution_id = await runner.run_job(job_name=JOB_NAME, args=["run"])
    await next(iter(runner.running))

    assert len(seen) == 1
    current = seen[0]
    assert current is not None
    assert current.execution_id == execution_id
    assert current.job_name == JOB_NAME
    assert current.args == ["run"]


async def test_the_local_runner_attests_no_one() -> None:
    runner = LocalJobRunner()

    async def handler(args: list[str]) -> None:  # noqa: ARG001
        return None

    runner.register(job_name=JOB_NAME, handler=handler)
    execution_id = await runner.run_job(job_name=JOB_NAME, args=[])

    execution = await runner.get_execution(job_name=JOB_NAME, execution_id=execution_id)

    assert execution.started_by is None
