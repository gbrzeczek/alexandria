from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.text import slugify
from app.models import Book, KindleTarget, Library
from app.schemas import LibraryCreate, LibraryOut, LibraryUpdate
from app.services import books as book_service
from app.services.errors import NotFound
from app.services.storage import Storage


def _unique_slug(session: Session, name: str, exclude_id: int | None = None) -> str:
    base = slugify(name)
    slug, n = base, 2
    while True:
        q = select(Library.id).where(Library.slug == slug)
        if exclude_id is not None:
            q = q.where(Library.id != exclude_id)
        if session.scalar(q) is None:
            return slug
        slug, n = f"{base}-{n}", n + 1


def get(session: Session, library_id: int) -> Library:
    lib = session.get(Library, library_id)
    if lib is None:
        raise NotFound("Library not found")
    return lib


def to_out(session: Session, lib: Library) -> LibraryOut:
    count = (
        session.scalar(
            select(func.count(Book.id)).where(Book.library_id == lib.id, Book.deleted_at.is_(None))
        )
        or 0
    )
    trash = (
        session.scalar(
            select(func.count(Book.id)).where(
                Book.library_id == lib.id, Book.deleted_at.is_not(None)
            )
        )
        or 0
    )
    return LibraryOut.model_validate(lib).model_copy(
        update={"book_count": count, "trash_count": trash}
    )


def list_all(session: Session) -> list[LibraryOut]:
    counts = dict(
        session.execute(
            select(Book.library_id, func.count(Book.id))
            .where(Book.deleted_at.is_(None))
            .group_by(Book.library_id)
        ).all()
    )
    trashes = dict(
        session.execute(
            select(Book.library_id, func.count(Book.id))
            .where(Book.deleted_at.is_not(None))
            .group_by(Book.library_id)
        ).all()
    )
    libs = session.scalars(select(Library).order_by(Library.created_at, Library.id)).all()
    return [
        LibraryOut.model_validate(lib).model_copy(
            update={"book_count": counts.get(lib.id, 0), "trash_count": trashes.get(lib.id, 0)}
        )
        for lib in libs
    ]


def create(session: Session, data: LibraryCreate) -> Library:
    lib = Library(name=data.name, slug=_unique_slug(session, data.name))
    session.add(lib)
    session.commit()
    return lib


def update(session: Session, library_id: int, data: LibraryUpdate) -> Library:
    lib = get(session, library_id)
    fields = data.model_dump(exclude_unset=True)
    if fields.get("name"):
        name = fields["name"].strip()
        lib.name = name
        lib.slug = _unique_slug(session, name, exclude_id=lib.id)
    if "default_kindle_target_id" in fields:
        target_id = fields["default_kindle_target_id"]
        if target_id is not None and session.get(KindleTarget, target_id) is None:
            raise NotFound("Kindle not found")
        lib.default_kindle_target_id = target_id
    session.commit()
    return lib


def delete(session: Session, storage: Storage, library_id: int) -> None:
    lib = get(session, library_id)
    ids = list(session.scalars(select(Book.id).where(Book.library_id == lib.id)))
    book_service.delete_books(session, storage, ids)
    session.delete(lib)
    session.commit()
