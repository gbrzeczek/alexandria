from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import LanesDep, SessionDep
from app.schemas import JobDetail, JobPage, JobStatus
from app.services import jobs as service

router = APIRouter(tags=["jobs"])


@router.get("/jobs", response_model=JobPage)
def list_jobs(
    session: SessionDep,
    status: Annotated[list[JobStatus] | None, Query()] = None,
    book_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JobPage:
    return service.list_jobs(session, statuses=status, book_id=book_id, limit=limit, offset=offset)


@router.get("/jobs/{job_id}", response_model=JobDetail)
def get_job(job_id: int, session: SessionDep) -> JobDetail:
    return service.detail(session, job_id)


@router.post("/jobs/{job_id}/retry", response_model=JobDetail)
def retry_job(job_id: int, session: SessionDep, lanes: LanesDep) -> JobDetail:
    service.retry(session, lanes.for_type(service.get(session, job_id).type), job_id)
    return service.detail(session, job_id)


@router.post("/jobs/{job_id}/cancel", response_model=JobDetail)
def cancel_job(job_id: int, session: SessionDep, lanes: LanesDep) -> JobDetail:
    service.cancel(session, lanes.for_type(service.get(session, job_id).type), job_id)
    return service.detail(session, job_id)
