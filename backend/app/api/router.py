from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import text

from app.api import auth, books, clips, discover, folders, jobs, kindle, libraries, settings
from app.api.deps import SessionDep, SettingsDep, WorkerDep
from app.schemas import HealthOut

api_router = APIRouter(prefix="/api/v1")


@api_router.get("/health", tags=["health"], response_model=HealthOut)
def health(
    response: Response, session: SessionDep, app_settings: SettingsDep, worker: WorkerDep
) -> HealthOut:
    checks: dict[str, str] = {}
    try:
        session.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "error"

    checks["storage"] = (
        "ok" if app_settings.data_dir.is_dir() and app_settings.files_dir.is_dir() else "error"
    )
    checks["worker"] = "ok" if worker.is_healthy() else "error"

    ok = all(v == "ok" for v in checks.values())
    if not ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return HealthOut(status="ok" if ok else "degraded", checks=checks)


api_router.include_router(auth.public_router)

protected_router = APIRouter(dependencies=[Depends(auth.require_auth)])
protected_router.include_router(auth.protected_router)
protected_router.include_router(libraries.router)
protected_router.include_router(folders.router)
protected_router.include_router(books.router)
protected_router.include_router(kindle.router)
protected_router.include_router(jobs.router)
protected_router.include_router(settings.router)
protected_router.include_router(discover.router)
protected_router.include_router(clips.router)
api_router.include_router(protected_router)
