"""The weekly email: calls you approved since the last one, and deadlines
coming up. Sent from your own address (SMTP settings in data/settings.env)
to the addresses in data/subscribers.txt, one email per person.

Without SMTP settings, or with --preview, it only writes the email to logs/
so you can look at it first. A call is marked as sent only after sending."""
from __future__ import annotations

import html
import smtplib
import ssl
from datetime import date, timedelta
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

from . import config, db, feeds

SUBSCRIBERS = config.DATA_DIR / "subscribers.txt"   # private: never in a repository


def _table(con):
    con.execute("CREATE TABLE IF NOT EXISTS digest_sent (key TEXT PRIMARY KEY, sent TEXT)")


def subscribers(path: Path = SUBSCRIBERS) -> list[str]:
    """data/subscribers.txt, or DIGEST_TO (comma-separated) when it runs on GitHub."""
    import os
    lines = config.clean_value(os.environ.get("DIGEST_TO", "")).replace(",", "\n").splitlines()
    if Path(path).exists():
        lines += Path(path).read_text(encoding="utf-8").splitlines()
    out = []
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if "@" in line and line.lower() not in (x.lower() for x in out):
            out.append(line)
    return out


def contents(con, today: date | None = None) -> dict:
    """{"new": [...], "soon": [...]} as dicts, newest approved first."""
    _table(con)
    today = today or date.today()
    t = today.isoformat()
    new = [dict(r) for r in con.execute(
        "SELECT * FROM calls WHERE review='Approved' AND key NOT IN (SELECT key FROM digest_sent) "
        "AND (deadline='' OR deadline IS NULL OR deadline >= ?) ORDER BY updated DESC", (t,))]
    soon = [dict(r) for r in con.execute(
        "SELECT * FROM calls WHERE review='Approved' AND deadline >= ? AND deadline <= ? "
        "AND key IN (SELECT key FROM digest_sent) ORDER BY deadline",
        (t, (today + timedelta(days=14)).isoformat()))]
    return {"new": new, "soon": soon}


def _line(c) -> str:
    when = f"deadline {date.fromisoformat(c['deadline']).day} {date.fromisoformat(c['deadline']):%B}" \
        if c.get("deadline") else ("always open" if c.get("timing") == "rolling" else (c.get("deadline_text") or "no deadline given"))
    return " · ".join(filter(None, [c.get("organizer"), c.get("place"), when]))


def render(parts: dict, unsubscribe: str) -> tuple[str, str, str]:
    """(subject, plain text, html)"""
    n = len(parts["new"])
    subject = f"{n} new open call{'s' if n != 1 else ''} for artists" if n else "Deadlines coming up"
    txt, h = [], ['<div style="font-family:Georgia,serif;max-width:600px;font-size:16px;line-height:1.5">']
    for title, rows in (("New this week", parts["new"]), ("Closing in the next two weeks", parts["soon"])):
        if not rows:
            continue
        txt += [title.upper(), ""]
        h.append(f'<h2 style="font-size:18px;margin:24px 0 8px">{title}</h2>')
        for c in rows:
            url = feeds.call_url(c)
            txt += [c["title"], "  " + _line(c), "  " + url, ""]
            h.append(f'<p style="margin:0 0 14px"><a href="{html.escape(url)}" style="color:#000;font-weight:bold">'
                     f'{html.escape(c["title"])}</a><br><span style="color:#555">{html.escape(_line(c))}</span></p>')
    note = "Checked by a person, but the organiser's page is what counts: read it before you apply."
    txt += ["", note, unsubscribe]
    h += [f'<p style="color:#555;font-size:13px;margin-top:28px">{note}<br>{html.escape(unsubscribe)}</p></div>']
    return subject, "\n".join(txt), "".join(h)


def run(con, preview: bool = False, today: date | None = None, send=None, log=print) -> dict:
    parts = contents(con, today)
    if not parts["new"] and not parts["soon"]:
        log("Nothing new to send.")
        return {"sent": 0, "calls": 0}
    sender = config.DIGEST_FROM or config.SMTP_USER
    unsub = (f"To stop these emails, reply with \"stop\" to {sender}." if sender
             else "To stop these emails, reply with \"stop\".")
    subject, text, body = render(parts, unsub)
    config.LOG_DIR.mkdir(exist_ok=True)
    stem = config.LOG_DIR / f"digest-{(today or date.today()).isoformat()}"
    stem.with_suffix(".html").write_text(body, encoding="utf-8")
    stem.with_suffix(".txt").write_text(subject + "\n\n" + text, encoding="utf-8")
    people = subscribers()
    if preview or not (config.SMTP_HOST and sender) or not people:
        why = ("preview" if preview else "no SMTP settings in settings.env" if not (config.SMTP_HOST and sender)
               else "no addresses in data/subscribers.txt")
        log(f"Not sent ({why}). The email is in {stem}.html")
        return {"sent": 0, "calls": len(parts["new"]), "preview": str(stem) + ".html"}
    send = send or _smtp_send
    sent = 0
    for to in people:
        m = EmailMessage()
        m["Subject"], m["From"], m["To"] = subject, formataddr(("Open Calls", sender)), to
        m["Message-ID"] = make_msgid(domain=sender.split("@")[-1])
        m["List-Unsubscribe"] = f"<mailto:{sender}?subject=stop>"
        m.set_content(text)
        m.add_alternative(body, subtype="html")
        try:
            send(m)
            sent += 1
        except (smtplib.SMTPException, OSError) as e:
            log(f"! could not send to {to}: {e}")
    if sent:
        con.executemany("INSERT OR IGNORE INTO digest_sent (key, sent) VALUES (?, ?)",
                        [(c["key"], db.now()) for c in parts["new"]])
        con.commit()
    log(f"Sent to {sent} of {len(people)} people: {len(parts['new'])} new calls, {len(parts['soon'])} closing soon.")
    return {"sent": sent, "calls": len(parts["new"])}


def _smtp_send(m: EmailMessage) -> None:
    ctx = ssl.create_default_context()
    if config.SMTP_PORT == 465:
        with smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, context=ctx, timeout=30) as s:
            s.login(config.SMTP_USER, config.SMTP_PASSWORD); s.send_message(m)
    else:
        with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30) as s:
            s.starttls(context=ctx); s.login(config.SMTP_USER, config.SMTP_PASSWORD); s.send_message(m)
