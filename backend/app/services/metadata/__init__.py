"""Metadata cleanup and enrichment (SPEC §3.4).

* :mod:`.embedded` reads what the file itself says (EPUB OPF, MOBI/AZW3 EXTH, FB2, PDF);
* :mod:`.filename` cleans noisy filenames, :mod:`.inference` optionally asks the Text model;
* :mod:`.providers` look the book up in Biblioteka Narodowa, Google Books and Open Library
  through :mod:`.http`, which caches, rate-limits and times out (Lubimyczytać is deliberately
  absent: its terms forbid automated access);
* :mod:`.writeback` embeds the result into ``book.epub``.

The ``enrich`` job that ties these together lives in :mod:`app.services.enrichment`.
"""
