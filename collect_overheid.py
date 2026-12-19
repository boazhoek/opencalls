#!/usr/bin/env python3
"""
Collect culture subsidy schemes and application rounds for Gelderland
from the Dutch government's official open-data API (KOOP SRU 2.0,
collection "officielepublicaties").

What it does
  1. Asks the API for new publications by Gelderland municipalities and the
     province whose title mentions culture, art or makers.
  2. Opens each new publication and looks for application dates
     ("aanvragen ... tot en met 15 december 2027", "vóór 15 maart 2026").
  3. Writes the results to new_calls.csv, in the same columns as the
     "Calls" tab of the data-pool spreadsheet, with status "Review".
  4. Remembers what it has seen in seen.json, so the next run only shows
     new publications.

Only uses the Python standard library. Run:  python3 collect_overheid.py
Options:  --since 2026-01-01   --out new_calls.csv   --dry-run
"""

import argparse
import csv
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

# --------------------------------------------------------------------------
# Settings you will want to edit
# --------------------------------------------------------------------------

CONTACT = os.environ.get("CONTACT") or "your-email@example.com"   # or set CONTACT
DATA = Path(__file__).resolve().parent / "data"
USER_AGENT = f"OpenCallsGelderland/0.1 (+mailto:{CONTACT})".encode("ascii", "ignore").decode()
DELAY_SECONDS = 2.0                  # pause between requests: be polite

SRU_URL = "https://repository.overheid.nl/sru"

# Who publishes. dt.creator holds the organisation's name.
CREATORS = [
    "Gelderland",      # the province
    "Arnhem", "Nijmegen", "Apeldoorn", "Ede", "Zutphen", "Doetinchem",
    "Wageningen", "Tiel", "Harderwijk", "Renkum", "Rheden", "Lingewaard",
]

# Words that must appear in the title (any of them).
TITLE_WORDS = ["cultuur", "culturele", "cultureel", "kunst", "kunsten",
               "makers", "maker", "broedplaats", "broedplaatsen", "kunstenaar"]

# --------------------------------------------------------------------------

DUTCH_MONTHS = {
    "januari": 1, "februari": 2, "maart": 3, "april": 4, "mei": 5, "juni": 6,
    "juli": 7, "augustus": 8, "september": 9, "oktober": 10,
    "november": 11, "december": 12,
}
DATE_RE = re.compile(
    r"\b(\d{1,2})\s+(" + "|".join(DUTCH_MONTHS) + r")\s+(\d{4})\b", re.I)
NUMERIC_DATE_RE = re.compile(r"\b(\d{1,2})-(\d{1,2})-(\d{4})\b")

# Sentences about applying contain one of these.
APPLY_WORDS = re.compile(
    r"aanvra|ingediend|indien|openstelling|aanvraagronde|aanvraagperiode",
    re.I)
# Words that put a date at the end of a window.
CLOSE_WORDS = re.compile(r"tot en met|t/m|vóór|voor|uiterlijk|tot\b", re.I)
OPEN_WORDS = re.compile(r"vanaf|van\b|opengesteld", re.I)


# ---------------------------- the API -------------------------------------

def build_query(creator: str, since: date) -> str:
    words = " ".join(TITLE_WORDS)
    return (
        "c.product-area==officielepublicaties"
        f' AND dt.creator="{creator}"'
        f" AND dt.available>={since.isoformat()}"
        f' AND dt.title any "{words}"'
    )


def http_get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def search(creator: str, since: date, page_size: int = 100) -> list[dict]:
    """All records for one creator, following pages."""
    records, start = [], 1
    while True:
        params = {
            "query": build_query(creator, since),
            "startRecord": start,
            "maximumRecords": page_size,
            "sortBy": "dt.available /sort.descending",
        }
        url = SRU_URL + "?" + urllib.parse.urlencode(params)
        xml_bytes = http_get(url)
        time.sleep(DELAY_SECONDS)
        page, total = parse_sru(xml_bytes)
        records.extend(page)
        start += page_size
        if not page or start > total:
            return records


# ---------------------------- parsing -------------------------------------

def _local(tag: str) -> str:
    """'{namespace}title' -> 'title'. Parsing by local name keeps the
    script working whatever prefixes or namespace URIs the API uses."""
    return tag.rsplit("}", 1)[-1]


def _first_text(elem, name: str) -> str:
    for e in elem.iter():
        if _local(e.tag) == name and (e.text or "").strip():
            return e.text.strip()
    return ""


def parse_sru(xml_bytes: bytes) -> tuple[list[dict], int]:
    root = ET.fromstring(xml_bytes)
    total = int(_first_text(root, "numberOfRecords") or 0)
    out = []
    for rec in root.iter():
        if _local(rec.tag) != "record":
            continue
        item_urls = {}
        for e in rec.iter():
            if _local(e.tag) == "itemUrl" and e.text:
                fmt = e.attrib.get("manifestation", "").lower()
                item_urls[fmt] = e.text.strip()
        # The manual spells it "prefferedUrl"; accept both spellings.
        preferred = (_first_text(rec, "preferredUrl")
                     or _first_text(rec, "prefferedUrl"))
        out.append({
            "identifier": _first_text(rec, "identifier"),
            "title": _first_text(rec, "title"),
            "creator": _first_text(rec, "creator"),
            "type": _first_text(rec, "type"),
            "available": _first_text(rec, "available")
                         or _first_text(rec, "date"),
            "url": preferred or item_urls.get("html") or item_urls.get("pdf", ""),
            "html_url": item_urls.get("html") or item_urls.get("xml", ""),
        })
    return out, total


def html_to_text(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace")
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------- dates ---------------------------------------

def find_dates(sentence: str) -> list[tuple[int, date]]:
    """Every date in a sentence with its position."""
    found = []
    for m in DATE_RE.finditer(sentence):
        d, mon, y = int(m[1]), DUTCH_MONTHS[m[2].lower()], int(m[3])
        try:
            found.append((m.start(), date(y, mon, d)))
        except ValueError:
            pass
    for m in NUMERIC_DATE_RE.finditer(sentence):
        try:
            found.append((m.start(), date(int(m[3]), int(m[2]), int(m[1]))))
        except ValueError:
            pass
    return sorted(found)


def extract_window(text: str) -> dict:
    """Look for the application window in the publication text.

    Returns opens / closes (dates or None) and the sentence they came from,
    so a person can check it. Never trusted blindly: status stays 'Review'.
    """
    sentences = re.split(r"(?<=[.;:])\s+", text)
    best = {"opens": None, "closes": None, "evidence": ""}
    for s in sentences:
        if not APPLY_WORDS.search(s):
            continue
        dates = find_dates(s)
        if not dates:
            continue
        opens = closes = None
        for pos, d in dates:
            before = s[max(0, pos - 40):pos]
            if CLOSE_WORDS.search(before):
                closes = d
            elif OPEN_WORDS.search(before):
                opens = d
        # "1 maart 2026 – 15 december 2027": two dates joined by a dash
        if len(dates) >= 2 and not closes:
            span = s[dates[0][0]:dates[-1][0]]
            if re.search(r"[–\-]|\btot\b", span):
                opens, closes = dates[0][1], dates[-1][1]
        if closes or opens:
            # prefer the sentence that gives a closing date
            if best["closes"] is None or (closes and not best["closes"]):
                best = {"opens": opens, "closes": closes,
                        "evidence": s[:300]}
            if closes:
                break
    return best


# ---------------------------- output --------------------------------------

SHEET_COLUMNS = [
    "Deadline", "Days left", "Status", "Title", "Found via", "Organizer",
    "Type", "Place", "Who can apply", "Pays the artist", "Entry fee",
    "Deadline type", "Next expected", "Link", "Verified", "Notes",
]


def to_row(rec: dict, window: dict, today: date) -> dict:
    closes, opens = window["closes"], window["opens"]
    if closes:
        status = "Closed" if closes < today else "Review"
        deadline_type = (f"Window {opens.isoformat()} – {closes.isoformat()}"
                         if opens else "Fixed date")
    else:
        status = "Review"
        deadline_type = (f"Opens {opens.isoformat()}" if opens
                         else "No date found in text")
    return {
        "Deadline": closes.isoformat() if closes else "",
        "Days left": (closes - today).days if closes else "",
        "Status": status,
        "Title": rec["title"],
        "Found via": "officielebekendmakingen.nl",
        "Organizer": rec["creator"],
        "Type": "Subsidy (government)",
        "Place": rec["creator"],
        "Who can apply": "",
        "Pays the artist": "",
        "Entry fee": "None",
        "Deadline type": deadline_type,
        "Next expected": "",
        "Link": rec["url"],
        "Verified": "No",
        "Notes": window["evidence"],
    }


# ---------------------------- main ----------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--since", default=(date.today() - timedelta(days=365)
                                        ).isoformat(),
                    help="only publications from this date (default: 1 year)")
    ap.add_argument("--out", default=str(DATA / "new_calls.csv"))
    ap.add_argument("--seen", default=str(DATA / "seen.json"))
    ap.add_argument("--dry-run", action="store_true",
                    help="list what the API returns, open no documents")
    args = ap.parse_args(argv)

    since = date.fromisoformat(args.since)
    seen_path = Path(args.seen)
    seen = set(json.loads(seen_path.read_text())) if seen_path.exists() else set()
    today = date.today()

    rows = []
    for creator in CREATORS:
        try:
            records = search(creator, since)
        except Exception as e:  # keep going if one creator fails
            print(f"! {creator}: {e}", file=sys.stderr)
            continue
        new = [r for r in records if r["identifier"] not in seen]
        print(f"{creator}: {len(records)} found, {len(new)} new")
        for rec in new:
            print(f"   - {rec['available']}  {rec['title'][:90]}")
            if args.dry_run:
                continue
            window = {"opens": None, "closes": None, "evidence": ""}
            if rec["html_url"]:
                try:
                    text = html_to_text(http_get(rec["html_url"]))
                    window = extract_window(text)
                    time.sleep(DELAY_SECONDS)
                except Exception as e:
                    print(f"     ! could not open document: {e}",
                          file=sys.stderr)
            rows.append(to_row(rec, window, today))
            seen.add(rec["identifier"])

    if args.dry_run:
        return 0

    rows.sort(key=lambda r: (r["Deadline"] == "", r["Deadline"]))
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=SHEET_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    seen_path.write_text(json.dumps(sorted(seen), indent=0))
    print(f"\n{len(rows)} new rows written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
