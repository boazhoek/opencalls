"""Review on your phone: the weekly run writes the calls to review as a
checklist in an issue in the private data repository. Tick what may go on
the website and close the issue; the data repository's workflow then
approves the ticked calls and publishes."""
from __future__ import annotations

import re
from datetime import date

from . import db

MARKER = "<!-- opencalls-review -->"
REJECT_REST = "Reject everything I did not tick"
LINE = re.compile(r"^\s*[-*] \[( |x|X)\] (.*?)<!-- key: (.+?) -->\s*$")
REJECT_LINE = re.compile(r"^\s*[-*] \[(x|X)\] " + re.escape(REJECT_REST))
FLAGS = (("not on the page", "deadline not found on the page"),
         ("low AI", "AI unsure"), ("old page", "old page"),
         ("deadline changed", "deadline changed"))


def ticked_keys(body: str | None) -> set[str]:
    return {m.group(3).strip() for m in map(LINE.match, (body or "").splitlines())
            if m and m.group(1).lower() == "x"}


def make_report(con, keep_ticks_from: str | None = None, limit: int = 60) -> tuple[str, int]:
    rows = con.execute(
        "SELECT * FROM calls WHERE review='New' ORDER BY "
        "CASE status WHEN 'Open' THEN 0 WHEN 'Check' THEN 1 ELSE 2 END, deadline, title").fetchall()
    keep = ticked_keys(keep_ticks_from)
    if not rows:
        return "", 0
    lines = [MARKER, f"**{len(rows)} call{'s' if len(rows) != 1 else ''} to review** "
             f"(updated {date.today():%d %b %Y})", "",
             "Tick the calls that may go on the website, then **close this issue**. "
             "For fixing a field, use the admin on your computer instead.", ""]
    for r in rows[:limit]:
        when = (date.fromisoformat(r["deadline"]).strftime("%d %b %Y") if r["deadline"]
                else (r["deadline_text"] or "no date"))
        flags = [label for needle, label in FLAGS if needle in (r["notes"] or "")]
        if r["status"] == "Closed":
            flags.insert(0, "already closed")
        tick = "x" if r["key"] in keep else " "
        extra = f" | **check:** {', '.join(flags)}" if flags else ""
        lines.append(f"- [{tick}] **{r['title']}** | {r['organizer']} | deadline {when} | "
                     f"[open the page]({r['link']}){extra} <!-- key: {r['key']} -->")
    if len(rows) > limit:
        lines += ["", f"_{len(rows) - limit} more are waiting: they appear here once these are done._"]
    lines += ["", "---", f"- [ ] {REJECT_REST}"]
    return "\n".join(lines) + "\n", len(rows)


def apply_issue(con, body: str) -> dict:
    """Ticked calls become Approved. With the last box ticked, the calls in
    the list that were not ticked become Rejected. Only calls still waiting
    for review are touched: a decision made in the admin meanwhile stays."""
    approved = rejected = 0
    listed, ticked = [], set()
    reject_rest = False
    for line in (body or "").splitlines():
        if REJECT_LINE.match(line):
            reject_rest = True
            continue
        m = LINE.match(line)
        if m:
            key = m.group(3).strip()
            listed.append(key)
            if m.group(1).lower() == "x":
                ticked.add(key)
    now = db.now()
    for key in listed:
        new = "Approved" if key in ticked else ("Rejected" if reject_rest else None)
        if new:
            cur = con.execute("UPDATE calls SET review=?, updated=? WHERE key=? AND review='New'",
                              (new, now, key))
            if cur.rowcount:
                approved += new == "Approved"
                rejected += new == "Rejected"
    con.commit()
    return {"approved": approved, "rejected": rejected, "listed": len(listed)}
