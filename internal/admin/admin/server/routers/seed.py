from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from admin.server.auth import Operator, require_operator
from admin.server.dependencies import get_job_launcher
from admin.server.jobs import JobLauncher

router = APIRouter(prefix="/seed", tags=["Seed"], dependencies=[Depends(require_operator)])

OperatorDependency = Annotated[Operator, Depends(require_operator)]
LauncherDependency = Annotated[JobLauncher, Depends(get_job_launcher)]


class SeedRunRequest(BaseModel):
    organization_id: str | None = None


class LaunchedRun(BaseModel):
    execution_id: str


@router.post("/runs")
async def run_seed(request: SeedRunRequest, launcher: LauncherDependency, operator: OperatorDependency) -> LaunchedRun:
    args = ["run"]
    if request.organization_id is not None:
        args.extend(["--organization-id", request.organization_id])
    args.extend(["--requested-by", operator.email])

    return LaunchedRun(execution_id=await launcher.launch(group="seed", args=args))
