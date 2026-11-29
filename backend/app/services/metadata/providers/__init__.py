"""Pluggable metadata providers. Add one by implementing ``Provider`` and listing it here."""

from app.services.metadata.providers.base import Candidate, Provider, Query
from app.services.metadata.providers.bn import BibliotekaNarodowa
from app.services.metadata.providers.google_books import GoogleBooks
from app.services.metadata.providers.lubimyczytac import Lubimyczytac
from app.services.metadata.providers.open_library import OpenLibrary

PROVIDERS: dict[str, Provider] = {
    p.name: p for p in (BibliotekaNarodowa(), Lubimyczytac(), GoogleBooks(), OpenLibrary())
}
# Lubimyczytać's terms forbid automated access; the operator has to opt in (see its module).
DEFAULT_ENABLED: dict[str, bool] = {
    "bn": True,
    "lubimyczytac": False,
    "google_books": True,
    "open_library": True,
}

__all__ = ["DEFAULT_ENABLED", "PROVIDERS", "Candidate", "Provider", "Query"]
