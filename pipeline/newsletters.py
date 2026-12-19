"""Newsletters to subscribe to.

Two ways in, no AI and no extra visits:
- a researched list that ships with the code (newsletters_seed.json);
- spotted while reading: a source page with a newsletter sign-up
  (a Mailchimp/Laposta/Brevo link, a "nieuwsbrief" link, or an e-mail form).

You subscribe by hand, with the site's Gmail address, and tick it off in the
admin. Once mails from that organisation arrive in the inbox it shows as
"mails arriving". The program never signs up anywhere itself."""
from __future__ import annotations

import html
import json
import re
import urllib.parse
from pathlib import Path

SEED = Path(__file__).with_name("newsletters_seed.json")

# mail services whose sign-up pages are a newsletter by definition
PROVIDERS = ("list-manage.com/subscribe", "eepurl.com", "mailchi.mp", "laposta.nl/f/", "sibforms.com",
             "sendinblue.com", "brevo.com", "mailerlite.com", "substack.com", "createsend.com",
             "activehosted.com", "mailblue.", "enormail.", "ymlp.com", "flexmail.", "mailplus.nl",
             "spotler", "clangapp", "tinyletter.com", "buttondown.email", "beehiiv.com")
WORDS = re.compile(r"nieuwsbrief|newsletter|mailinglist|mailing list|e-?mail updates|blijf op de hoogte|"
                   r"aanmelden voor (onze|de) (nieuws|mail)|subscribe", re.I)
NOT_AN_ORG = ("instagram.com", "facebook.com", "linkedin.com", "youtube.com", "x.com", "twitter.com")


def host(url: str) -> str:
    h = urllib.parse.urlsplit(url or "").netloc.lower().split(":")[0]
    return h[4:] if h.startswith("www.") else h


def _table(con):
    con.execute("""CREATE TABLE IF NOT EXISTS newsletters (
        id TEXT PRIMARY KEY, name TEXT, organisation TEXT, region TEXT, site TEXT, signup_url TEXT,
        how TEXT, carries TEXT, frequency TEXT, language TEXT, note TEXT, origin TEXT,
        found_at TEXT, status TEXT DEFAULT 'todo', status_at TEXT)""")


def seed(con, now: str, path: Path = SEED) -> int:
    """Add researched newsletters that are not in the list yet. A person's
    'subscribed' or 'skip' is never touched."""
    _table(con)
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    n = 0
    for r in rows:
        nid = host(r.get("site") or r.get("signup_url") or "")
        if not nid:
            continue
        cur = con.execute("INSERT OR IGNORE INTO newsletters (id, name, organisation, region, site, signup_url, "
                          "how, carries, frequency, language, note, origin, found_at, status) "
                          "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?, 'todo')",
                          (nid, r.get("name") or r.get("organisation") or nid, r.get("organisation") or "",
                           r.get("region") or "", r.get("site") or "", r.get("signup_url") or r.get("site") or "",
                           r.get("how") or "form", json.dumps(r.get("carries") or []),
                           r.get("frequency") or "unknown", r.get("language") or "nl", r.get("note") or "",
                           "research", now))
        n += cur.rowcount
    return n


def find_signup(raw: bytes | str, page_url: str) -> str:
    """The address of a newsletter sign-up on this page, or ''."""
    doc = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
    doc = re.sub(r"(?is)<(script|style|svg)\b.*?</\1>", " ", doc)
    links = [(html.unescape(m.group(2)), re.sub(r"(?s)<[^>]+>", " ", m.group(3)))
             for m in re.finditer(r"""(?is)<a\b[^>]*?href\s*=\s*(["'])(.*?)\1[^>]*>(.*?)</a>""", doc)]
    for href, _ in links:                                   # 1. a mail service's sign-up page
        if any(p in href.lower() for p in PROVIDERS) and "unsubscribe" not in href.lower():
            return urllib.parse.urljoin(page_url, href)
    for href, text in links:                                # 2. a link called "nieuwsbrief"
        if href.lower().startswith(("mailto:", "javascript:", "#")) or "unsubscribe" in href.lower():
            continue
        if WORDS.search(text) or re.search(r"nieuwsbrief|newsletter", href, re.I):
            return urllib.parse.urljoin(page_url, href)
    for m in re.finditer(r"(?is)<form\b([^>]*)>(.*?)</form>", doc):  # 3. an e-mail form on the page
        attrs, body = m.groups()
        if re.search(r"""type\s*=\s*["']?email""", body, re.I) and WORDS.search(body + attrs):
            act = re.search(r"""action\s*=\s*["']([^"']+)""", attrs)
            if act and any(p in act.group(1).lower() for p in PROVIDERS):
                return urllib.parse.urljoin(page_url, html.unescape(act.group(1)))
            return page_url
    return ""


def spot(con, raw: bytes, page_url: str, source_name: str, place: str, now: str) -> bool:
    """Note a newsletter on a source's page, once per organisation."""
    _table(con)
    h = host(page_url)
    if not h or any(x in h for x in NOT_AN_ORG):
        return False
    if con.execute("SELECT 1 FROM newsletters WHERE id=?", (h,)).fetchone():
        return False
    url = find_signup(raw, page_url)
    if not url:
        return False
    con.execute("INSERT OR IGNORE INTO newsletters (id, name, organisation, region, site, signup_url, how, carries, "
                "frequency, language, note, origin, found_at, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?, 'todo')",
                (h, source_name, source_name, place or "", f"https://{h}/", url, "form", "[]", "unknown", "",
                 "spotted on their site while reading it", "spotted", now))
    return True


# home region first (Gelderland), then where Boaz lives now, then the whole country
OPPORTUNITY = {"open calls", "residencies", "grants", "commissions", "prizes"}
REGIONS = ("Gelderland", "Noord-Holland", "national", "Overijssel", "Utrecht", "Zuid-Holland", "international")


def _region_rank(region: str) -> int:
    r = (region or "").lower()
    for i, name in enumerate(REGIONS):
        if name.lower() in r:
            return i
    return len(REGIONS)


def listing(con) -> list[dict]:
    _table(con)
    senders: dict[str, int] = {}
    try:
        for r in con.execute("SELECT sender FROM inbox"):
            d = (r["sender"] or "").rsplit("@", 1)[-1].lower()
            if d:
                senders[d] = senders.get(d, 0) + 1
    except Exception:
        pass                                               # no inbox table yet
    out = []
    for r in con.execute("SELECT * FROM newsletters"):
        n = dict(r)
        n["carries"] = json.loads(n["carries"] or "[]")
        n["arriving"] = sum(c for d, c in senders.items() if d == n["id"] or d.endswith("." + n["id"])
                            or n["id"].endswith("." + d))
        out.append(n)
    order = {"todo": 0, "subscribed": 1, "skip": 2}
    out.sort(key=lambda n: (order.get(n["status"], 3), _region_rank(n["region"]),
                            -len(set(n["carries"]) & OPPORTUNITY), n["name"].lower()))
    return out


def set_status(con, nid: str, status: str, now: str) -> bool:
    if status not in ("todo", "subscribed", "skip"):
        raise ValueError(status)
    _table(con)
    return con.execute("UPDATE newsletters SET status=?, status_at=? WHERE id=?", (status, now, nid)).rowcount > 0
