"""Grow the test set (golden.csv) from your own reviews, so every change to
the AI can be measured on real pages instead of 11 examples.

- An approved call with a deadline becomes a "call" row: the AI should find
  it, with that deadline.
- A page whose suggestion you rejected as "not a call" (event, workshop,
  exhibition, ...), and that gave no approved call, becomes a "none" row: the
  AI should find nothing to apply for there.
The page text the program stored is put in eval_cache/, so the test needs no
website again (and gives the same text the program saw)."""
from __future__ import annotations

import csv
import hashlib
import json
import re
from datetime import date
from pathlib import Path

from . import config

COLUMNS = ["url", "expect", "title_contains", "deadline", "checked", "notes"]
NOT_A_CALL = ("event or workshop", "exhibition", "not an opportunity", "news", "result", "moved to",
              "paid work", "studio space", "not for artists")
STOP = {"open", "call", "oproep", "the", "for", "voor", "van", "een", "and", "en", "met",
        "with", "de", "het", "of", "in", "op", "to"}


def key_words(title: str) -> str:
    """One or two telling words from the title, to recognise the call."""
    words = [w for w in re.findall(r"[\w-]{4,}", title.lower()) if w not in STOP and not w.isdigit()]
    words.sort(key=len, reverse=True)
    return words[0] if words else ""


def _cache(folder: Path, url: str, text: str):
    folder.mkdir(parents=True, exist_ok=True)
    stem = folder / hashlib.sha1(url.encode()).hexdigest()[:16]
    stem.with_suffix(".body").write_bytes(text.encode("utf-8"))
    stem.with_suffix(".json").write_text(json.dumps({
        "url": url, "content_type": "text/plain; charset=utf-8",
        "fetched": date.today().isoformat(), "asked": url, "from": "review"}))


def from_reviews(con, golden_path: str | Path, cache: str | Path, limit: int = 40) -> dict:
    golden_path, cache = Path(golden_path), Path(cache)
    rows = []
    if golden_path.exists():
        with open(golden_path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
    known = {r["url"] for r in rows}
    added = {"call": 0, "none": 0}
    approved_pages = {r["link"] for r in con.execute("SELECT link FROM calls WHERE review='Approved'")}

    calls = con.execute(
        "SELECT c.title, c.link, c.deadline, p.page_text FROM calls c JOIN pages p ON p.url=c.link "
        "WHERE c.review='Approved' AND coalesce(c.deadline,'')!='' AND length(coalesce(p.page_text,''))>200 "
        "ORDER BY c.updated DESC").fetchall()
    for c in calls:
        if added["call"] >= limit or c["link"] in known or not key_words(c["title"]):
            continue
        rows.append({"url": c["link"], "expect": "call", "title_contains": key_words(c["title"]),
                     "deadline": c["deadline"], "checked": "review",
                     "notes": f"from your review {date.today().isoformat()}: {c['title'][:80]}"})
        _cache(cache, c["link"], c["page_text"])
        known.add(c["link"]); added["call"] += 1

    nones = con.execute(
        "SELECT c.title, c.link, c.reject_reason, p.page_text FROM calls c JOIN pages p ON p.url=c.link "
        "WHERE c.review='Rejected' AND length(coalesce(p.page_text,''))>200 ORDER BY c.updated DESC").fetchall()
    for c in nones:
        reason = (c["reject_reason"] or "").lower()
        if added["none"] >= limit or c["link"] in known or c["link"] in approved_pages:
            continue
        if not any(r in reason for r in NOT_A_CALL):
            continue
        rows.append({"url": c["link"], "expect": "none", "title_contains": "", "deadline": "",
                     "checked": "review", "notes": f"you rejected \"{c['title'][:60]}\": {reason}"})
        _cache(cache, c["link"], c["page_text"])
        known.add(c["link"]); added["none"] += 1

    with open(golden_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return {**added, "total": len(rows)}
