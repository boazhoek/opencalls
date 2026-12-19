"""Find dates in page text, and check whether a deadline the AI gave really
appears on the page. A small model can invent a date; this catches it."""
from __future__ import annotations

import re
from datetime import date

MONTHS = {
    # Dutch
    "januari": 1, "februari": 2, "maart": 3, "april": 4, "mei": 5, "juni": 6,
    "juli": 7, "augustus": 8, "september": 9, "oktober": 10, "november": 11,
    "december": 12,
    "jan": 1, "feb": 2, "mrt": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "sept": 9, "okt": 10, "nov": 11, "dec": 12,
    # English
    "january": 1, "february": 2, "march": 3, "may": 5, "june": 6, "july": 7,
    "august": 8, "october": 10, "mar": 3, "oct": 10,
}
_M = "|".join(sorted(MONTHS, key=len, reverse=True))

# 1 juli 2027 / 1 July 2027 / 1st of July 2027 / 1 juli (no year)
DAY_MONTH = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th|e|ste|de)?\.?\s+(?:of\s+)?({_M})\.?(?:\s*,?\s*(\d{{4}}))?\b", re.I)
# July 1, 2027 / July 1st 2027
MONTH_DAY = re.compile(
    rf"\b({_M})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:\s*,?\s*(\d{{4}}))?\b", re.I)
# 01-07-2027 / 1/7/2027 / 1.7.2027  (Dutch order: day first)
NUMERIC = re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})\b")
ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")


def _make(y, m, d):
    try:
        return date(int(y), int(m), int(d))
    except (TypeError, ValueError):
        return None


def find(text: str) -> tuple[set[date], set[tuple[int, int]]]:
    """(full dates, (month, day) pairs written without a year)."""
    full, partial = set(), set()
    for d, mon, y in DAY_MONTH.findall(text):
        m = MONTHS[mon.lower()]
        if y:
            full.add(_make(y, m, d))
        elif 1 <= int(d) <= 31:
            partial.add((m, int(d)))
    for mon, d, y in MONTH_DAY.findall(text):
        m = MONTHS[mon.lower()]
        if y:
            full.add(_make(y, m, d))
        elif 1 <= int(d) <= 31:
            partial.add((m, int(d)))
    for d, m, y in NUMERIC.findall(text):
        full.add(_make(y, m, d))
    for y, m, d in ISO.findall(text):
        full.add(_make(y, m, d))
    full.discard(None)
    return full, partial


def on_page(deadline: date, text: str) -> str:
    """'exact'   the full date is on the page
       'no_year' day and month are there, the year is not (AI added a year)
       'missing' the date is not on the page at all"""
    if not text:
        return "missing"
    full, partial = find(text)
    if deadline in full:
        return "exact"
    if (deadline.month, deadline.day) in partial:
        return "no_year"
    return "missing"
