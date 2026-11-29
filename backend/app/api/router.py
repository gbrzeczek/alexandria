from fastapi import APIRouter

from app.api import books, folders, jobs, kindle, libraries, settings

api_router = APIRouter(prefix="/api/v1")


@api_router.get("/health", tags=["health"])
def health() -> dict[str, str]:
    return {"status": "ok"}


api_router.include_router(libraries.router)
api_router.include_router(folders.router)
api_router.include_router(books.router)
api_router.include_router(kindle.router)
api_router.include_router(jobs.router)
api_router.include_router(settings.router)
