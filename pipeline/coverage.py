"""Catching what the program would otherwise miss on a site.

Four safety nets on top of "the AI judges a page by its address":
1. A link whose address or text says "open call", "oproep", "residentie" ...
   is always opened, whatever the AI said.
2. Once a call lives under /open-calls/ on a site, every page under
   /open-calls/ on that site is opened (learned from your approvals).
3. Links inside pages that are read become new candidates, so calls two
   clicks deep are found even without a sitemap.
4. Pages judged "no" get a second look about once a month: the program
   opens them and looks for call words in the text itself.
And a measure: calls on a watched site that were found somewhere else
(a directory, a newsletter, another source) are "missed" for that site."""
from __future__ import annotations

import re
import urllib.parse
from datetime import date, timedelta

# narrower than checks.STRONG: words that on a link mean "this is about applying"
LINK_SAYS_CALL = re.compile(
    r"open[ -]?call|opencall|oproep|call[ -]for|residen(tie|cy|ce|ties|cies)|artist[ -]in[ -]residence|"
    r"\bair\b|prijsvraag|stipendi|werkbijdrage|starters?regeling|talentregeling|subsidie[ -]?aanvra|"
    r"kunstenaars gezocht|makers gezocht|gezocht:|wanted:|we zoeken (kunstenaars|makers)", re.I)
# these only count when the link is not about a workshop, tour or other event
LINK_MAYBE = re.compile(r"aanmeld|inschrijv|apply|applications?\b|submissions?\b|deadline|sluitingsdatum", re.I)
# in the text of a page judged "no": strong enough to read it after all
TEXT_SAYS_CALL = re.compile(
    r"open[ -]?call|oproep (aan|voor)|call for (artists|entries|proposals|applications)|"
    r"(meld je aan|aanmelden|inschrijven|insturen|indienen|apply|submit)\b.{0,80}"
    r"(voor|vóór|uiterlijk|before|by|deadline|\d{1,2} (jan|feb|maa|mar|apr|mei|may|jun|jul|aug|sep|okt|oct|nov|dec))|"
    r"deadline\s*:|sluitingsdatum|residentie(programma)?\b.{0,60}(aanmeld|apply|deadline)|stipendium", re.I | re.S)

SWEEP_DAYS = 30
LANG = {"nl", "en", "de", "fr"}
# sections where calls sit among everything else: one call there says nothing
GENERIC = re.compile(r"^/((nl|en|de|fr)/)?(agenda|nieuws|news|actueel|actualiteiten|events?|evenementen|"
                     r"activiteiten|programma|program|blog|artikelen|articles|berichten|posts?|updates|"
                     r"kalender|calendar|whats-on|wat-is-er-te-doen|archief|archive|pagina|page|p)/", re.I)


def link_says_call(url: str, title: str | None) -> bool:
    from .checks import EVENT
    path = urllib.parse.unquote(urllib.parse.urlsplit(url).path).replace("-", " ").replace("_", " ")
    words = path + " " + (title or "")
    return bool(LINK_SAYS_CALL.search(words) or (LINK_MAYBE.search(words) and not EVENT.search(words)))


def prefix(url: str) -> str:
    """'/open-calls/' for https://site.nl/open-calls/zomer-2027 ; '/en/open-calls/' with a language."""
    parts = [p for p in urllib.parse.urlsplit(url).path.split("/") if p]
    if len(parts) < 2:
        return ""                                  # a page in the root says nothing about a section
    keep = 2 if parts[0].lower() in LANG and len(parts) > 2 else 1
    return "/" + "/".join(parts[:keep]) + "/"


def host(url: str) -> str:
    h = urllib.parse.urlsplit(url or "").netloc.lower()
    return h[4:] if h.startswith("www.") else h


def learned_prefixes(con, source: str) -> set[str]:
    """Sections of this source's site where calls live: you approved a call
    there, and approved at least as many as you rejected. General sections
    (news, agenda, blog) never count: one call there says nothing."""
    row = con.execute("SELECT url FROM sources WHERE name=?", (source,)).fetchone()
    if row is None:
        return set()
    h = host(row["url"])
    tally: dict[str, list[int]] = {}
    for r in con.execute("SELECT link, review FROM calls WHERE review IN ('Approved','Rejected') "
                         "AND coalesce(reject_reason,'') NOT IN ('duplicate','old edition')"):
        if host(r["link"]) != h or not (p := prefix(r["link"])) or GENERIC.match(p):
            continue
        t = tally.setdefault(p, [0, 0])
        t[0 if r["review"] == "Approved" else 1] += 1
    return {p for p, (yes, no) in tally.items() if yes and yes >= no}


def under(url: str, prefixes: set[str]) -> bool:
    path = urllib.parse.urlsplit(url).path
    return any(path.startswith(p) for p in prefixes)


def must_open(url: str, title: str | None, prefixes: set[str]) -> bool:
    return link_says_call(url, title) or under(url, prefixes)


def reopen_learned(con, source: str) -> int:
    """Pages judged 'no' that sit in a section where calls live: open them."""
    prefixes = learned_prefixes(con, source)
    if not prefixes:
        return 0
    n = 0
    for r in con.execute("SELECT url FROM pages WHERE source=? AND relevant=0 AND coalesce(pinned,-1)!=0",
                         (source,)).fetchall():
        if under(r["url"], prefixes):
            con.execute("UPDATE pages SET relevant=1, content_hash=NULL, etag=NULL, last_modified=NULL "
                        "WHERE url=?", (r["url"],))
            n += 1
    return n


def sweep_list(con, source: str, today: date, limit: int, lastmod_cutoff: str) -> list:
    """'No' pages due for a second look: changed since the last look first."""
    due = (today - timedelta(days=SWEEP_DAYS)).isoformat()
    return con.execute(
        "SELECT * FROM pages WHERE source=? AND relevant=0 AND coalesce(pinned,-1)!=0 "
        "AND (lastmod IS NULL OR lastmod >= ?) "
        "AND (swept IS NULL OR substr(swept,1,10) < ? OR (lastmod IS NOT NULL AND lastmod > substr(swept,1,10))) "
        "ORDER BY (lastmod IS NOT NULL AND swept IS NOT NULL AND lastmod > substr(swept,1,10)) DESC, "
        "swept IS NOT NULL, lastmod DESC LIMIT ?",
        (source, lastmod_cutoff, due, limit)).fetchall()


def missed(con, source: str | None = None) -> dict[str, list[dict]]:
    """{source: [calls on its site that it did not find itself]}"""
    sources = {host(r["url"]): r["name"] for r in con.execute("SELECT name, url FROM sources")}
    out: dict[str, list[dict]] = {}
    for r in con.execute(
            "SELECT c.key, c.title, c.link, c.review, c.found_via, p.source AS via FROM calls c "
            "LEFT JOIN pages p ON p.url=c.link WHERE c.review != 'Rejected'"):
        owner = sources.get(host(r["link"]))
        if not owner or owner == r["via"] or (source and owner != source):
            continue
        out.setdefault(owner, []).append(dict(r))
    return out


def report(con, source: str) -> dict:
    """The numbers for the coverage view in the admin."""
    q = lambda sql, *a: con.execute(sql, (source, *a)).fetchone()[0]   # noqa: E731
    return {
        "pages": q("SELECT count(*) FROM pages WHERE source=?"),
        "yes": q("SELECT count(*) FROM pages WHERE source=? AND relevant=1"),
        "no": q("SELECT count(*) FROM pages WHERE source=? AND relevant=0"),
        "waiting": q("SELECT count(*) FROM pages WHERE source=? AND relevant IS NULL"),
        "unread": q("SELECT count(*) FROM pages WHERE source=? AND relevant=1 AND content_hash IS NULL"),
        "swept": q("SELECT count(*) FROM pages WHERE source=? AND relevant=0 AND swept IS NOT NULL"),
        "pinned": q("SELECT count(*) FROM pages WHERE source=? AND pinned IS NOT NULL"),
        "sections": sorted(learned_prefixes(con, source)),
        "missed": missed(con, source).get(source, []),
    }
