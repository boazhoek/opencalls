"""Suggested new sources: organisations that keep turning up in what the
program reads (calls found through another site, links in newsletters,
newsletter senders) but that are not on the sources list yet. No AI, no
extra visits: it only counts what is already in the database."""
from __future__ import annotations

import json
import urllib.parse

# big platforms and services: never an art organisation's own site
NOT_A_SOURCE = (
    "instagram.com", "facebook.com", "linkedin.com", "youtube.com", "youtu.be", "x.com", "twitter.com",
    "tiktok.com", "google.com", "goo.gl", "forms.gle", "docs.google.com", "drive.google.com",
    "bit.ly", "linktr.ee", "eventbrite.", "mailchimp.com", "list-manage.com", "mailchi.mp",
    "wetransfer.com", "dropbox.com", "vimeo.com", "spotify.com", "apple.com", "microsoft.com",
    "gmail.com", "hotmail.com", "outlook.com", "typeform.com", "jotform.com", "zoom.us",
    "overheid.nl", "officielebekendmakingen.nl", "github.io", "wikipedia.org", "ticketmaster",
    "artconnect.com", "kunstenaarsverzameling", "bkinformatie.nl",
)


def host(url: str) -> str:
    h = urllib.parse.urlsplit(url or "").netloc.lower().split(":")[0]
    return h[4:] if h.startswith("www.") else h


def _table(con):
    con.execute("CREATE TABLE IF NOT EXISTS source_dismissed (host TEXT PRIMARY KEY, at TEXT)")


def suggestions(con, limit: int = 30) -> list[dict]:
    _table(con)
    known = {host(r["url"]) for r in con.execute("SELECT url FROM sources")}
    dismissed = {r["host"] for r in con.execute("SELECT host FROM source_dismissed")}
    seen: dict[str, dict] = {}

    def add(h, why, title="", url=""):
        if not h or "." not in h or h in known or h in dismissed or any(x in h for x in NOT_A_SOURCE):
            return
        s = seen.setdefault(h, {"host": h, "count": 0, "why": set(), "examples": [], "url": ""})
        s["count"] += 1
        s["why"].add(why)
        if title and len(s["examples"]) < 3 and title not in s["examples"]:
            s["examples"].append(title)
        if url and not s["url"]:
            s["url"] = url

    for r in con.execute("SELECT title, link, found_via, review, reject_reason FROM calls"):
        if r["review"] == "Rejected" and (r["reject_reason"] or "") not in ("duplicate", "old edition"):
            continue
        add(host(r["link"]), "a call on their site, found through " + (r["found_via"] or "another source"),
            r["title"], r["link"])
    try:
        for r in con.execute("SELECT sender_name, subject, hosts FROM inbox"):
            for h in json.loads(r["hosts"] or "[]"):
                add(h, f"linked in the newsletter of {r['sender_name']}", "", f"https://{h}/")
    except Exception:
        pass                                    # no inbox table yet
    out = sorted(seen.values(), key=lambda s: (-s["count"], s["host"]))[:limit]
    for s in out:
        s["why"] = sorted(s["why"])[:3]
        s["url"] = s["url"] or f"https://{s['host']}/"
        s["home"] = f"https://{s['host']}/"
    return out


def dismiss(con, h: str, now: str) -> None:
    _table(con)
    con.execute("INSERT OR REPLACE INTO source_dismissed VALUES (?, ?)", (h, now))
