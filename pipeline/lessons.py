"""What the reviewer taught us about a source, for the AI's instructions.

Your decisions in the admin (a reject with a reason, a move to another
category) become short lessons the next time the AI reads a page from the
same source: "on this site, workshops were not open calls". Only your own
decisions count, and only from that source."""
from __future__ import annotations

MAX_LESSONS = 10


def for_source(con, source: str) -> str:
    """A short block for the reading prompt, or '' when there is nothing yet."""
    lines: list[str] = []
    # calls you rejected with a reason, or moved elsewhere
    for r in con.execute(
            "SELECT c.title, c.reject_reason FROM calls c JOIN pages p ON p.url=c.link "
            "WHERE p.source=? AND c.review='Rejected' AND coalesce(c.reject_reason,'')!='' "
            "ORDER BY c.updated DESC LIMIT ?", (source, MAX_LESSONS)):
        reason = r["reject_reason"]
        if reason.startswith("moved to "):
            lines.append(f'- "{_short(r["title"])}" is not an opportunity but a {reason[9:]}.')
        elif reason not in ("other", "duplicate", "old edition"):  # those say nothing about the kind
            lines.append(f'- "{_short(r["title"])}" is not an opportunity: {reason}.')
    # items you said were really open calls, or really another kind
    for r in con.execute(
            "SELECT i.title, i.kind, i.notes FROM items i JOIN pages p ON p.url=i.link "
            "WHERE p.source=? AND i.notes LIKE 'moved to %' ORDER BY i.updated DESC LIMIT ?",
            (source, MAX_LESSONS)):
        to = r["notes"][9:]
        if to == "opportunity":
            lines.append(f'- "{_short(r["title"])}" IS an opportunity (not {r["kind"].replace("_", " ")}).')
        else:
            lines.append(f'- "{_short(r["title"])}" is a {to}, not {r["kind"].replace("_", " ")}.')
    # and what a real call from this source looks like
    good = [r["title"] for r in con.execute(
        "SELECT c.title FROM calls c JOIN pages p ON p.url=c.link WHERE p.source=? "
        "AND c.review='Approved' ORDER BY c.updated DESC LIMIT 2", (source,))]
    lines = list(dict.fromkeys(lines))[:MAX_LESSONS]
    note = con.execute("SELECT notes FROM sources WHERE name=?", (source,)).fetchone()
    note = (note["notes"] or "").strip() if note else ""
    out = []
    if note and not note.startswith("added by hand"):
        out.append(f"About this website: {note[:300]}")
    if lines:
        out += ["Lessons from the person who checks your results for this website:"] + lines
    if good and (lines or note):
        out.append("Real opportunities from this website looked like: "
                   + "; ".join(f'"{_short(t)}"' for t in good) + ".")
    return "\n".join(out) + "\n" if out else ""


def _short(t: str) -> str:
    t = (t or "").replace('"', "'").strip()
    return t if len(t) <= 90 else t[:87] + "..."
