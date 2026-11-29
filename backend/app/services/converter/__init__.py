"""Converters that turn an original file into an EPUB (SPEC §3.3).

* ``calibre`` — ``ebook-convert`` for MOBI, AZW3, FB2, DOCX, RTF and TXT.
* ``pdf_structured`` — Mode A: text PDFs through the Text model, scanned pages through the
  Vision model.
* ``agentic`` — Mode B: the Text model writes an extraction script that runs in ``sandbox``.

Every converter writes into a job work directory only; the caller sanitizes the result
(``app.services.sanitizer``) and moves it into place as ``book.epub``.
"""

CALIBRE_FORMATS = ("mobi", "azw3", "fb2", "docx", "rtf", "txt")
