from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.crypto import SecretBox
from app.services.storage import Storage
from app.services.worker import Lanes, Worker


def get_session(request: Request) -> Iterator[Session]:
    yield from request.app.state.db.session()


def get_storage(request: Request) -> Storage:
    return request.app.state.storage


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_worker(request: Request) -> Worker:
    return request.app.state.worker


def get_lanes(request: Request) -> Lanes:
    return request.app.state.lanes


def get_secret_box(request: Request) -> SecretBox:
    return request.app.state.secret_box


SessionDep = Annotated[Session, Depends(get_session)]
StorageDep = Annotated[Storage, Depends(get_storage)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
WorkerDep = Annotated[Worker, Depends(get_worker)]
LanesDep = Annotated[Lanes, Depends(get_lanes)]
SecretBoxDep = Annotated[SecretBox, Depends(get_secret_box)]
