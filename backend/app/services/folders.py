"""Nested virtual folders (``parent_id`` self-reference), scoped per library."""

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import Book, Folder
from app.schemas import FolderCreate, FolderOut, FolderUpdate
from app.services.errors import Conflict, Invalid, NotFound


def get(session: Session, folder_id: int) -> Folder:
    folder = session.get(Folder, folder_id)
    if folder is None:
        raise NotFound("Folder not found")
    return folder


def get_in_library(session: Session, library_id: int, folder_id: int | None) -> Folder | None:
    """Return the folder, or ``None`` for the library root; reject folders from other libraries."""
    if folder_id is None:
        return None
    folder = session.get(Folder, folder_id)
    if folder is None or folder.library_id != library_id:
        raise Invalid("Folder does not belong to this library")
    return folder


def list_for_library(session: Session, library_id: int) -> list[FolderOut]:
    counts = dict(
        session.execute(
            select(Book.folder_id, func.count(Book.id))
            .where(
                Book.library_id == library_id,
                Book.folder_id.is_not(None),
                Book.deleted_at.is_(None),
            )
            .group_by(Book.folder_id)
        ).all()
    )
    folders = session.scalars(
        select(Folder).where(Folder.library_id == library_id).order_by(Folder.name.collate("PL"))
    ).all()
    return [
        FolderOut.model_validate(f).model_copy(update={"book_count": counts.get(f.id, 0)})
        for f in folders
    ]


def subtree_ids(session: Session, folder_id: int) -> list[int]:
    """``folder_id`` plus all of its descendants."""
    tree = select(Folder.id).where(Folder.id == folder_id).cte("tree", recursive=True)
    tree = tree.union_all(select(Folder.id).join(tree, Folder.parent_id == tree.c.id))
    return list(session.scalars(select(tree.c.id)))


def path(session: Session, folder_id: int | None) -> list[Folder]:
    """Ancestors from the root down to (and including) ``folder_id``."""
    out: list[Folder] = []
    seen: set[int] = set()
    while folder_id is not None and folder_id not in seen:
        seen.add(folder_id)
        folder = session.get(Folder, folder_id)
        if folder is None:
            break
        out.append(folder)
        folder_id = folder.parent_id
    return list(reversed(out))


def _check_name_free(
    session: Session, library_id: int, parent_id: int | None, name: str, exclude: int | None = None
) -> None:
    parent_clause = (
        Folder.parent_id.is_(None) if parent_id is None else Folder.parent_id == parent_id
    )
    q = select(Folder.id).where(Folder.library_id == library_id, parent_clause, Folder.name == name)
    if exclude is not None:
        q = q.where(Folder.id != exclude)
    if session.scalar(q) is not None:
        raise Conflict(f'A folder named "{name}" already exists here')


def create(session: Session, library_id: int, data: FolderCreate) -> Folder:
    name = data.name.strip()
    if not name:
        raise Invalid("Folder name must not be blank")
    get_in_library(session, library_id, data.parent_id)
    _check_name_free(session, library_id, data.parent_id, name)
    folder = Folder(library_id=library_id, parent_id=data.parent_id, name=name)
    session.add(folder)
    session.commit()
    return folder


def update_folder(session: Session, folder_id: int, data: FolderUpdate) -> Folder:
    folder = get(session, folder_id)
    fields = data.model_dump(exclude_unset=True)
    name = (fields.get("name") or folder.name).strip()
    parent_id = fields.get("parent_id", folder.parent_id)
    if parent_id is not None:
        get_in_library(session, folder.library_id, parent_id)
        if parent_id in subtree_ids(session, folder.id):
            raise Invalid("A folder cannot be moved into itself or one of its subfolders")
    _check_name_free(session, folder.library_id, parent_id, name, exclude=folder.id)
    folder.name = name
    folder.parent_id = parent_id
    session.commit()
    return folder


def delete(session: Session, folder_id: int) -> None:
    """Delete a folder and its subfolders. Books inside move up to the deleted folder's parent."""
    folder = get(session, folder_id)
    ids = subtree_ids(session, folder.id)
    session.execute(update(Book).where(Book.folder_id.in_(ids)).values(folder_id=folder.parent_id))
    session.delete(folder)  # children go via ON DELETE CASCADE
    session.commit()
