"""feed.xml (RSS) and deadlines.ics next to calls.json, so people can follow
new calls in a feed reader and see deadlines in their own calendar."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape

from . import config

SITE_NAME = "Open Calls"


def slug(c: dict) -> str:
    """Same as slug() on the site, so links open the right call page."""
    s = unicodedata.normalize("NFKD", (c["title"] + " " + (c["organizer"] or "")).lower())
    s = re.sub(r"[^A-Za-z0-9_\s-]", "", s).strip()
    return re.sub(r"[\s_-]+", "-", s)[:90]


def call_url(c: dict) -> str:
    base = config.SITE_URL.rstrip("/")
    return f"{base}/#/call/{slug(c)}" if base else (c["link"] or "")


def _when(c) -> str:
    if c.get("deadline"):
        d = date.fromisoformat(c["deadline"])
        return f"Deadline {d.day} {d:%B %Y}"     # %-d does not work on Windows
    if c.get("timing") == "rolling":
        return "Always open"
    return c.get("deadline_text") or "No deadline given"


def rss(calls: list[dict], today: date | None = None, limit: int = 50) -> str:
    today = today or date.today()
    live = [c for c in calls if c.get("reviewed") and c.get("status") != "Closed"]
    live.sort(key=lambda c: c.get("first_seen") or "", reverse=True)
    items = []
    for c in live[:limit]:
        seen = c.get("first_seen") or today.isoformat()
        try:
            when = datetime.fromisoformat(seen[:19]).replace(tzinfo=timezone.utc)
        except ValueError:
            when = datetime.combine(today, datetime.min.time(), timezone.utc)
        desc = " · ".join(filter(None, [c.get("organizer"), c.get("place"), _when(c), c.get("pays_artist")]))
        items.append(
            "<item>"
            f"<title>{escape(c['title'])}</title>"
            f"<link>{escape(call_url(c))}</link>"
            f"<guid isPermaLink=\"false\">{_uid(c)}</guid>"
            f"<pubDate>{format_datetime(when)}</pubDate>"
            f"<description>{escape(desc)}</description>"
            "</item>")
    base = config.SITE_URL.rstrip("/") or "https://example.org"
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel>'
            f"<title>{SITE_NAME}: new opportunities for artists</title>"
            f"<link>{escape(base)}/</link>"
            "<description>Open calls, residencies, grants and prizes for artists in the Netherlands, checked by hand.</description>"
            "<language>en</language>" + "".join(items) + "</channel></rss>\n")


def _uid(c) -> str:
    return hashlib.sha1(((c.get("link") or "") + "|" + c["title"]).encode()).hexdigest()[:20] + "@opencalls"


def _ics_text(s: str) -> str:
    s = (s or "").replace("\\", "\\\\")
    for ch in ";,":
        s = s.replace(ch, "\\" + ch)
    return s.replace("\n", "\\n")


def _fold(line: str) -> str:
    """Lines of at most 75 bytes, as calendars expect."""
    out, cur = [], b""
    for ch in line:
        b = ch.encode()
        if len(cur) + len(b) > (75 if not out else 74):
            out.append(cur.decode()); cur = b""
        cur += b
    out.append(cur.decode())
    return "\r\n ".join(out)


def ics_event(c: dict, stamp: str) -> list[str]:
    d = date.fromisoformat(c["deadline"])
    return ["BEGIN:VEVENT", f"UID:{_uid(c)}", f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}",
            f"SUMMARY:{_ics_text('Deadline: ' + c['title'])}",
            f"DESCRIPTION:{_ics_text(' · '.join(filter(None, [c.get('organizer'), c.get('link')])))}",
            f"URL:{call_url(c)}",
            "BEGIN:VALARM", "ACTION:DISPLAY", "TRIGGER:-P7D",
            f"DESCRIPTION:{_ics_text('One week left: ' + c['title'])}", "END:VALARM",
            "END:VEVENT"]


def ics(calls: list[dict], today: date | None = None) -> str:
    today = today or date.today()
    # the day, not the second: publishing twice in a row must give the same file
    stamp = f"{today:%Y%m%d}T000000Z"
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Open Calls//Deadlines//EN",
             "CALSCALE:GREGORIAN", f"X-WR-CALNAME:{SITE_NAME} deadlines"]
    for c in calls:
        if c.get("reviewed") and c.get("deadline") and c["deadline"] >= today.isoformat():
            lines += ics_event(c, stamp)
    lines.append("END:VCALENDAR")
    return "\r\n".join(_fold(l) for l in lines) + "\r\n"


def write(calls: list[dict], folder: str | Path, today: date | None = None) -> None:
    folder = Path(folder)
    (folder / "feed.xml").write_text(rss(calls, today), encoding="utf-8")
    (folder / "deadlines.ics").write_text(ics(calls, today), encoding="utf-8", newline="")
