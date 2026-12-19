"""Step 4: turn a page (or PDF) into clean text."""
from __future__ import annotations

import html
import io
import re


def page_title(raw: str) -> str:
    m = re.search(r"(?is)<h1\b[^>]*>(.*?)</h1>", raw) or \
        re.search(r"(?is)<title\b[^>]*>(.*?)</title>", raw)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))).strip() if m else ""


def _fallback(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript|svg).*?</\1>", " ", raw)
    m = re.search(r"(?is)<(main|article)\b.*?</\1>", raw)
    raw = m.group(0) if m else re.sub(r"(?is)<(nav|header|footer)\b.*?</\1>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"(?s)<[^>]+>", " ", raw))).strip()


def html_to_text(raw: bytes) -> tuple[str, str]:
    """(title, text). Uses trafilatura when installed: it is built for
    keeping the main content and dropping menus, cookie bars and footers."""
    doc = raw.decode("utf-8", errors="replace")
    title = page_title(doc)
    try:
        import trafilatura
        text = trafilatura.extract(doc, include_comments=False,
                                   include_tables=True, favor_recall=True)
    except ImportError:
        text = None
    return title, (text or _fallback(doc))


def pdf_to_text(raw: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        return ""
    try:
        reader = PdfReader(io.BytesIO(raw))
        return "\n".join((p.extract_text() or "") for p in reader.pages[:15])
    except Exception:
        return ""


def to_text(raw: bytes, content_type: str, url: str) -> tuple[str, str]:
    if content_type.lower().startswith("text/plain"):
        text = raw.decode("utf-8", errors="replace").strip()
        return text.split("\n", 1)[0][:200], text
    if "pdf" in content_type.lower() or url.lower().endswith(".pdf"):
        return url.rsplit("/", 1)[-1], pdf_to_text(raw)
    return html_to_text(raw)
