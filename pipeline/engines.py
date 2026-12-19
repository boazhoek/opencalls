"""Step 5 with the chosen engine, shared by run.py and the evaluation."""
from __future__ import annotations

from datetime import date

from . import ai


def is_pdf(res) -> bool:
    return "pdf" in (res.content_type or "").lower() or res.url.lower().endswith(".pdf")


def extract_calls(res, title: str, text: str, today: date, engine: str) -> list[dict]:
    """PDFs always use the builtin route (pypdf text + one Ollama question)."""
    if engine == "crawl4ai" and not is_pdf(res):
        from . import crawl
        return crawl.extract(res.body, res.url, title, today)[1]
    return ai.extract(res.url, title, text, today)


def read_items(res, title: str, text: str, today: date, engine: str, lessons: str = "") -> list[dict]:
    """Every item on the page, each with its kind. Crawl4AI only knows calls
    (it is for small local models); an online model reads the whole page."""
    from . import config
    if engine == "crawl4ai" and not is_pdf(res) and config.provider()[0] == "ollama":
        return [{**c, "kind": "opportunity"} for c in extract_calls(res, title, text, today, engine)]
    return ai.read_page(res.url, title, text, today, lessons)
