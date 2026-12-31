"""Step 7: one SQLite file holds everything. The spreadsheet is an export."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    name TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    place TEXT,
    active INTEGER DEFAULT 1,
    js INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT, started TEXT, finished TEXT,
    found INTEGER, judged INTEGER, opened INTEGER,
    new INTEGER, updated INTEGER, error TEXT
);
CREATE TABLE IF NOT EXISTS pages (
    url TEXT PRIMARY KEY,
    source TEXT,
    title_hint TEXT,
    lastmod TEXT,           -- from the sitemap or feed
    relevant INTEGER,       -- NULL = not judged yet, 0 = no, 1 = yes
    etag TEXT,
    last_modified TEXT,
    content_hash TEXT,
    first_seen TEXT,
    last_checked TEXT
);
CREATE TABLE IF NOT EXISTS calls (
    key TEXT PRIMARY KEY,   -- normalised title + organiser, for dedupe
    title TEXT, organizer TEXT, type TEXT,
    deadline TEXT, deadline_text TEXT,
    who_can_apply TEXT, pays_artist TEXT, entry_fee TEXT, place TEXT,
    link TEXT, found_via TEXT, evidence TEXT, confidence REAL,
    status TEXT,            -- Open / Closed / Check
    review TEXT DEFAULT 'New',   -- New / Approved / Rejected
    notes TEXT,
    first_seen TEXT, updated TEXT
);
-- Everything else a page or newsletter mentions: what to visit (exhibitions,
-- events) for the second site, and paid work, studio space, news and results,
-- stored for later. Opportunities stay in calls.
CREATE TABLE IF NOT EXISTS items (
    key TEXT PRIMARY KEY,   -- kind + normalised title + organiser
    kind TEXT,              -- exhibition / event / paid_work / studio_space / news / result
    title TEXT, organizer TEXT, venue TEXT, place TEXT,
    starts TEXT, ends TEXT, time_text TEXT,     -- YYYY-MM-DD; words when no full date
    summary TEXT,
    link TEXT, found_via TEXT, evidence TEXT,
    review TEXT DEFAULT 'Auto',  -- Auto (shown unless rejected) / Approved / Rejected
    notes TEXT,
    first_seen TEXT, updated TEXT
);
"""


def now() -> str:
    """UTC with offset, e.g. 2026-11-23T14:05:00+00:00. Your computer and
    GitHub's machines are in different time zones; UTC keeps them in order."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# Columns added after the first version: added to older databases on connect.
MIGRATIONS = {
    "pages": {"page_text": "TEXT",                        # cleaned text, for review
              "swept": "TEXT",          # last second look at a page judged "no"
              "sweep_hash": "TEXT",     # its text then, to skip it when unchanged
              "pinned": "INTEGER",      # your say: 1 always read it, 0 never
              "pinned_at": "TEXT",
              "via": "TEXT",            # how it was found: sitemap / page / menu / rss / link
              "pri": "INTEGER"},        # read order: 2 likely a call, 1 worth a look
    # who an opportunity is for, so the site can sort by fit
    "calls": {"applicant": "TEXT",          # individual / collective / organisation / any
              "years_min": "INTEGER",       # years since graduating, at least
              "years_max": "INTEGER",       # ... at most
              "max_age": "INTEGER",
              "students_ok": "INTEGER",     # 1 / 0 / NULL (not said)
              "residence": "TEXT",          # where you must live or work
              "checked": "TEXT",            # last time the program saw it on its own page
              "fields": "TEXT",             # comma list: visual arts, design, ...
              "offers": "TEXT",             # comma list: money, exhibition, residency, ...
              "series": "TEXT",             # same call in other years: its rounds
              "reject_reason": "TEXT",      # why you rejected it: shows what goes wrong
              "timing": "TEXT",            # deadline / rolling (always open) / recurring (comes back)
              "summary": "TEXT",            # one sentence: what it is and what you get
              "later_until": "TEXT",        # 'not sure yet': back in the New queue on this date
              "listing_title": "TEXT",      # short title for the site, ArtConnect style
              "details": "TEXT",            # JSON for the call's own page (pipeline/details.py)
              "details_at": "TEXT",         # last time that page was opened for it
              "details_hash": "TEXT",       # the page text then: unchanged means no AI
              "details_hand": "INTEGER",    # 1: changed by you, never overwritten
              "details_new": "TEXT",        # AI text waiting for your approval; never on the site
              "rules": "TEXT",              # JSON: where you must live, years, age (pipeline/rules.py); sheet only
              "title_new": "TEXT",          # AI title waiting for your approval
              "text_ok": "TEXT",            # when you last approved the texts
              "deadline_seen": "INTEGER"},  # 1: the deadline was on the page last time
    "runs": {"tokens_in": "INTEGER", "tokens_out": "INTEGER", "cost_usd": "REAL",
             "items_new": "INTEGER"},
    "sources": {"managed": "TEXT DEFAULT 'csv'",          # 'csv' or 'admin'
                "notes": "TEXT", "added": "TEXT",
                "scope": "TEXT",                          # only this part of a big site
                "kind": "TEXT DEFAULT 'listing'"},        # listing: find pages / page: watch this one
}


def connect(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path, timeout=15, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")     # admin reads while a run writes
    con.executescript(SCHEMA)
    for table, cols in MIGRATIONS.items():
        have = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
        for col, kind in cols.items():
            if col not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
    con.commit()
    return con


def status_for(deadline: str, today=None) -> str:
    """Open / Closed / Check from a YYYY-MM-DD deadline (or none)."""
    from datetime import date
    if not deadline:
        return "Check"
    try:
        d = date.fromisoformat(deadline)
    except ValueError:
        return "Check"
    return "Closed" if d < (today or date.today()) else "Open"


def page(con, url: str):
    return con.execute("SELECT * FROM pages WHERE url=?", (url,)).fetchone()


def save_page(con, url: str, **fields):
    row = page(con, url)
    if row is None:
        fields.setdefault("first_seen", now())
        cols = ["url", *fields]
        con.execute(f"INSERT INTO pages ({','.join(cols)}) VALUES "
                    f"({','.join('?' * len(cols))})", [url, *fields.values()])
    elif fields:
        sets = ",".join(f"{k}=?" for k in fields)
        con.execute(f"UPDATE pages SET {sets} WHERE url=?",
                    [*fields.values(), url])


def save_call(con, call: dict) -> str:
    """Insert or merge a call. Returns 'new', 'updated' or 'same'.
    A row you approved or rejected keeps that decision; a changed deadline
    sends it back to review."""
    old = con.execute("SELECT * FROM calls WHERE key=?", (call["key"],)).fetchone()
    if old is None:
        call = {**call, "first_seen": now(), "updated": now(), "checked": now(), "review": "New"}
        cols = list(call)
        con.execute(f"INSERT INTO calls ({','.join(cols)}) VALUES "
                    f"({','.join('?' * len(cols))})", list(call.values()))
        return "new"
    merged = dict(old)
    vias = set(filter(None, (old["found_via"] or "").split(", ")))
    vias.update(filter(None, call["found_via"].split(", ")))
    same_page = call.get("link") == old["link"]
    changed = False
    for k, v in call.items():
        if k in ("key", "found_via") or v in (None, ""):
            continue
        if merged.get(k) == v:
            continue
        if same_page or not merged.get(k):
            # the call's own page may change anything; another page that
            # mentions the same call (an overview, a partner) only fills gaps
            merged[k] = v
            changed = True
        elif k == "deadline":
            note = f"{call['link']} gives deadline {v}"
            if note not in (merged.get("notes") or ""):
                merged["notes"] = " · ".join(filter(None, [merged.get("notes"), note]))
                changed = True
    merged["found_via"] = ", ".join(sorted(vias))
    if merged["found_via"] != old["found_via"]:
        changed = True
    if not changed:
        if same_page:
            con.execute("UPDATE calls SET checked=?, updated=? WHERE key=?", (now(), now(), call["key"]))
        return "same"
    if same_page:
        merged["checked"] = now()
    moved = (old["reject_reason"] or "").startswith("moved") if "reject_reason" in old.keys() else False
    if merged["deadline"] != old["deadline"] and old["review"] != "New" and not moved:
        merged["review"] = "New"
        merged["notes"] = ((merged.get("notes") or "") +
                           f" · deadline changed from {old['deadline']}").strip(" ·")
    merged["updated"] = now()
    sets = ",".join(f"{k}=?" for k in merged if k != "key")
    con.execute(f"UPDATE calls SET {sets} WHERE key=?",
                [v for k, v in merged.items() if k != "key"] + [call["key"]])
    return "updated"


def save_item(con, item: dict) -> str:
    """Insert or update an item (not an opportunity). Returns 'new',
    'updated' or 'same'. A rejected item stays rejected."""
    old = con.execute("SELECT * FROM items WHERE key=?", (item["key"],)).fetchone()
    if old is None:
        item = {**item, "first_seen": now(), "updated": now()}
        item.setdefault("review", "Auto")
        cols = list(item)
        con.execute(f"INSERT INTO items ({','.join(cols)}) VALUES "
                    f"({','.join('?' * len(cols))})", list(item.values()))
        return "new"
    merged, changed = dict(old), False
    vias = set(filter(None, (old["found_via"] or "").split(", ")))
    vias.update(filter(None, (item.get("found_via") or "").split(", ")))
    for k, v in item.items():
        if k in ("key", "found_via", "review") or v in (None, ""):
            continue
        if merged.get(k) != v and (item.get("link") == old["link"] or not merged.get(k)):
            merged[k], changed = v, True
    merged["found_via"] = ", ".join(sorted(vias))
    changed = changed or merged["found_via"] != old["found_via"]
    if not changed:
        return "same"
    merged["updated"] = now()
    sets = ",".join(f"{k}=?" for k in merged if k != "key")
    con.execute(f"UPDATE items SET {sets} WHERE key=?",
                [v for k, v in merged.items() if k != "key"] + [item["key"]])
    return "updated"
