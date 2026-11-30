from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status

from app.api.deps import SessionDep
from app.schemas import (
    DiscoverFetchRequest,
    DiscoverPage,
    DiscoverSourceCreate,
    DiscoverSourceOut,
    DiscoverSourcePatch,
    JobDetail,
)
from app.services import discover as service
from app.services import jobs as job_service
from app.services.discover import fetch, search
from app.services.worker import Worker

router = APIRouter(prefix="/discover", tags=["discover"])


def _lane(request: Request) -> Worker:
    return request.app.state.fetch_worker


@router.get("/sources", response_model=list[DiscoverSourceOut])
def list_sources(session: SessionDep) -> list[DiscoverSourceOut]:
    return service.list_sources(session)


@router.post("/sources", response_model=DiscoverSourceOut, status_code=status.HTTP_201_CREATED)
def add_source(
    req: DiscoverSourceCreate, session: SessionDep, request: Request
) -> DiscoverSourceOut:
    out = service.add_source(session, _lane(request), req)
    _lane(request).wake()
    return out


@router.delete("/sources/{name}", status_code=status.HTTP_204_NO_CONTENT)
def remove_source(name: str, session: SessionDep) -> Response:
    service.remove_source(session, name)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/sources/{name}", response_model=DiscoverSourceOut)
def update_source(
    name: str, patch: DiscoverSourcePatch, session: SessionDep, request: Request
) -> DiscoverSourceOut:
    out = service.update_source(session, _lane(request), name, patch)
    _lane(request).wake()
    return out


@router.post(
    "/sources/{name}/sync", response_model=DiscoverSourceOut, status_code=status.HTTP_202_ACCEPTED
)
def sync_source(name: str, session: SessionDep, request: Request) -> DiscoverSourceOut:
    out = service.sync_now(session, _lane(request), name)
    _lane(request).wake()
    return out


@router.get("/search", response_model=DiscoverPage)
def search_catalogues(
    session: SessionDep,
    q: Annotated[str, Query(max_length=300)] = "",
    library_id: int | None = None,
    source: Annotated[list[str] | None, Query()] = None,
    language: Annotated[str | None, Query(max_length=16)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DiscoverPage:
    return search.search(
        session,
        q,
        library_id=library_id,
        sources=source,
        language=language,
        limit=limit,
        offset=offset,
    )


@router.post("/fetch", response_model=JobDetail, status_code=status.HTTP_202_ACCEPTED)
def fetch_book(req: DiscoverFetchRequest, session: SessionDep, request: Request) -> JobDetail:
    job = fetch.enqueue_fetch(session, _lane(request), req)
    session.commit()
    _lane(request).wake()
    return job_service.detail(session, job.id)
