from fastapi import APIRouter, Response, status

from app.api.deps import SessionDep, StorageDep
from app.schemas import LibraryCreate, LibraryOut, LibraryUpdate
from app.services import libraries as service

router = APIRouter(prefix="/libraries", tags=["libraries"])


@router.get("", response_model=list[LibraryOut])
def list_libraries(session: SessionDep) -> list[LibraryOut]:
    return service.list_all(session)


@router.post("", response_model=LibraryOut, status_code=status.HTTP_201_CREATED)
def create_library(data: LibraryCreate, session: SessionDep) -> LibraryOut:
    return service.to_out(session, service.create(session, data))


@router.patch("/{library_id}", response_model=LibraryOut)
def update_library(library_id: int, data: LibraryUpdate, session: SessionDep) -> LibraryOut:
    return service.to_out(session, service.update(session, library_id, data))


@router.delete("/{library_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_library(library_id: int, session: SessionDep, storage: StorageDep) -> Response:
    service.delete(session, storage, library_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
