"""Fill a development database with demo books (fake files) spread over recent months.

    cd backend && uv run python -m scripts.seed_demo --count 260

Writes to ALEXANDRIA_DATA_DIR (default ./data). Never point this at a real library.
"""

import argparse
import io
import random
from datetime import UTC, datetime, timedelta

from app.core.config import get_settings
from app.core.db import Database
from app.core.migrate import upgrade_to_head
from app.models import Book
from app.schemas import FolderCreate, LibraryCreate
from app.services import books, folders, libraries, search
from app.services.storage import Storage

TITLES = [
    ("Lalka", "Bolesław Prus", 1890),
    ("Solaris", "Stanisław Lem", 1961),
    ("Bieguni", "Olga Tokarczuk", 2007),
    ("Ziemia obiecana", "Władysław Reymont", 1899),
    ("Przedwiośnie", "Stefan Żeromski", 1924),
    ("Pan Tadeusz", "Adam Mickiewicz", 1834),
    ("Ferdydurke", "Witold Gombrowicz", 1937),
    ("Cesarz", "Ryszard Kapuściński", 1978),
    ("Księgi Jakubowe", "Olga Tokarczuk", 2014),
    ("Zły", "Leopold Tyrmand", 1955),
    ("Dziennik", "Zofia Nałkowska", 1975),
    ("Sklepy cynamonowe", "Bruno Schulz", 1934),
    ("Cyberiada", "Stanisław Lem", 1965),
    ("Chłopi", "Władysław Reymont", 1904),
    ("Mistrz i Małgorzata", "Michaił Bułhakow", 1967),
    ("The Remains of the Day", "Kazuo Ishiguro", 1989),
    ("Middlemarch", "George Eliot", 1871),
    ("Stoner", "John Williams", 1965),
    ("Wiedźmin: Ostatnie życzenie", "Andrzej Sapkowski", 1993),
    ("Inny świat", "Gustaw Herling-Grudziński", 1951),
]
FORMATS = ["epub", "epub", "epub", "pdf", "mobi", "azw3", "fb2", "docx"]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=60)
    args = parser.parse_args()

    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    upgrade_to_head(settings.sqlalchemy_url)
    db = Database(settings.sqlalchemy_url)
    storage = Storage(settings.files_dir, settings.tmp_dir)
    rng = random.Random(7)
    now = datetime.now(UTC)

    with db.sessionmaker() as session:
        home = libraries.create(session, LibraryCreate(name="Domowa"))
        libraries.create(session, LibraryCreate(name="Praca"))
        klasyka = folders.create(session, home.id, FolderCreate(name="Klasyka"))
        fant = folders.create(session, home.id, FolderCreate(name="Fantastyka"))
        folders.create(session, home.id, FolderCreate(name="Lem", parent_id=fant.id))
        folders.create(session, home.id, FolderCreate(name="Reportaż"))
        for i in range(args.count):
            title, author, year = TITLES[i % len(TITLES)]
            suffix = f" — tom {i // len(TITLES) + 1}" if i >= len(TITLES) else ""
            fmt = rng.choice(FORMATS)
            name = f"{title}{suffix}.{fmt}".replace(" ", "_")
            res = books.ingest(
                session,
                storage,
                home.id,
                name,
                io.BytesIO(f"demo {i} {title}".encode() * 50),
                rng.choice([None, None, klasyka.id, fant.id]),
                settings.max_upload_bytes,
            )
            assert res.book is not None
            book = session.get(Book, res.book.id)
            assert book is not None
            book.title = f"{title}{suffix}"
            book.author = author
            book.published_year = year
            book.language = "en" if title[0:4] in {"The ", "Midd", "Ston"} else "pl"
            book.is_favorite = rng.random() < 0.12
            # Spread over today, this week and the last few months.
            age = 0 if i < 4 else rng.choice([1, 2, 3]) if i < 9 else rng.randint(4, 150)
            book.created_at = now - timedelta(days=age, minutes=rng.randint(0, 600))
            session.flush()
            search.index_books(session, [book.id])
        session.commit()
    print(f"Seeded {args.count} books into {settings.data_dir}")


if __name__ == "__main__":
    main()
