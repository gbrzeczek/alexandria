from fastapi import APIRouter, Response, status

from app.api.deps import SessionDep
from app.schemas import FolderCreate, FolderOut, FolderUpdate
from app.services import folders as service
from app.services import libraries as library_service

router = APIRouter(tags=["folders"])


@router.get("/libraries/{library_id}/folders", response_model=list[FolderOut])
def list_folders(library_id: int, session: SessionDep) -> list[FolderOut]:
    library_service.get(session, library_id)
    return service.list_for_library(session, library_id)


@router.post(
    "/libraries/{library_id}/folders",
    response_model=FolderOut,
    status_code=status.HTTP_201_CREATED,
)
def create_folder(library_id: int, data: FolderCreate, session: SessionDep) -> FolderOut:
    library_service.get(session, library_id)
    return FolderOut.model_validate(service.create(session, library_id, data))


@router.patch("/folders/{folder_id}", response_model=FolderOut)
def update_folder(folder_id: int, data: FolderUpdate, session: SessionDep) -> FolderOut:
    return FolderOut.model_validate(service.update_folder(session, folder_id, data))


@router.delete("/folders/{folder_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_folder(folder_id: int, session: SessionDep) -> Response:
    service.delete(session, folder_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
