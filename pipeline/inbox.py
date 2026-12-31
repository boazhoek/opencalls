"""The newsletter inbox: read the newsletters you subscribed to with the
site's own email address and take the open calls (and exhibitions, events...)
out of them, like a web page.

- Reads over IMAP (Gmail: imap.gmail.com with an app password), read-only:
  nothing in the mailbox is changed, marked or deleted.
- Only the folder you name (INBOX, or a Gmail label such as "Opencalls"),
  only mail from the last INBOX_DAYS days, and each message once.
- Nothing of the email itself is kept: only what the AI found in it, plus
  sender and subject so you know where a call came from.
- Links in newsletters often go through a click counter (Mailchimp and the
  like). For the calls found, the link is followed once to its real address,
  which is what goes on the site.
"""
from __future__ import annotations

import email
import email.policy
import html as htmlmod
import imaplib
import json
import re
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from email.utils import parseaddr, parsedate_to_datetime

from . import ai, checks, clean, config, db

MAX_LINKS = 80
SKIP_LINK = re.compile(r"unsubscribe|uitschrijven|afmelden|preferences|voorkeuren|view.?in.?browser|"
                       r"bekijk.?in.?je.?browser|mailto:|tel:|facebook\.com|instagram\.com|linkedin\.com|"
                       r"twitter\.com|x\.com/|youtube\.com|tiktok\.com|privacy", re.I)


def _table(con):
    con.execute("""CREATE TABLE IF NOT EXISTS inbox (
        msgid TEXT PRIMARY KEY, sender TEXT, sender_name TEXT, subject TEXT,
        sent TEXT, read_at TEXT, calls INTEGER, items INTEGER, hosts TEXT)""")


def configured() -> bool:
    return bool(config.IMAP_USER and config.IMAP_PASSWORD)


def _connect():
    box = imaplib.IMAP4_SSL(config.IMAP_HOST, 993, timeout=60)
    box.login(config.IMAP_USER, config.IMAP_PASSWORD.replace(" ", ""))
    folder = config.IMAP_FOLDER
    if " " in folder and not folder.startswith('"'):
        folder = f'"{folder}"'
    typ, _ = box.select(folder, readonly=True)          # read-only: nothing gets marked as read
    if typ != "OK":
        box.logout()
        raise RuntimeError(f"There is no folder or label called {config.IMAP_FOLDER!r} in this mailbox")
    return box


def check_login() -> str:
    """For the setup script: can we get in, and how many messages are there?"""
    box = _connect()
    try:
        typ, data = box.search(None, "ALL")
        return f"Signed in to {config.IMAP_USER}, folder {config.IMAP_FOLDER}: {len((data[0] or b'').split())} messages"
    finally:
        box.logout()


# ------------------------------------------------------------------ one email

class _Links:
    """Anchor texts and addresses from the email's HTML."""
    A = re.compile(r'(?is)<a\b[^>]*?href\s*=\s*["\']([^"\']+)["\'][^>]*>(.*?)</a>')

    @classmethod
    def find(cls, raw_html: str) -> list[tuple[str, str]]:
        out, seen = [], set()
        for href, inner in cls.A.findall(raw_html or ""):
            href = htmlmod.unescape(href).strip()
            text = re.sub(r"\s+", " ", htmlmod.unescape(re.sub(r"(?s)<[^>]+>", " ", inner))).strip()
            if not href.startswith("http") or SKIP_LINK.search(href) or SKIP_LINK.search(text):
                continue
            if href in seen:
                continue
            seen.add(href)
            out.append((text[:80] or "(image)", href))
        return out[:MAX_LINKS]


def message_text(msg) -> tuple[str, list[tuple[str, str]]]:
    """(text, links) of one email: the HTML part if there is one."""
    html_part = msg.get_body(preferencelist=("html",))
    plain_part = msg.get_body(preferencelist=("plain",))
    links: list[tuple[str, str]] = []
    if html_part is not None:
        raw = html_part.get_content()
        links = _Links.find(raw)
        _, text = clean.html_to_text(raw.encode("utf-8", "replace"))
    elif plain_part is not None:
        text = plain_part.get_content()
        links = [(u[:60], u) for u in dict.fromkeys(re.findall(r"https?://[^\s<>\")]+", text))
                 if not SKIP_LINK.search(u)][:MAX_LINKS]
    else:
        text = ""
    return text.strip(), links


def real_address(url: str) -> str:
    """Follow a click-counter link once to where it really goes."""
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": config.USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as r:
            final = r.geturl()
    except Exception:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": config.USER_AGENT})
            with urllib.request.urlopen(req, timeout=20) as r:
                final = r.geturl()
        except Exception:
            return url
    # drop tracking parameters
    parts = urllib.parse.urlsplit(final)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query) if not k.lower().startswith(("utm_", "mc_", "fbclid"))]
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(q)))


def pick_link(item: dict, links: list[tuple[str, str]]) -> str:
    """The email's own link for this item: the one the AI named, else the one
    whose words best match the title."""
    named = (item.get("link") or "").strip()
    hrefs = [h for _, h in links]
    if named in hrefs:
        return named
    words = {w for w in re.findall(r"\w{4,}", (item.get("title") or "").lower())}
    best, score = "", 0
    for text, href in links:
        s = len(words & set(re.findall(r"\w{4,}", text.lower())))
        if s > score:
            best, score = href, s
    return best


def read_message(con, raw: bytes, today: date, resolve=None, log=print) -> dict:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    msgid = (msg.get("Message-ID") or "").strip() or f"no-id:{hash(raw)}"
    if con.execute("SELECT 1 FROM inbox WHERE msgid=?", (msgid,)).fetchone():
        return {"skipped": 1}
    name, sender = parseaddr(msg.get("From", ""))
    name = name or sender.split("@")[0]
    subject = str(msg.get("Subject", "")).strip()
    try:
        sent = parsedate_to_datetime(msg.get("Date")).astimezone(timezone.utc).isoformat(timespec="seconds")
    except Exception:
        sent = ""
    text, links = message_text(msg)
    found = {"calls": 0, "items": 0}
    resolve = resolve or real_address
    if len(text) > 80:
        listing = "\n".join(f"- {t}: {h}" for t, h in links)
        page = text[:40000] + ("\n\nLinks in this email (use these for \"link\"):\n" + listing if links else "")
        items = ai.read_page(f"newsletter from {name} <{sender}>", subject, page, today)
        via = f"newsletter: {name}"
        for it in items:
            link = pick_link(it, links)
            link = resolve(link) if link else ""
            src = {"name": via, "place": ""}
            if it.get("kind", "opportunity") == "opportunity":
                from .zoektocht import from_platform, add_lead
                if from_platform(link):          # another platform's page: only a signpost
                    add_lead(con, it.get("title"), it.get("organizer"), it.get("place"), via)
                    continue
                row = checks.check(it, src, link, today, page_text=text)
                if row:
                    row["found_via"] = via
                    if not link:
                        row["notes"] = " · ".join(filter(None, [row["notes"], "no link in the newsletter: add it"]))
                        row["status"] = "Check"
                    db.save_call(con, row)
                    found["calls"] += 1
            else:
                row = checks.check_item(it, src, link, today, page_text=text)
                if row:
                    row["found_via"] = via
                    db.save_item(con, row)
                    found["items"] += 1
    hosts = sorted({urllib.parse.urlsplit(h).netloc.lower().removeprefix("www.") for _, h in links})
    con.execute("INSERT OR REPLACE INTO inbox VALUES (?,?,?,?,?,?,?,?,?)",
                (msgid, sender, name, subject, sent, db.now(), found["calls"], found["items"],
                 json.dumps(hosts + [sender.split("@")[-1].lower()])))
    con.commit()
    log(f"   {name}: \"{subject[:60]}\" -> {found['calls']} call(s), {found['items']} other")
    return found


def run(con, today: date | None = None, log=print, connect=None) -> dict:
    """Read new newsletters. Returns counts; logs one line per email."""
    _table(con)
    today = today or date.today()
    if not configured() and connect is None:
        log("No newsletter inbox set up (IMAP_USER / IMAP_PASSWORD): skipped.")
        return {"messages": 0}
    from . import budget
    if budget.reached(con, today):
        log("Newsletter inbox: the monthly limit is reached, so newsletters wait until the 1st.")
        return {"messages": 0, "limit": True}
    started = db.now()
    box = (connect or _connect)()
    totals = {"messages": 0, "calls": 0, "items": 0}
    ids: list = []
    try:
        last = con.execute("SELECT max(sent) FROM inbox").fetchone()[0]
        start = today - timedelta(days=config.INBOX_DAYS)
        if last:
            start = max(start, datetime.fromisoformat(last).date() - timedelta(days=2))
        typ, data = box.search(None, "SINCE", start.strftime("%d-%b-%Y"))
        ids = (data[0] or b"").split()
        log(f"Newsletter inbox: {len(ids)} message(s) since {start.isoformat()}")
        for i in ids:
            if budget.reached(con, today):
                log("   monthly limit reached: the rest waits until the 1st")
                break
            typ, parts = box.fetch(i, "(BODY.PEEK[])")       # PEEK: leaves it unread
            raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
            if not raw:
                continue
            try:
                r = read_message(con, raw, today, log=log)
            except ai.AIError:
                raise
            except Exception as e:                          # one odd email must not stop the rest
                log(f"   ! could not read message {i.decode()}: {e}")
                continue
            if "skipped" not in r:
                totals["messages"] += 1
                totals["calls"] += r["calls"]
                totals["items"] += r["items"]
    finally:
        try:
            box.logout()
        except Exception:
            pass
    u = ai.take_usage()
    if u["calls"]:
        cost = config.cost_usd(u["tokens_in"], u["tokens_out"])
        con.execute("INSERT INTO runs (source,started,finished,found,judged,opened,new,updated,error,"
                    "tokens_in,tokens_out,cost_usd,items_new) VALUES "
                    "('Newsletter inbox',?,?,?,0,?,?,0,'',?,?,?,?)",
                    (started, db.now(), len(ids), totals["messages"], totals["calls"],
                     u["tokens_in"], u["tokens_out"], cost, totals["items"]))
        con.commit()
    log(f"Newsletter inbox: {totals['messages']} new message(s), {totals['calls']} call(s), "
        f"{totals['items']} other find(s)")
    return totals
