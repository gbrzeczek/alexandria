from fastapi import APIRouter, Request

from app.api.deps import SecretBoxDep, SessionDep
from app.schemas import (
    AITestRequest,
    ConnectionTestOut,
    SettingsOut,
    SettingsPatch,
    SMTPTestRequest,
)
from app.services import settings as service

router = APIRouter(tags=["settings"])


@router.get("/settings", response_model=SettingsOut)
def get_settings(session: SessionDep, box: SecretBoxDep) -> SettingsOut:
    return service.read(session, box)


@router.patch("/settings", response_model=SettingsOut)
def patch_settings(data: SettingsPatch, session: SessionDep, box: SecretBoxDep) -> SettingsOut:
    return service.update(session, box, data)


@router.post("/settings/test-smtp", response_model=ConnectionTestOut)
def test_smtp(
    request: Request,
    session: SessionDep,
    box: SecretBoxDep,
    data: SMTPTestRequest | None = None,
) -> ConnectionTestOut:
    return service.test_smtp(session, box, data, request.app.state.send_handler.smtp_factory)


@router.post("/settings/test-ai", response_model=ConnectionTestOut)
def test_ai(
    data: AITestRequest,
    request: Request,
    session: SessionDep,
    box: SecretBoxDep,
) -> ConnectionTestOut:
    return service.test_ai(session, box, data, request.app.state.convert_handler.llm_factory)
