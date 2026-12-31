"""Step 7b: export the database in the Calls tab's columns."""
from __future__ import annotations

import csv
import re
from datetime import date

COLUMNS = ["Deadline", "Days left", "Status", "Title", "Found via", "Organizer",
           "Type", "Place", "Who can apply", "Pays the artist", "Entry fee",
           "Deadline type", "Next expected", "Link", "Verified", "Notes",
           "Review", "Key"]


def export_csv(con, path: str, only_new: bool = False) -> int:
    today = date.today()
    q = "SELECT * FROM calls" + (" WHERE review='New'" if only_new else "") + \
        " ORDER BY deadline='' , deadline"
    rows = con.execute(q).fetchall()
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for r in rows:
            d = date.fromisoformat(r["deadline"]) if r["deadline"] else None
            notes = " · ".join(filter(None, [
                f'"{r["evidence"]}"' if r["evidence"] else "",
                f'AI confidence {r["confidence"]:.0%}' if r["confidence"] is not None else "",
                r["notes"]]))
            w.writerow({
                "Deadline": r["deadline"], "Days left": (d - today).days if d else "",
                "Status": r["status"], "Title": r["title"], "Found via": r["found_via"],
                "Organizer": r["organizer"], "Type": r["type"], "Place": r["place"],
                "Who can apply": r["who_can_apply"], "Pays the artist": r["pays_artist"],
                "Entry fee": r["entry_fee"],
                "Deadline type": "Fixed date" if d else r["deadline_text"],
                "Next expected": "", "Link": r["link"],
                "Verified": "Yes" if r["review"] == "Approved" else "No",
                "Notes": notes, "Review": r["review"], "Key": r["key"],
            })
    return len(rows)


def timing_info(r, rounds_in_series: int = 1, today: date | None = None) -> tuple[str, str]:
    """(timing, expected): deadline / rolling / recurring, and for a recurring
    call whose round is over, the month it is expected back ('2027-06').
    An estimate from the last deadline, shown as 'expected around'."""
    from datetime import timedelta
    from . import checks
    today = today or date.today()
    d = date.fromisoformat(r["deadline"]) if r["deadline"] else None
    words = " ".join(filter(None, [r["deadline_text"], r["evidence"], r["title"]]))
    timing = (r["timing"] if "timing" in r.keys() else "") or \
        checks.timing_of(None, d, r["deadline_text"], r["evidence"], r["title"])
    over = d is not None and d < today
    if over and timing in ("deadline", "") and (checks.RECURRING.search(words) or rounds_in_series > 1):
        timing = "recurring"
    expected = ""
    if timing == "recurring" and over:
        years = 2 if re.search(r"tweejaarlijks|every two years|biennial|om het jaar", words, re.I) else 1
        nxt = d.replace(year=d.year + years) if not (d.month == 2 and d.day == 29) else d + timedelta(days=365 * years)
        while nxt < today:
            nxt = nxt.replace(year=nxt.year + years)
        expected = nxt.strftime("%Y-%m")
    return timing, expected


def export_json(con, path: str, include_new: bool = False) -> int:
    """calls.json for the website (frontend/index.html). Only rows you
    approved, unless include_new (handy for previewing)."""
    import json
    reviews = ("Approved", "New") if include_new else ("Approved",)
    rows = con.execute(
        f"SELECT * FROM calls WHERE review IN ({','.join('?' * len(reviews))}) "
        "ORDER BY deadline='', deadline", reviews).fetchall()
    from . import db, details, sheet

    # rounds of the same call: when a new round is known, the old one is left out
    today = date.today()
    series = {}
    for r in rows:
        if r["series"]:
            series.setdefault(r["series"], []).append(r)
    current = {k for k, lst in series.items()
               if any((x["deadline"] and x["deadline"] >= today.isoformat()) or not x["deadline"] for x in lst)}
    rows = [r for r in rows if not (r["series"] in current and r["deadline"]
                                    and r["deadline"] < today.isoformat()
                                    and len(series[r["series"]]) > 1)]

    def status(r):
        # recomputed at export, so a call closes on the site once its deadline passes
        s = db.status_for(r["deadline"]) if r["deadline"] else r["status"]
        return "Check" if s == "Open" and r["status"] == "Check" else s
    out = [{
        "title": (r["listing_title"] if "listing_title" in r.keys() else "") or r["title"],
        "page_title": r["title"], "organizer": r["organizer"], "type": r["type"] or "open call",
        "place": r["place"], "deadline": r["deadline"], "deadline_text": r["deadline_text"],
        "status": status(r), "who_can_apply": r["who_can_apply"],
        "pays_artist": r["pays_artist"], "entry_fee": r["entry_fee"],
        "link": r["link"], "found_via": r["found_via"], "evidence": r["evidence"],
        "reviewed": r["review"] == "Approved",
        # who it is for (empty when the page does not say)
        "applicant": r["applicant"] or "", "years_min": r["years_min"],
        "years_max": r["years_max"], "max_age": r["max_age"],
        "students_ok": None if r["students_ok"] is None else bool(r["students_ok"]),
        "residence": r["residence"] or "",
        "fields": [f for f in (r["fields"] or "").split(", ") if f],
        "offers": [o for o in (r["offers"] or "").split(", ") if o],
        "series": r["series"] or "", "first_seen": r["first_seen"],
        "summary": (r["summary"] if "summary" in r.keys() else "") or "",
        "checked": (r["checked"] if "checked" in r.keys() else "") or r["updated"] or r["first_seen"],
        "details": details.load(r),
        "who": sheet.who_tags(dict(r)), "money": sheet.money_parts(r["pays_artist"] or ""),
        **dict(zip(("timing", "expected"), timing_info(r, len(series.get(r["series"], [])) or 1, today))),
    } for r in rows]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    from pathlib import Path
    from . import feeds
    feeds.write(out, Path(path).parent, today)      # feed.xml and deadlines.ics beside it
    return len(out)


def import_review(con, path: str) -> int:
    """Read your Approved / Rejected decisions back from an edited CSV."""
    n = 0
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("Key") and row.get("Review") in ("New", "Approved", "Rejected"):
                n += con.execute("UPDATE calls SET review=? WHERE key=?",
                                 (row["Review"], row["Key"])).rowcount
    con.commit()
    return n


def export_agenda(con, path: str, today: date | None = None) -> int:
    """agenda.json for the second site, things to visit: exhibitions and
    events that are on now or coming, unless you rejected them."""
    import json
    today = (today or date.today()).isoformat()
    rows = con.execute(
        "SELECT * FROM items WHERE kind IN ('exhibition','event') AND review != 'Rejected' "
        "AND (coalesce(nullif(ends,''), nullif(starts,''), '') >= ? "
        "     OR (coalesce(ends,'')='' AND coalesce(starts,'')='')) "
        "ORDER BY coalesce(nullif(starts,''), nullif(ends,''), '9999'), title", (today,)).fetchall()
    out = [{k: r[k] for k in ("kind", "title", "organizer", "venue", "place", "starts",
                               "ends", "time_text", "summary", "link", "found_via")}
           | {"reviewed": r["review"] == "Approved"} for r in rows]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    return len(out)
