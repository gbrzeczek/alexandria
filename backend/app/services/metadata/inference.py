"""Optional Text-model pass: guess clean metadata from the filename and opening pages.

Runs only when a Text AI profile is configured and the operator has not turned it off. The model
sees the filename, what the file's own metadata says, and up to ~4,000 characters of the opening
text, and answers with one JSON object. Values it is unsure about come back as ``null``.
"""

import json
import re

from app.services.converter.llm import ChatClient, TokenBudget
from app.services.metadata.fields import Metadata, normalize

SYSTEM = (
    "You identify books. Given a file name, any metadata embedded in the file and the opening "
    "pages, reply with ONE JSON object and nothing else, with the keys: title, author, language "
    "(ISO 639-1, e.g. pl or en), isbn, series, series_index, published_year. Use the book's real "
    "title and the author's name in natural order (first name first), keeping Polish diacritics "
    "(ą ć ę ł ń ó ś ź ż). Do not include release tags, file formats or publisher names in the "
    "title. Use null for anything you cannot tell from the input; never guess an ISBN."
)


def _parse(text: str) -> dict[str, object]:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def infer(
    llm: ChatClient,
    budget: TokenBudget,
    *,
    filename: str,
    embedded: Metadata,
    opening: str,
) -> Metadata:
    user = (
        f"File name: {filename}\n"
        f"Embedded metadata: {json.dumps(embedded.to_dict(), ensure_ascii=False)}\n"
        f"Opening pages:\n{opening[:4000]}"
    )
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]
    result = llm.complete(messages, max_tokens=400, temperature=0.0)
    budget.add(result, estimate_from=user)
    data = _parse(result.text)

    def s(key: str) -> str | None:
        v = data.get(key)
        return str(v).strip() if isinstance(v, str | int | float) and str(v).strip() else None

    index = data.get("series_index")
    return normalize(
        Metadata(
            title=s("title"),
            author=s("author"),
            language=s("language"),
            isbn=s("isbn"),
            series=s("series"),
            series_index=float(index) if isinstance(index, int | float) else None,
            published_year=data.get("published_year")
            if isinstance(data.get("published_year"), int)
            else None,  # type: ignore[arg-type]
        )
    )
