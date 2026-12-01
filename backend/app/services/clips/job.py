"""The ``clip`` job: download a web page and add its article to a library as an EPUB."""

import json
import re
from datetime import date

from sqlalchemy import update

from app.core.config import Settings
from app.core.crypto import SecretBox
from app.core.db import Database
from app.models import Book, Job, Library
from app.schemas import EnrichRequest, JobStatus
from app.services import books as book_service
from app.services import covers
from app.services import folders as folder_service
from app.services import settings as settings_service
from app.services.converter.llm import LLMFactory, TokenBudget
from app.services.errors import Invalid, NotFound
from app.services.job_base import JobContext, JobError
from app.services.metadata.fields import Metadata, apply_auto, join_authors, parse_year
from app.services.metadata.http import FetchError, PoliteClient
from app.services.sanitizer import SanitizeError, guess_language, sanitize_epub
from app.services.storage import Storage
from app.services.worker import Worker

from . import ai_select, assemble, blocks, cover, epub, images, page
from .urls import host_label, normalize_url

CLIP = "clip"
MIN_TEXT = 300
_UNSAFE = re.compile(r'[\x00-\x1f/\\:*?"<>|]+')


def file_name(site: str | None, title: str) -> str:
    stem = f"{site} - {title}" if site else title
    stem = re.sub(r"\s+", " ", _UNSAFE.sub(" ", stem)).strip(" .")[:180] or "clip"
    return f"{stem}.epub"


class ClipHandler:
    def __init__(
        self,
        db: Database,
        storage: Storage,
        settings: Settings,
        http: PoliteClient,
        main_worker: Worker,
        box: SecretBox,
        llm_factory: LLMFactory,
    ) -> None:
        self.db = db
        self.storage = storage
        self.settings = settings
        self.http = http
        self.box = box
        self.llm_factory = llm_factory
        # Conversion and metadata jobs of the new book run in the main lane.
        self.main_worker = main_worker

    def on_enqueue(self, session: object, job: Job) -> None:
        pass

    def finalize(self, session: object, job: Job, status: JobStatus) -> None:
        pass

    def _set_payload(self, ctx: JobContext, **values: object) -> None:
        ctx.payload.update(values)
        with self.db.sessionmaker() as s:
            s.execute(
                update(Job)
                .where(Job.id == ctx.job_id)
                .values(payload_json=json.dumps(ctx.payload, ensure_ascii=False))
            )
            s.commit()

    def run(self, ctx: JobContext) -> None:
        p = ctx.payload
        url = str(p["url"]).split("#", 1)[0]  # the fragment never reaches the server
        library_id = int(p["library_id"])  # type: ignore[arg-type]
        again = bool(p.get("again"))

        ctx.progress(0.05, "Downloading the page")
        ctx.log("download", url)
        fetched = page.download(
            self.http,
            url,
            ctx.work_dir / "page.html",
            max_bytes=self.settings.clip_max_page_mb * 1024 * 1024,
            check=ctx.check,
        )
        if fetched.url != url:
            ctx.log("download", f"Redirected to {fetched.url}")

        ctx.check()
        ctx.progress(0.15, "Reading the page")
        doc = page.parse(fetched.html)
        meta = page.read_meta(doc, fetched.url)
        base = page.base_url(doc, fetched.url)
        ref_url = normalize_url(meta.canonical or fetched.url)
        title = meta.title or host_label(fetched.url)
        self._set_payload(ctx, title=title, site=meta.site_name)

        if not again:
            existing = self._existing(library_id, ref_url)
            if existing is not None:
                ctx.log("library", "Already in this library")
                self._result(ctx, status="skipped", existing_book_id=existing, url=ref_url)
                return

        body = page.clean(doc, fetched.url)
        found = blocks.segment(body)
        blocks.mark_candidate(body, found)
        ctx.log(
            "article",
            f"{len(found)} blocks on the page, {sum(b.candidate for b in found)} kept by "
            f"readability ({blocks.kept_text(found):,} characters)",
        )
        ctx.check()
        chosen = self._ai_select(ctx, found, meta, title, fetched.url)
        selected_by = "readability"
        if chosen is not None:
            selected_by = "ai"
            for b in found:
                b.candidate = b.id in chosen.keep
        kept = [b for b in found if b.candidate]
        # The page's own metadata first; the model only fills what the page left out.
        ai_meta = Metadata()
        if chosen is not None:
            if not meta.title and chosen.title:
                title = meta.title = ai_meta.title = chosen.title
                self._set_payload(ctx, title=title)
            if not meta.authors and chosen.authors:
                meta.authors = chosen.authors
                ai_meta.author = join_authors(chosen.authors)
            if not meta.published and chosen.published:
                meta.published = chosen.published
                ai_meta.published_year = parse_year(chosen.published[:4])
            if not meta.language and chosen.language:
                meta.language = ai_meta.language = chosen.language
        article = assemble.build(found, base=base, page_url=fetched.url, title=meta.title)
        if assemble.text_length(article) < MIN_TEXT:
            raise JobError(
                "Couldn't find an article on this page. It may need JavaScript, or a login, "
                "to show its text."
            )

        ctx.check()
        files: dict[str, images.ImageFile | str] = {}
        if article.image_urls:
            n = len(dict.fromkeys(article.image_urls))
            ctx.progress(0.3, f"Downloading {n} image{'s' if n != 1 else ''}")
            files = images.fetch_all(
                self.http,
                article.image_urls,
                page_url=fetched.url,
                limits=images.Limits(
                    self.settings.clip_max_images, self.settings.clip_max_image_total_mb * 2**20
                ),
                log=lambda m: ctx.log("images", m),
                check=ctx.check,
                progress=lambda i, total: ctx.progress(
                    0.3 + 0.4 * i / max(total, 1), f"Downloading images ({i + 1} of {total})"
                ),
            )
        placed = assemble.place_images(article, files, "images/")
        used = {img.get("src", "").rsplit("/", 1)[-1] for img in article.root.iter("img")}
        image_files = [f for f in files.values() if isinstance(f, images.ImageFile)]
        image_files = [f for f in image_files if f.name in used]
        failed = sum(1 for v in files.values() if isinstance(v, str) and v)
        if files:
            ctx.log("images", f"{placed} placed, {failed} failed")

        ctx.check()
        ctx.progress(0.75, "Building the EPUB")
        language = meta.language or guess_language(article.root.text_content()[:20_000])
        authors = [a for a in (meta.authors or []) if a][:10]
        info = epub.ClipInfo(
            title=title,
            authors=authors,
            site=meta.site_name,
            published=meta.published,
            language=language or "en",
            description=meta.description,
            url=meta.canonical or fetched.url,
            clipped_on=date.today(),
            images=image_files,
        )
        raw = epub.build(ctx.work_dir / "raw.epub", article, info)
        clean = ctx.work_dir / "clip.epub"
        try:
            sanitize_epub(
                raw,
                clean,
                title=title,
                author=", ".join(authors) or None,
                language=info.language,
                log=lambda m: ctx.log("sanitize", m),
            )
        except SanitizeError as exc:
            raise JobError(f"The EPUB could not be built: {exc}") from exc

        ctx.check()
        ctx.progress(0.85, "Making the cover")
        picked = None
        if chosen is not None and chosen.lead_image is not None:
            picked = self._block_image(found[chosen.lead_image], base, files)
        new_cover, cover_source = self._cover(
            ctx, meta.lead_image, picked, image_files, title, meta
        )

        ctx.progress(0.9, "Adding to the library")
        with clean.open("rb") as f:
            staged = self.storage.stage(f, self.settings.max_upload_bytes)
        seed_meta = Metadata(
            title=None if ai_meta.title else title,
            author=None if ai_meta.author else join_authors(authors),
            language=None if ai_meta.language else info.language,
            published_year=(
                parse_year(meta.published[:4])
                if meta.published and not ai_meta.published_year
                else None
            ),
            publisher=meta.site_name,
            description=meta.description,
        )
        folder_id = p.get("folder_id")
        enrich = (
            EnrichRequest(lookup=False, auto_apply=True) if self.settings.enrich_on_upload else None
        )
        with self.db.sessionmaker() as s:
            if s.get(Library, library_id) is None:
                self.storage.discard(staged)
                raise JobError("The library was deleted")
            try:
                folder_service.get_in_library(s, library_id, folder_id)  # type: ignore[arg-type]
            except (NotFound, Invalid):  # the folder was deleted meanwhile
                folder_id = None
            result = book_service.ingest_staged(
                s,
                self.storage,
                library_id,
                file_name(meta.site_name, title),
                staged,
                folder_id,  # type: ignore[arg-type]
                self.main_worker,
                enrich,
                book_service.Seed(seed_meta, "provider:web", f"web:{ref_url}"),
            )
            if result.status == "rejected":
                raise JobError(result.reason or "The clip could not be added")
            book_id = result.book.id if result.book else result.existing_book_id
            book = s.get(Book, book_id)
            if book is not None and result.status == "added":
                # What only the model knew ranks as ``ai``, below anything the page declared.
                if not seed_meta.language and not ai_meta.language:
                    ai_meta.language = info.language  # detected from the text
                if not seed_meta.title and not ai_meta.title:
                    ai_meta.title = title
                apply_auto(book, ai_meta, "ai")
            if (
                book is not None
                and result.status == "added"
                and new_cover is not None
                and covers.can_replace(book.asset, cover_source)
            ):
                covers.install(self.storage, book.asset, new_cover, cover_source)
            if book is not None:
                s.execute(
                    update(Job)
                    .where(Job.id == ctx.job_id)
                    .values(book_id=book.id, asset_id=book.asset_id)
                )
            s.commit()
        self.main_worker.wake()
        self._result(
            ctx,
            status=result.status,
            book_id=book_id,
            existing_book_id=result.existing_book_id,
            url=ref_url,
            title=title,
            selected_by=selected_by,
            tokens=chosen.tokens if chosen is not None else 0,
            blocks_total=len(found),
            blocks_kept=len(kept),
            images_kept=placed,
            images_failed=failed,
        )
        ctx.log("library", f"Added as book #{book_id}")

    def _ai_select(
        self,
        ctx: JobContext,
        found: list[blocks.Block],
        meta: page.PageMeta,
        title: str,
        url: str,
    ) -> ai_select.Selection | None:
        """The model's choice of blocks, or ``None`` to keep readability's (logged why)."""
        with self.db.sessionmaker() as s:
            prefs = settings_service.clips_settings(s)
            profile = settings_service.ai_profile(s, self.box, "text") if prefs.ai_select else None
        if not prefs.ai_select:
            return None
        if profile is None:
            ctx.log("ai", "No Text AI profile; readability chose the article")
            return None
        ctx.progress(0.2, "Choosing the article (AI)")
        try:
            chosen = ai_select.choose(
                self.llm_factory(profile),
                TokenBudget(self.settings.clip_ai_max_tokens),
                found,
                title=meta.title or title,
                site=meta.site_name,
                url=url,
                max_input_tokens=self.settings.clip_ai_max_input_tokens,
                log=lambda m: ctx.log("ai", m),
            )
        except ai_select.Unusable as exc:
            ctx.log("ai", f"Not using the AI's choice ({exc}); readability chose the article")
            return None
        ctx.log("ai", f"The AI kept {len(chosen.keep)} blocks ({chosen.tokens:,} tokens)")
        return chosen

    @staticmethod
    def _block_image(
        block: blocks.Block, base: str, files: dict[str, images.ImageFile | str]
    ) -> images.ImageFile | None:
        """The downloaded image in ``block``, the one the model picked as the lead image."""
        for img in block.el.iter("img"):
            got = files.get(images.best_url(img, base) or "")
            if isinstance(got, images.ImageFile):
                return got
        return None

    def _existing(self, library_id: int, ref_url: str) -> int | None:
        from . import existing_book

        with self.db.sessionmaker() as s:
            return existing_book(s, library_id, ref_url)

    def _result(self, ctx: JobContext, **result: object) -> None:
        with self.db.sessionmaker() as s:
            s.execute(
                update(Job).where(Job.id == ctx.job_id).values(result_json=json.dumps(result))
            )
            s.commit()

    def _cover(
        self,
        ctx: JobContext,
        lead: str | None,
        picked: images.ImageFile | None,
        files: list[images.ImageFile],
        title: str,
        meta: page.PageMeta,
    ) -> tuple[covers.NormalizedCover | None, str]:
        """The page's lead image, else the one the AI picked, else the first wide one."""
        picture: bytes | None = None
        if lead and lead.startswith(("http://", "https://")):
            try:
                picture = self.http.get_image(
                    lead, headers={"Referer": meta.canonical or lead}, provider="web", interval=1.0
                )
            except FetchError as exc:
                ctx.log("cover", f"No lead image: {exc}")
        if picture is None and picked is not None:
            picture = picked.data
        if picture is None:
            wide = [f for f in files if f.width >= 600]
            picture = wide[0].data if wide else None
        try:
            made = cover.render(title, meta.site_name, picture)
        except covers.CoverError as exc:
            ctx.log("cover", f"No cover: {exc}")
            return None, "generated"
        return made, "provider:web" if picture else "generated"
