from fastapi import APIRouter, Request, Response, status

from app.api.deps import SessionDep
from app.schemas import ClipRequest, ClipResponse
from app.services import clips as service
from app.services import jobs as job_service

router = APIRouter(prefix="/clips", tags=["clips"])


@router.post("", response_model=ClipResponse, status_code=status.HTTP_202_ACCEPTED)
def clip(
    req: ClipRequest, session: SessionDep, request: Request, response: Response
) -> ClipResponse:
    lane = request.app.state.fetch_worker
    job, book_id, running, (library_id, folder_id) = service.enqueue_clip(session, lane, req)
    where = {"library_id": library_id, "folder_id": folder_id}
    if job is None:
        response.status_code = status.HTTP_200_OK
        if book_id is not None:
            return ClipResponse(status="exists", book_id=book_id, **where)
        assert running is not None
        return ClipResponse(
            status="in_progress", job=job_service.detail(session, running.id), **where
        )
    session.commit()
    lane.wake()
    return ClipResponse(status="queued", job=job_service.detail(session, job.id), **where)
