"""Authentication endpoints (SPEC §3.8, §5)."""

from fastapi import APIRouter, HTTPException, Request, Response, status

from app.api.deps import SecretBoxDep, SessionDep, SettingsDep
from app.schemas import AuthLoginRequest, AuthSettingsUpdate, AuthSetupRequest, AuthStatusOut
from app.services import auth as service
from app.services.errors import Unauthorized

public_router = APIRouter(prefix="/auth", tags=["auth"])
protected_router = APIRouter(prefix="/auth", tags=["auth"])


def _is_https(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "")
    return request.url.scheme == "https" or proto.split(",")[0].strip().lower() == "https"


def _set_cookie(response: Response, request: Request, token: str, ttl_days: int) -> None:
    response.set_cookie(
        key=service.COOKIE_NAME,
        value=token,
        max_age=max(60, ttl_days * 86400),
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
        path="/",
    )


def _clear_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=service.COOKIE_NAME,
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
        path="/",
    )


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def require_auth(
    request: Request, session: SessionDep, box: SecretBoxDep, settings: SettingsDep
) -> None:
    token = request.cookies.get(service.COOKIE_NAME)
    st = service.status(session, box, settings, token)
    if st.enabled and not st.authenticated:
        raise Unauthorized("Sign in to continue")


@public_router.get("/status", response_model=AuthStatusOut)
def get_status(
    request: Request, session: SessionDep, box: SecretBoxDep, settings: SettingsDep
) -> AuthStatusOut:
    token = request.cookies.get(service.COOKIE_NAME)
    return service.status(session, box, settings, token)


@public_router.post("/setup", response_model=AuthStatusOut)
def setup(
    data: AuthSetupRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    box: SecretBoxDep,
    settings: SettingsDep,
) -> AuthStatusOut:
    st, token = service.setup(session, box, settings, data.mode, data.password)
    if token:
        _set_cookie(response, request, token, settings.session_ttl_days)
    return st


@public_router.post("/login", response_model=AuthStatusOut)
def login(
    data: AuthLoginRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    box: SecretBoxDep,
    settings: SettingsDep,
) -> AuthStatusOut:
    limiter: service.LoginRateLimiter = request.app.state.login_limiter
    ip = _client_ip(request)
    retry_after = limiter.retry_after(ip)
    if retry_after is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed sign-in attempts. Try again in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )
    try:
        st, token = service.login(session, box, settings, data.password)
    except Unauthorized:
        limiter.record_failure(ip)
        raise
    limiter.reset(ip)
    _set_cookie(response, request, token, settings.session_ttl_days)
    return st


@public_router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response) -> Response:
    _clear_cookie(response, request)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@protected_router.get("/me", response_model=AuthStatusOut)
def me(
    request: Request, session: SessionDep, box: SecretBoxDep, settings: SettingsDep
) -> AuthStatusOut:
    token = request.cookies.get(service.COOKIE_NAME)
    return service.status(session, box, settings, token)


@protected_router.patch("/settings", response_model=AuthStatusOut)
def update_auth_settings(
    data: AuthSettingsUpdate,
    request: Request,
    response: Response,
    session: SessionDep,
    box: SecretBoxDep,
    settings: SettingsDep,
) -> AuthStatusOut:
    st, token, clear = service.update_settings(
        session,
        box,
        settings,
        mode=data.mode,
        current_password=data.current_password,
        new_password=data.new_password,
    )
    if clear:
        _clear_cookie(response, request)
    elif token:
        _set_cookie(response, request, token, settings.session_ttl_days)
    return st
