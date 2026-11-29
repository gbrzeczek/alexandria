from typing import Annotated

from fastapi import APIRouter, Query, Response, status

from app.api.deps import SecretBoxDep, SessionDep, WorkerDep
from app.schemas import (
    JobDetail,
    KindleTargetCreate,
    KindleTargetOut,
    KindleTargetUpdate,
    SendLogPage,
    SendRequest,
)
from app.services import books as book_service
from app.services import jobs as job_service
from app.services import sending as service

router = APIRouter(tags=["kindle"])


@router.get("/kindle-targets", response_model=list[KindleTargetOut])
def list_targets(session: SessionDep) -> list[KindleTargetOut]:
    return service.list_targets(session)


@router.post("/kindle-targets", response_model=KindleTargetOut, status_code=status.HTTP_201_CREATED)
def create_target(data: KindleTargetCreate, session: SessionDep) -> KindleTargetOut:
    return service.target_out(session, service.create_target(session, data))


@router.patch("/kindle-targets/{target_id}", response_model=KindleTargetOut)
def update_target(target_id: int, data: KindleTargetUpdate, session: SessionDep) -> KindleTargetOut:
    return service.target_out(session, service.update_target(session, target_id, data))


@router.delete("/kindle-targets/{target_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_target(target_id: int, session: SessionDep) -> Response:
    service.delete_target(session, target_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/books/{book_id}/send", response_model=JobDetail, status_code=status.HTTP_202_ACCEPTED
)
def send_book(
    book_id: int, req: SendRequest, session: SessionDep, worker: WorkerDep, box: SecretBoxDep
) -> JobDetail:
    """Queue a ``send`` job; the copy, size check and SMTP delivery happen in the worker."""
    book = book_service.get(session, book_id)
    job = service.enqueue_send(
        session, worker, box, book, req.kindle_target_id, compress_if_needed=req.compress_if_needed
    )
    session.commit()
    worker.wake()
    return job_service.detail(session, job.id)


@router.get("/books/{book_id}/send-logs", response_model=SendLogPage)
def book_send_logs(
    book_id: int,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SendLogPage:
    book_service.get(session, book_id)
    return service.list_logs(session, book_id=book_id, limit=limit, offset=offset)


@router.get("/send-logs", response_model=SendLogPage)
def send_logs(
    session: SessionDep,
    kindle_target_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SendLogPage:
    return service.list_logs(session, kindle_target_id=kindle_target_id, limit=limit, offset=offset)
