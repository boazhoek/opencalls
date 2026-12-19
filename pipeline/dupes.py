"""The same call found on two sites, worded differently.

dedupe_key already merges exact matches (same words, any order). This finds
near matches for the reviewer to merge: similar titles from the same
organiser, or similar titles with the same deadline. Rounds of a call in
different years are not duplicates."""
from __future__ import annotations

import re

STOP = {"open", "call", "oproep", "de", "het", "een", "the", "a", "an", "for", "voor", "van", "of",
        "en", "and", "in", "op", "to", "met", "with", "2024", "2025", "2026", "2027", "2028", "2029"}


def words(text: str) -> set[str]:
    return {w for w in re.sub(r"[^a-z0-9à-ÿ]+", " ", (text or "").lower()).split()
            if w not in STOP and len(w) > 1}


def similar(a, b) -> float:
    """How alike two calls are, 0 to 1."""
    ta, tb = words(a["title"]), words(b["title"])
    if not ta or not tb:
        return 0.0
    title = len(ta & tb) / len(ta | tb)
    oa, ob = words(a["organizer"]), words(b["organizer"])
    same_org = bool(oa and ob and (oa & ob))
    same_date = bool(a["deadline"]) and a["deadline"] == b["deadline"]
    same_link = bool(a["link"]) and a["link"] == b["link"]
    if same_link:
        title = max(title, 0.5)
    # rounds of the same call in different years are not duplicates
    if a["deadline"] and b["deadline"] and a["deadline"][:4] != b["deadline"][:4]:
        return 0.0
    return title + (0.25 if same_org else 0) + (0.25 if same_date else 0)


THRESHOLD = 0.75


def candidates(con, key: str | None = None) -> dict[str, list[str]]:
    """{key: [keys it may duplicate]} for calls not rejected (or just one key)."""
    rows = [dict(r) for r in con.execute(
        "SELECT key, title, organizer, deadline, link FROM calls WHERE review != 'Rejected'")]
    # only compare calls that share a title word, so a long list stays quick
    by_word: dict[str, list[int]] = {}
    for i, r in enumerate(rows):
        for w in words(r["title"]):
            by_word.setdefault(w, []).append(i)
    out: dict[str, list[str]] = {}
    for i, a in enumerate(rows):
        if key and a["key"] != key:
            continue
        seen = {j for w in words(a["title"]) for j in by_word.get(w, ()) if j != i}
        for j in sorted(seen):
            if similar(a, rows[j]) >= THRESHOLD:
                out.setdefault(a["key"], []).append(rows[j]["key"])
    return out


def merge(con, key: str, into: str, now: str) -> None:
    """Keep `into`; it gains this call's sources and fills its empty fields.
    This one is rejected as a duplicate, so the next run does not bring it back."""
    a = con.execute("SELECT * FROM calls WHERE key=?", (key,)).fetchone()
    b = con.execute("SELECT * FROM calls WHERE key=?", (into,)).fetchone()
    if a is None or b is None or key == into:
        raise KeyError("both calls must exist and differ")
    keep = dict(b)
    for k in ("deadline", "deadline_text", "who_can_apply", "pays_artist", "entry_fee", "place",
              "evidence", "applicant", "residence", "fields", "offers", "timing"):
        if not keep.get(k) and a[k]:
            keep[k] = a[k]
    vias = set(filter(None, (b["found_via"] or "").split(", "))) | set(filter(None, (a["found_via"] or "").split(", ")))
    keep["found_via"] = ", ".join(sorted(vias))
    note = f"merged with \"{a['title']}\" ({a['link']})"
    keep["notes"] = b["notes"] if note in (b["notes"] or "") else " · ".join(filter(None, [b["notes"], note]))
    keep["updated"] = now
    sets = ",".join(f"{k}=?" for k in keep if k != "key")
    con.execute(f"UPDATE calls SET {sets} WHERE key=?", [v for k, v in keep.items() if k != "key"] + [into])
    con.execute("UPDATE calls SET review='Rejected', reject_reason='duplicate', notes=?, updated=? WHERE key=?",
                (" · ".join(filter(None, [a["notes"], f"merged into \"{b['title']}\""])), now, key))
