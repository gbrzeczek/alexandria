from fastapi import APIRouter

from app.api.deps import SecretBoxDep, SessionDep
from app.schemas import SettingsOut, SettingsPatch
from app.services import settings as service

router = APIRouter(tags=["settings"])


@router.get("/settings", response_model=SettingsOut)
def get_settings(session: SessionDep, box: SecretBoxDep) -> SettingsOut:
    return service.read(session, box)


@router.patch("/settings", response_model=SettingsOut)
def patch_settings(data: SettingsPatch, session: SessionDep, box: SecretBoxDep) -> SettingsOut:
    return service.update(session, box, data)
