"""Pluggable metadata providers. Add one by implementing ``Provider`` and listing it here."""

from app.services.metadata.providers.base import Candidate, Provider, Query
from app.services.metadata.providers.bn import BibliotekaNarodowa
from app.services.metadata.providers.google_books import GoogleBooks
from app.services.metadata.providers.open_library import OpenLibrary

PROVIDERS: dict[str, Provider] = {
    p.name: p for p in (BibliotekaNarodowa(), GoogleBooks(), OpenLibrary())
}
DEFAULT_ENABLED: dict[str, bool] = {
    "bn": True,
    "google_books": True,
    "open_library": True,
}

__all__ = ["DEFAULT_ENABLED", "PROVIDERS", "Candidate", "Provider", "Query"]
