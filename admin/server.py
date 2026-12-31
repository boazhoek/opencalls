"""Admin server: the review queue, sources, runs, and the public site.

Start with:  python3 run.py admin       then open http://127.0.0.1:8000/admin

It listens on 127.0.0.1 only, so only this computer can open it. Set the
environment variable ADMIN_PASSWORD to also ask for a password.
"""
from __future__ import annotations

import json
import os
import secrets
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel

from pipeline import checks, config, db, details, export, runner, sync

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = {"db_path": str(config.DATA_DIR / "opencalls.sqlite"),
            "sources_csv": str(config.DATA_DIR / "sources.csv"),
            "delay": config.DELAY_SECONDS, "data_dir": None, "site_dir": None}

app = FastAPI(title="Open Calls admin", docs_url=None, redoc_url=None)
basic = HTTPBasic(auto_error=False)

# Every change must carry this header. A web page shown in the review panel
# (or any other site open in your browser) cannot add it, so it cannot change
# anything in the admin. The admin page itself always sends it.
ADMIN_HEADER = "X-Admin-Request"


@app.middleware("http")
async def only_the_admin_page_may_change_things(request: Request, call_next):
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.url.path.startswith("/api/") \
            and request.headers.get(ADMIN_HEADER) != "1":
        return JSONResponse({"error": "Changes are only accepted from the admin page"}, status_code=403)
    return await call_next(request)


def configure(db_path: str | None = None, sources_csv: str | None = None,
              delay: float | None = None, data_dir: str | None = None,
              site_dir: str | None = None):
    SETTINGS["data_dir"] = data_dir
    SETTINGS["site_dir"] = site_dir
    if delay is not None:
        SETTINGS["delay"] = delay
    if db_path:
        SETTINGS["db_path"] = db_path
    if sources_csv is not None:
        SETTINGS["sources_csv"] = sources_csv
    con = db.connect(SETTINGS["db_path"])
    runner.sync_sources(con, SETTINGS["sources_csv"])
    if data_dir:                            # the real admin: finds from a search round done by hand into review
        try:
            from pipeline import zoektocht
            zoektocht.import_pending(con, log=lambda m: print(m))
        except Exception as e:
            print(f"Could not import search-round finds: {e}")
    con.close()


# While the data is being synced with GitHub, the database file is swapped
# for the newest one. The gate makes sure nobody has it open at that moment.
_gate = threading.Condition()
GATE = {"open_connections": 0, "syncing": False}


def con():
    with _gate:
        if GATE["syncing"]:
            raise HTTPException(409, "Syncing with GitHub, try again in a moment")
        GATE["open_connections"] += 1
    c = db.connect(SETTINGS["db_path"])
    try:
        yield c
    finally:
        c.close()
        with _gate:
            GATE["open_connections"] -= 1
            _gate.notify_all()


def auth(creds: HTTPBasicCredentials | None = Depends(basic)):
    password = os.environ.get("ADMIN_PASSWORD")
    if not password:
        return
    if not creds or not secrets.compare_digest(creds.password, password):
        raise HTTPException(401, "Password needed", headers={"WWW-Authenticate": "Basic"})


# ---------------------------------------------------------------- pages

@app.get("/", include_in_schema=False)
def public_site():
    return FileResponse(ROOT / "frontend" / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/calls.json", include_in_schema=False)
def public_calls(c=Depends(con)):
    """What the public site shows: approved calls only, always current."""
    path = ROOT / "frontend" / ".calls.live.json"
    export.export_json(c, str(path))
    return FileResponse(path, media_type="application/json")


@app.get("/feed.xml", include_in_schema=False)
def public_feed(c=Depends(con)):
    public_calls(c)                                  # writes feed.xml beside it
    return FileResponse(ROOT / "frontend" / "feed.xml", media_type="application/rss+xml")


@app.get("/deadlines.ics", include_in_schema=False)
def public_calendar(c=Depends(con)):
    public_calls(c)
    return FileResponse(ROOT / "frontend" / "deadlines.ics", media_type="text/calendar")


@app.get("/admin", include_in_schema=False, dependencies=[Depends(auth)])
def admin_page():
    # no-cache: after an update the browser always gets the new admin (no Ctrl+F5 needed)
    return FileResponse(ROOT / "admin" / "admin.html", headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- summary

# AI texts of calls on the site that nobody has read yet
TEXT_WAITS = ("c.review='Approved' AND (coalesce(c.details_new,'')!='' OR coalesce(c.title_new,'')!='') "
              "AND c.status!='Closed' AND (coalesce(c.deadline,'')='' OR c.deadline>=date('now'))")


@app.get("/api/summary", dependencies=[Depends(auth)])
def summary(c=Depends(con)):
    reviews = {r["review"]: r["n"] for r in
               c.execute("SELECT review, count(*) n FROM calls GROUP BY review")}
    later = c.execute("SELECT count(*) FROM calls WHERE review='New' AND later_until>?",
                      (date.today().isoformat(),)).fetchone()[0]
    health = runner.source_health(c)
    return {
        "new": reviews.get("New", 0) - later, "later": later,
        "texts": c.execute(f"SELECT count(*) FROM calls c WHERE {TEXT_WAITS}").fetchone()[0], "approved": reviews.get("Approved", 0),
        "rejected": reviews.get("Rejected", 0),
        "sources": len(health),
        "sources_broken": sum(h["health"] == "broken" for h in health.values()),
        "sources_warning": sum(h["health"] == "warning" for h in health.values()),
        "running": RUN["running"],
        "last_run": c.execute("SELECT max(finished) FROM runs").fetchone()[0],
        "model": config.OLLAMA_MODEL, "engine": config.EXTRACT_ENGINE,
        "items_auto": c.execute("SELECT count(*) FROM items WHERE review='Auto'").fetchone()[0],
        "cost": costs(c),
        "schedule": schedule(c),
    }


class SettingsIn(BaseModel):
    monthly_budget_eur: float


def _settings_file():
    return config.DATA_DIR / "settings.env"


@app.get("/api/settings", dependencies=[Depends(auth)])
def get_settings(c=Depends(con)):
    """The cost meter: this month's total against the limit, per source and per day."""
    from pipeline import budget
    month = budget.month_start()
    by_source = [dict(r) for r in c.execute(
        "SELECT source, round(sum(cost_usd), 4) usd, count(*) runs FROM runs WHERE started >= ? "
        "AND cost_usd > 0 GROUP BY source ORDER BY usd DESC LIMIT 12", (month,))]
    by_day = [dict(r) for r in c.execute(
        "SELECT substr(started, 1, 10) day, round(sum(cost_usd), 4) usd FROM runs WHERE started >= ? "
        "GROUP BY day ORDER BY day", (month,))]
    online = (config.DATA_DIR / "online.txt").exists()
    return {"budget": budget.status(c), "by_source": by_source, "by_day": by_day, "month": month,
            "model": config.OLLAMA_MODEL, "online": online, "costs": costs(c), "schedule": schedule(c)}


@app.post("/api/settings", dependencies=[Depends(auth)])
def save_settings(s: SettingsIn):
    """Change the monthly limit: here at once, in data/settings.env, and for
    the daily run on GitHub (a repository variable) when the site is online."""
    if not 0 <= s.monthly_budget_eur <= 500:
        raise HTTPException(400, "Give a limit between 0 and 500 euros (0 means no limit)")
    value = f"{s.monthly_budget_eur:g}"
    path = _settings_file()
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []
    lines = [l for l in lines if not l.strip().startswith("MONTHLY_BUDGET_EUR")]
    lines.append(f"MONTHLY_BUDGET_EUR={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    config.MONTHLY_BUDGET_EUR = float(s.monthly_budget_eur)
    github = None
    if (config.DATA_DIR / "online.txt").exists():
        import shutil
        import subprocess
        gh = shutil.which("gh")
        if gh:
            try:
                owner = subprocess.run([gh, "api", "user", "--jq", ".login"], capture_output=True,
                                       text=True, timeout=30).stdout.strip()
                r = subprocess.run([gh, "variable", "set", "MONTHLY_BUDGET_EUR", "-R", f"{owner}/opencalls",
                                    "--body", value], capture_output=True, text=True, timeout=30)
                github = r.returncode == 0
            except (OSError, subprocess.SubprocessError):
                github = False
        else:
            github = False
    return {"monthly_budget_eur": float(value), "github": github}


def schedule(c, now=None) -> list[dict]:
    """When the AI reads what: the daily run (Haiku reads the sources and the
    newsletter inbox), the search round (Claude searches the web), the weekly
    email. Times in Dutch time; the last time each ran, what it found and cost."""
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo
    from pipeline import zoektocht
    nl = ZoneInfo("Europe/Amsterdam")
    now = now or datetime.now(timezone.utc)
    hh, mm = (int(x) for x in config.DAILY_RUN_UTC.split(":"))
    nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if nxt <= now:
        nxt += timedelta(days=1)
    special = (zoektocht.SOURCE_NAME, "Newsletter inbox")
    last_day = c.execute("SELECT max(substr(started,1,10)) FROM runs WHERE source NOT IN (?,?)", special).fetchone()[0]
    daily = None
    if last_day:
        r = c.execute("SELECT min(started), max(finished), count(*), coalesce(sum(new),0), coalesce(sum(cost_usd),0) "
                      "FROM runs WHERE substr(started,1,10)=? AND source NOT IN (?,?)", (last_day, *special)).fetchone()
        daily = {"at": r[0], "until": r[1], "result": f"{r[2]} sources read · {r[3]} new", "usd": round(r[4], 4)}
    inbox = c.execute("SELECT started, new, cost_usd FROM runs WHERE source='Newsletter inbox' "
                      "ORDER BY started DESC LIMIT 1").fetchone()
    zt = c.execute("SELECT started, found, new, opened, cost_usd, error FROM runs WHERE source=? "
                   "ORDER BY started DESC LIMIT 1", (zoektocht.SOURCE_NAME,)).fetchone()
    nround = zoektocht.next_round(c, now.astimezone(nl).date())
    zt_at = datetime(nround.year, nround.month, nround.day, hh + 1, 0, tzinfo=timezone.utc)   # about an hour later
    kind, model = config.provider()
    model = ("Claude Haiku" if "haiku" in model else "Claude Sonnet" if "sonnet" in model else "Claude Opus"
             if "opus" in model else model) if kind == "anthropic" else f"{model} (local)"
    monday = now.astimezone(nl).date()
    while monday.weekday() != 0 or (monday == now.astimezone(nl).date() and now.astimezone(nl).hour >= 9):
        monday += timedelta(days=1)

    def loc(dt):
        return dt.astimezone(nl).isoformat(timespec="minutes")
    return [
        {"what": "Daily run", "who": f"{model} reads every source",
         "when": f"every day at {nxt.astimezone(nl):%H:%M}", "next": loc(nxt),
         "last": daily and daily["at"], "result": daily and daily["result"], "usd": daily and daily["usd"]},
        {"what": "Newsletter inbox", "who": f"{model} reads new newsletters",
         "when": "every day, at the start of the daily run" if config.IMAP_USER or inbox else "not set up (windows\\connect-inbox.bat)",
         "next": loc(nxt) if config.IMAP_USER or inbox else None,
         "last": inbox and inbox[0], "result": inbox and f"{inbox[1]} newsletters read", "usd": inbox and inbox[2]},
        {"what": "Search round", "who": f"{model} searches the web (agents)",
         "when": ("every Monday" if config.ZOEKTOCHT_EVERY_DAYS <= 7 else
                  f"every {round(config.ZOEKTOCHT_EVERY_DAYS / 7)} weeks on Monday")
                 + f", after the daily run · at most ${config.ZOEKTOCHT_MAX_USD:.2f} a round",
         "next": loc(zt_at),
         "last": zt and zt[0], "result": zt and (f"{zt[1]} found · {zt[2]} new · {zt[3]} searches" + (f" · error: {zt[5][:60]}" if zt[5] else "")),
         "usd": zt and zt[4]},
        {"what": "Weekly email", "who": "no AI", "when": "Mondays, after the daily run (when mail is set up)",
         "next": monday.isoformat(), "last": None, "result": None, "usd": None},
    ]


def costs(c) -> dict:
    """What the AI cost: today, the last 7 days, and all runs (US dollars)."""
    q = "SELECT coalesce(sum(cost_usd),0), coalesce(sum(tokens_in),0), coalesce(sum(tokens_out),0) FROM runs"
    out = {}
    for name, where in (("today", " WHERE started >= date('now')"),
                        ("week", " WHERE started >= date('now','-7 day')"),
                        ("month", " WHERE started >= date('now','start of month')"), ("all", "")):
        usd, tin, tout = c.execute(q + where).fetchone()
        out[name] = {"usd": round(usd, 4), "tokens_in": tin, "tokens_out": tout}
    from pipeline import budget
    out["budget"] = budget.status(c)
    return out


# ---------------------------------------------------------------- calls

LIST_COLS = ("c.key, c.title, c.organizer, c.type, c.deadline, c.deadline_text, c.status, "
             "c.review, c.found_via, c.confidence, c.notes, c.first_seen, c.updated, c.link, "
             "c.series, c.reject_reason, coalesce(nullif(c.title_new,''), c.listing_title) AS listing_title, c.later_until, p.source")
EDITABLE = {"title", "organizer", "type", "deadline", "deadline_text", "who_can_apply",
            "pays_artist", "entry_fee", "place", "link", "notes",
            "applicant", "years_min", "years_max", "max_age", "students_ok", "residence",
            "fields", "offers", "timing", "listing_title", "summary"}
NUMBERS = {"years_min", "years_max", "max_age"}
REASONS = ["event or workshop", "old edition", "not for artists", "duplicate", "other"]


@app.get("/api/calls", dependencies=[Depends(auth)])
def list_calls(review: str = "New", q: str = "", c=Depends(con)):
    sql, args = f"SELECT {LIST_COLS} FROM calls c LEFT JOIN pages p ON p.url=c.link WHERE 1=1", []
    today = date.today().isoformat()
    if review == "Later":                      # 'not sure yet', waiting to come back
        sql += " AND c.review='New' AND c.later_until>?"
        args.append(today)
    elif review == "New":                      # the queue: hide the ones put away for later
        sql += " AND c.review='New' AND coalesce(c.later_until,'')<=?"
        args.append(today)
    elif review == "Texts":                    # on the site, with new AI text to read
        sql += f" AND {TEXT_WAITS}"
    elif review != "All":
        sql += " AND c.review=?"
        args.append(review)
    if q:
        sql += " AND (c.title LIKE ? OR c.organizer LIKE ? OR c.found_via LIKE ? OR p.source LIKE ?)"
        args += [f"%{q}%"] * 4
    # open calls first (soonest deadline on top), then no date, then closed
    sql += (" ORDER BY CASE c.status WHEN 'Open' THEN 0 WHEN 'Check' THEN 1 ELSE 2 END,"
            " CASE c.status WHEN 'Closed' THEN '' ELSE c.deadline END, c.deadline DESC, c.title")
    from pipeline import dupes
    dup = dupes.candidates(c)
    return [dict(r, dup=len(dup.get(r["key"], []))) for r in c.execute(sql, args)]


@app.get("/api/calls/{key}", dependencies=[Depends(auth)])
def get_call(key: str, c=Depends(con)):
    row = c.execute("SELECT * FROM calls WHERE key=?", (key,)).fetchone()
    if row is None:
        raise HTTPException(404, "This call is no longer in the database")
    page = c.execute("SELECT page_text, last_checked, source FROM pages WHERE url=?",
                     (row["link"],)).fetchone()
    from pipeline import dupes
    dup_keys = dupes.candidates(c, key).get(key, [])
    duplicates = [dict(r) for r in c.execute(
        f"SELECT key, title, organizer, deadline, review, found_via, link FROM calls WHERE key IN "
        f"({','.join('?' * len(dup_keys))})", dup_keys)] if dup_keys else []
    rounds = [dict(r) for r in c.execute(
        "SELECT key, title, deadline, status, review FROM calls WHERE series=? AND key!=? "
        "AND coalesce(series,'')!='' ORDER BY deadline DESC", (row["series"], key))]
    # what waits for approval is what you see in the form; the site has the old text
    waiting = details.load(row, "details_new")
    return {**dict(row), "details": waiting or details.load(row),
            "listing_title": row["title_new"] or row["listing_title"],
            "text_waits": bool(waiting or row["title_new"]),
            "text_live": bool(details.load(row)),
            "page_text": (page["page_text"] if page else None) or "",
            "page_checked": page["last_checked"] if page else None,
            "source": page["source"] if page else None,
            "rounds": rounds, "reasons": REASONS, "duplicates": duplicates}


class CallEdit(BaseModel):
    review: str | None = None
    reason: str | None = None
    later: str | None = None       # '1w' '2w' '1m' '3m' 'before' (a week before the deadline), '' = back now
    fields: dict[str, str | int | bool | None] = {}
    texts_read: bool = False       # you approve with the AI's texts in front of you: they may go on the site
    details: dict | None = None    # the whole block for the call's page, after you changed it


LATER = {"1w": 7, "2w": 14, "1m": 30, "3m": 91}


def later_date(choice: str, deadline: str | None, today: date | None = None) -> str | None:
    """The day a 'not sure yet' call comes back into the New queue."""
    today = today or date.today()
    if choice == "":
        return None
    if choice == "before":
        try:
            back = date.fromisoformat((deadline or "")[:10]) - timedelta(days=7)
        except ValueError:
            raise HTTPException(400, "This call has no deadline; pick a number of weeks instead")
        if back <= today:
            raise HTTPException(400, "The deadline is less than a week away; decide now")
        return back.isoformat()
    if choice not in LATER:
        raise HTTPException(400, "Later must be 1w, 2w, 1m, 3m or before")
    return (today + timedelta(days=LATER[choice])).isoformat()


@app.patch("/api/calls/{key}", dependencies=[Depends(auth)])
def edit_call(key: str, edit: CallEdit, c=Depends(con)):
    row = c.execute("SELECT * FROM calls WHERE key=?", (key,)).fetchone()
    if row is None:
        raise HTTPException(404, "This call is no longer in the database")
    sets = {}
    for k, v in edit.fields.items():
        if k not in EDITABLE:
            raise HTTPException(400, f"'{k}' cannot be edited")
        if k in NUMBERS or k == "students_ok":
            if v in (None, ""):
                v = None
            else:
                try:
                    v = int(v)
                except (TypeError, ValueError):
                    raise HTTPException(400, f"{k.replace('_', ' ')} must be a number")
            if v != row[k]:
                sets[k] = v
            continue
        v = ("" if v is None else str(v)).strip()
        if k == "deadline" and v and not checks.safe_date(v):
            raise HTTPException(400, "Deadline must be a date like 2027-07-01, or empty")
        if k == "listing_title" and len(v) > 90:
            raise HTTPException(400, "Keep the site title under 90 characters")
        if k == "title" and len(v) < 4:
            raise HTTPException(400, "A title needs at least 4 characters")
        if v != (row[k] or ""):
            sets[k] = v
    if "deadline" in sets:
        sets["status"] = db.status_for(sets["deadline"])
    if edit.review is not None:
        if edit.review not in ("New", "Approved", "Rejected"):
            raise HTTPException(400, "Review must be New, Approved or Rejected")
        sets["review"] = edit.review
        sets["reject_reason"] = (edit.reason or "other") if edit.review == "Rejected" else None
        if edit.review != "New":
            sets["later_until"] = None          # decided: no longer waiting
    if edit.later is not None:
        if (edit.review or row["review"]) != "New":
            raise HTTPException(400, "Only calls still to review can be put away for later")
        sets["later_until"] = later_date(edit.later, sets.get("deadline", row["deadline"]))
    if edit.details is not None:
        clean_details = details.tidy(edit.details)
        if clean_details != (details.load(row, "details_new") or details.load(row)):
            sets.update(details=json.dumps(clean_details, ensure_ascii=False), details_hand=1,
                        details_new=None, text_ok=db.now())
    if edit.texts_read and edit.review == "Approved":
        if row["details_new"] and "details" not in sets:
            sets.update(details=row["details_new"], details_new=None, text_ok=db.now())
        if row["title_new"] and "listing_title" not in edit.fields:
            sets.update(listing_title=row["title_new"], title_new=None, text_ok=db.now())
    if "listing_title" in edit.fields:
        sets.update(title_new=None, text_ok=db.now())      # your own title
    if sets:
        sets["updated"] = db.now()
        c.execute(f"UPDATE calls SET {','.join(f'{k}=?' for k in sets)} WHERE key=?",
                  [*sets.values(), key])
        c.commit()
    return get_call(key, c)


# ---------------------------------------------------------------- adding by hand

HAND = "Added by hand"      # the 'source' of pages you added yourself


class AddReadIn(BaseModel):
    url: str = ""
    text: str = ""          # pasted text (a newsletter, a post), instead of opening the link


@app.post("/api/add/read", dependencies=[Depends(auth)])
def add_read(a: AddReadIn, c=Depends(con)):
    """Open a page you found (or take pasted text) and let the AI suggest what
    is on it. Nothing is saved yet: you check the suggestion first."""
    from pipeline import ai, clean, checks, budget
    from pipeline.fetch import Fetcher
    global _fetcher
    if budget.reached(c):
        raise HTTPException(429, "The monthly limit for reading is reached. Fill in the form yourself, "
                                     "or raise MONTHLY_BUDGET_EUR in data/settings.env.")
    url, text, title = a.url.strip(), a.text.strip(), ""
    if url and not url.startswith(("http://", "https://")):
        raise HTTPException(400, "The link must start with http:// or https://")
    if not url and not text:
        raise HTTPException(400, "Give a link, or paste the text")
    if not text:
        _fetcher = _fetcher or Fetcher(delay=1.0)
        try:
            res = _fetcher.get(url)
        except PermissionError:
            raise HTTPException(403, "This site asks programs not to read its pages. "
                                     "Paste the text instead, or fill in the form yourself.")
        except Exception as e:
            raise HTTPException(502, f"The page could not be opened ({type(e).__name__}). "
                                     "Paste the text instead, or fill in the form yourself.")
        title, text = clean.to_text(res.body, res.content_type, res.url)
        url = res.url
    found, message = [], ""
    try:
        items = ai.read_page(url or "pasted text", title, text)
        ai.take_usage()
    except ai.AIError as e:
        items, message = [], f"The AI could not read it ({e}). Fill in the form yourself."
    for it in items:
        if it.get("kind") == "opportunity":
            row = checks.check(it, {"name": HAND, "place": ""}, url, page_text=text, trust=True)
        else:
            row = checks.check_item(it, {"name": HAND, "place": ""}, url, page_text=text) or \
                {k: it.get(k) or "" for k in ("title", "organizer", "venue", "place", "starts",
                                               "ends", "time_text", "summary", "evidence")}
        if row:
            found.append({**row, "kind": it.get("kind") or "opportunity"})
    found.sort(key=lambda r: r["kind"] != "opportunity")
    if not found and not message:
        message = "The AI found nothing it was sure of. Fill in the form yourself."
    return {"url": url, "title": title, "text": text[:60000], "found": found, "message": message}


class AddIn(BaseModel):
    kind: str = "opportunity"
    fields: dict
    review: str = "Approved"     # or New, to look at it later in Review
    watch: bool = False          # also watch this page for new rounds
    text: str = ""               # the page text, kept for the review panel


@app.post("/api/add", dependencies=[Depends(auth)])
def add_by_hand(a: AddIn, c=Depends(con)):
    from pipeline import checks
    f = {k: (v.strip() if isinstance(v, str) else v) for k, v in a.fields.items()}
    title, link = f.get("title") or "", f.get("link") or ""
    if len(title) < 4:
        raise HTTPException(400, "Give it a title")
    if link and not link.startswith(("http://", "https://")):
        raise HTTPException(400, "The link must start with http:// or https://")
    if a.review not in ("Approved", "New"):
        raise HTTPException(400, "Review must be Approved or New")
    if a.kind == "opportunity":
        if not f.get("organizer"):
            raise HTTPException(400, "Give the organiser")
        row = checks.check(f, {"name": HAND, "place": ""}, link, page_text=a.text or None, trust=True)
        if row is None:
            raise HTTPException(400, "Give it a title")
        if f.get("timing") in ("deadline", "rolling", "recurring"):
            row["timing"] = f["timing"]
        for k in ("fields", "offers"):
            if isinstance(f.get(k), str):
                row[k] = f[k]
        row["found_via"] = checks.domain(link) if link else "added by hand"
        row["notes"] = " · ".join(filter(None, ["added by you", f.get("notes") or "", row["notes"]]))
        row["confidence"] = None
        old = c.execute("SELECT key, review FROM calls WHERE key=?", (row["key"],)).fetchone()
        if old is not None and old["review"] != "Rejected":
            raise HTTPException(409, f"This call is already in the database ({old['review'].lower()}).")
        if old is not None:
            c.execute("DELETE FROM calls WHERE key=?", (row["key"],))   # you rejected it before; now you add it
        db.save_call(c, row)
        c.execute("UPDATE calls SET review=?, updated=? WHERE key=?", (a.review, db.now(), row["key"]))
        key = row["key"]
    elif a.kind in ITEM_KINDS:
        key = a.kind + ": " + checks.dedupe_key(title, f.get("organizer") or "")
        if c.execute("SELECT 1 FROM items WHERE key=?", (key,)).fetchone():
            raise HTTPException(409, "This is already in the database.")
        item = {k: f.get(k) or "" for k in ("title", "organizer", "venue", "place", "starts", "ends",
                                            "time_text", "summary", "evidence")}
        item.update(key=key, kind=a.kind, link=link, found_via=checks.domain(link) if link else "added by hand",
                    notes="added by you")
        db.save_item(c, item)
        c.execute("UPDATE items SET review='Approved' WHERE key=?", (key,))
    else:
        raise HTTPException(400, f"Kind must be opportunity or one of: {', '.join(ITEM_KINDS)}")
    if link and a.text and db.page(c, link) is None:
        # keep the text, so the review panel can show what the page said
        db.save_page(c, link, source=HAND, title_hint=title, relevant=0,
                     page_text=a.text[:60000], last_checked=db.now())
    watched = None
    if a.watch and link:
        have = c.execute("SELECT name FROM sources WHERE url=?", (link,)).fetchone()
        if have:
            watched = have["name"]
        else:
            base = (f.get("organizer") or checks.domain(link)) + ": " + title
            name, n = base[:80], 2
            while c.execute("SELECT 1 FROM sources WHERE name=?", (name,)).fetchone():
                name, n = f"{base[:76]} ({n})", n + 1
            c.execute("INSERT INTO sources (name,url,place,active,js,notes,managed,added,kind) "
                      "VALUES (?,?,?,1,0,?,'admin',?,'page')",
                      (name, link, f.get("place") or "", "added by hand: watched for new rounds", db.now()))
            watched = name
        if db.page(c, link) is not None:
            c.execute("UPDATE pages SET source=? WHERE url=? AND source=?", (watched, link, HAND))
    c.commit()
    _hosts["at"] = 0.0                       # the page panel may show this site now
    return {"key": key, "kind": a.kind, "watching": watched}


class MergeIn(BaseModel):
    into: str


@app.post("/api/calls/{key}/merge", dependencies=[Depends(auth)])
def merge_call(key: str, m: MergeIn, c=Depends(con)):
    """Two entries for the same call: keep `into`, this one becomes a duplicate."""
    from pipeline import dupes
    try:
        dupes.merge(c, key, m.into, db.now())
    except KeyError:
        raise HTTPException(404, "Both calls must still be in the database")
    c.commit()
    return dict(c.execute("SELECT * FROM calls WHERE key=?", (m.into,)).fetchone())


class BulkIn(BaseModel):
    review: str
    reason: str | None = None
    link: str | None = None        # every new call from this page
    source: str | None = None      # every new call from this source


@app.post("/api/calls/bulk", dependencies=[Depends(auth)])
def bulk_review(b: BulkIn, c=Depends(con)):
    """Decide on many calls at once: only calls still waiting (New) change."""
    if b.review not in ("Approved", "Rejected"):
        raise HTTPException(400, "Review must be Approved or Rejected")
    if bool(b.link) == bool(b.source):
        raise HTTPException(400, "Give either a page (link) or a source")
    where = ("link=?", b.link) if b.link else \
        ("link IN (SELECT url FROM pages WHERE source=?)", b.source)
    reason = (b.reason or "other") if b.review == "Rejected" else None
    n = c.execute(f"UPDATE calls SET review=?, reject_reason=?, updated=? "
                  f"WHERE review='New' AND {where[0]}",
                  (b.review, reason, db.now(), where[1])).rowcount
    c.commit()
    return {"changed": n}


# ---------------------------------------------------------------- moving between categories
# The old row stays, hidden (Rejected, "moved to ..."), so the next run does not
# add it back in its old place; a new row is made in the right place.

ITEM_KINDS = ["exhibition", "event", "paid_work", "studio_space", "news", "result"]


class MoveIn(BaseModel):
    kind: str          # "opportunity" or one of ITEM_KINDS


@app.post("/api/calls/{key}/move", dependencies=[Depends(auth)])
def move_call(key: str, m: MoveIn, c=Depends(con)):
    """A call that is really an exhibition, event, job ...: becomes an item."""
    from pipeline.checks import dedupe_key
    row = c.execute("SELECT * FROM calls WHERE key=?", (key,)).fetchone()
    if row is None:
        raise HTTPException(404, "This call is no longer in the database")
    if m.kind not in ITEM_KINDS:
        raise HTTPException(400, f"Move to one of: {', '.join(ITEM_KINDS)}")
    new_key = m.kind + ": " + dedupe_key(row["title"], row["organizer"])
    item = {"key": new_key, "kind": m.kind, "title": row["title"], "organizer": row["organizer"],
            "place": row["place"], "link": row["link"], "found_via": row["found_via"],
            "evidence": row["evidence"], "time_text": row["deadline_text"] or "",
            "starts": row["deadline"] if m.kind in ("event", "exhibition") else "",
            "ends": row["deadline"] if m.kind == "event" else "",
            "review": "Approved", "notes": "moved here from the calls by you"}
    if c.execute("SELECT 1 FROM items WHERE key=?", (new_key,)).fetchone():
        c.execute("UPDATE items SET review='Approved', updated=? WHERE key=?", (db.now(), new_key))
    else:
        db.save_item(c, item)
        c.execute("UPDATE items SET review='Approved' WHERE key=?", (new_key,))
    c.execute("UPDATE calls SET review='Rejected', reject_reason=?, updated=? WHERE key=?",
              (f"moved to {m.kind.replace('_', ' ')}", db.now(), key))
    c.commit()
    return {"moved_to": m.kind, "key": new_key}


@app.post("/api/items/{key}/move", dependencies=[Depends(auth)])
def move_item(key: str, m: MoveIn, c=Depends(con)):
    """An item that is really an open call goes to the review queue; an item of
    the wrong kind gets the right kind."""
    from pipeline.checks import dedupe_key, series_key
    row = c.execute("SELECT * FROM items WHERE key=?", (key,)).fetchone()
    if row is None:
        raise HTTPException(404, "This item is no longer in the database")
    if m.kind != "opportunity" and m.kind not in ITEM_KINDS:
        raise HTTPException(400, "Unknown kind")
    if m.kind == row["kind"]:
        return {"moved_to": m.kind, "key": key}
    if m.kind == "opportunity":
        new_key = dedupe_key(row["title"], row["organizer"])
        old = c.execute("SELECT review FROM calls WHERE key=?", (new_key,)).fetchone()
        if old:
            c.execute("UPDATE calls SET review='New', reject_reason=NULL, updated=? WHERE key=?",
                      (db.now(), new_key))
        else:
            db.save_call(c, {"key": new_key, "title": row["title"], "organizer": row["organizer"],
                             "type": "open call", "deadline": "", "deadline_text": row["time_text"] or "",
                             "place": row["place"], "link": row["link"], "found_via": row["found_via"],
                             "evidence": row["evidence"], "status": "Check", "confidence": 1.0,
                             "notes": f"moved here from {row['kind'].replace('_', ' ')} by you: fill in the deadline",
                             "series": series_key(row["title"], row["organizer"])})
    else:
        new_key = m.kind + ": " + key.split(": ", 1)[-1]
        if not c.execute("SELECT 1 FROM items WHERE key=?", (new_key,)).fetchone():
            item = {k: row[k] for k in row.keys() if k not in ("first_seen", "updated")}
            item.update(key=new_key, kind=m.kind, review="Approved",
                        notes=f"moved here from {row['kind'].replace('_', ' ')} by you")
            db.save_item(c, item)
        c.execute("UPDATE items SET review='Approved', updated=? WHERE key=?", (db.now(), new_key))
    c.execute("UPDATE items SET review='Rejected', notes=?, updated=? WHERE key=?",
              (f"moved to {m.kind.replace('_', ' ')}", db.now(), key))
    c.commit()
    return {"moved_to": m.kind, "key": new_key}


# ---------------------------------------------------------------- items (things to visit, work, studios)

@app.get("/api/items", dependencies=[Depends(auth)])
def list_items(kind: str = "", review: str = "", q: str = "", c=Depends(con)):
    sql, args = ("SELECT i.*, p.source FROM items i LEFT JOIN pages p ON p.url=i.link "
                 "WHERE 1=1"), []
    if kind:
        sql += " AND i.kind=?"; args.append(kind)
    if review:
        sql += " AND i.review=?"; args.append(review)
    if q:
        sql += " AND (i.title LIKE ? OR i.organizer LIKE ? OR i.venue LIKE ? OR i.place LIKE ?)"
        args += [f"%{q}%"] * 4
    sql += " ORDER BY coalesce(nullif(i.starts,''), nullif(i.ends,''), '9999'), i.title LIMIT 500"
    rows = [dict(r) for r in c.execute(sql, args)]
    counts = {r["kind"]: r["n"] for r in c.execute(
        "SELECT kind, count(*) n FROM items WHERE review!='Rejected' GROUP BY kind")}
    return {"items": rows, "counts": counts}


class ItemEdit(BaseModel):
    review: str


@app.patch("/api/items/{key}", dependencies=[Depends(auth)])
def edit_item(key: str, e: ItemEdit, c=Depends(con)):
    if e.review not in ("Auto", "Approved", "Rejected"):
        raise HTTPException(400, "Review must be Auto, Approved or Rejected")
    n = c.execute("UPDATE items SET review=?, updated=? WHERE key=?",
                  (e.review, db.now(), key)).rowcount
    c.commit()
    if not n:
        raise HTTPException(404, "This item is no longer in the database")
    return dict(c.execute("SELECT * FROM items WHERE key=?", (key,)).fetchone())


# ---------------------------------------------------------------- the page itself, in the review panel

_page_cache: dict[str, tuple[float, object]] = {}
_fetcher = None
_hosts = {"at": 0.0, "hosts": set()}


def _known_hosts(c) -> set[str]:
    """Sites the program reads: pages on them may be browsed in the panel."""
    import time
    import urllib.parse
    if time.time() - _hosts["at"] > 300:
        hosts = set()
        for (u,) in c.execute("SELECT url FROM sources UNION SELECT url FROM pages "
                              "UNION SELECT link FROM calls UNION SELECT link FROM items"):
            h = urllib.parse.urlsplit(u or "").netloc.lower()
            if h:
                hosts.add(h.removeprefix("www."))
        _hosts.update(at=time.time(), hosts=hosts)
    return _hosts["hosts"]


def _rewrite_links(html: str, page_url: str, hosts: set[str], admin: str = "") -> str:
    """Links to the same sites open in the panel (through /api/page); links
    elsewhere open in a new tab."""
    import html as h
    import re
    import urllib.parse

    def fix(m):
        before, quote, href = m.group(1), m.group(2), h.unescape(m.group(3)).strip()
        if not href or href.lower().startswith(("mailto:", "tel:", "javascript:", "data:")):
            return m.group(0)
        absolute = urllib.parse.urljoin(page_url, href)
        parts = urllib.parse.urlsplit(absolute)
        if parts.scheme not in ("http", "https"):
            return m.group(0)
        if parts.netloc.lower().removeprefix("www.") in hosts:
            # the admin's full address: the page's own <base> would send a
            # plain /api/page link to the outside site
            target = admin.rstrip("/") + "/api/page?" + urllib.parse.urlencode({"url": absolute.split("#")[0]})
            if parts.fragment:
                target += "#" + parts.fragment
            return f'{before}{quote}{h.escape(target)}{quote} target="_self"'
        return f'{before}{quote}{h.escape(absolute)}{quote} target="_blank" rel="noopener"'
    return re.sub(r"(<a\b[^>]*?\bhref\s*=\s*)([\"'])(.*?)\2", fix, html, flags=re.I | re.S)
# Shown inside the admin: no scripts, no access to the admin, links open in a new tab.
FRAME_CSP = "sandbox allow-popups allow-popups-to-escape-sandbox"


def _note(text: str, url: str = "") -> HTMLResponse:
    link = f'<p><a href="{url}" target="_blank" rel="noopener">Open it in a new tab</a></p>' if url else ""
    return HTMLResponse(f"<!DOCTYPE html><meta charset=utf-8><body style='font:14px/1.5 system-ui;"
                        f"color:#6f6f73;padding:24px'><p>{text}</p>{link}</body>",
                        headers={"Content-Security-Policy": FRAME_CSP})


def _mark(html: str, quote: str) -> str:
    """Wrap the first place the quote appears in the page in <mark id=oc-mark>."""
    import html as h
    import re
    quote = re.sub(r"\s+", " ", quote or "").strip().strip('"')
    for q in (quote, h.escape(quote, quote=False), quote[:60], h.escape(quote[:60], quote=False)):
        if len(q) < 12:
            continue
        # spaces in the page may be newlines or several spaces
        pat = re.compile(r"\s+".join(re.escape(w) for w in q.split(" ")), re.I)
        m = pat.search(html)
        if m:
            return html[:m.start()] + '<mark id="oc-mark">' + m.group(0) + "</mark>" + html[m.end():]
    return html


@app.get("/api/page", include_in_schema=False, dependencies=[Depends(auth)])
def show_page(request: Request, url: str, mark: str = "", c=Depends(con)):
    """The original page, fetched once (politely, robots.txt respected) and
    shown inside the review panel. Only addresses already in the database."""
    import time
    global _fetcher
    if not url.startswith(("http://", "https://")):
        raise HTTPException(400, "Not a web address")
    import urllib.parse
    hosts = _known_hosts(c)
    if urllib.parse.urlsplit(url).netloc.lower().removeprefix("www.") not in hosts:
        _hosts["at"] = 0.0                    # maybe a source was just added: look again
        hosts = _known_hosts(c)
        if urllib.parse.urlsplit(url).netloc.lower().removeprefix("www.") not in hosts:
            raise HTTPException(404, "Only pages on the sites the program reads can be shown here")
    hit = _page_cache.get(url)
    if hit and time.time() - hit[0] < 900:
        res = hit[1]
    else:
        from pipeline.fetch import Fetcher
        _fetcher = _fetcher or Fetcher(delay=1.0)
        try:
            res = _fetcher.get(url)
        except PermissionError:
            return _note("This site asks programs not to open its pages, so it is not shown here.", url)
        except Exception as e:                     # offline, timeout, 404 ...
            return _note(f"The page could not be loaded ({type(e).__name__}).", url)
        _page_cache[url] = (time.time(), res)
    ctype = (res.content_type or "").lower()
    if "pdf" in ctype or url.lower().endswith(".pdf"):
        return Response(res.body, media_type="application/pdf")
    if "html" not in ctype and ctype:
        return _note("This is not a web page that can be shown here.", url)
    import re
    charset = re.search(r"charset=([\w-]+)", ctype)
    html = res.body.decode(charset.group(1) if charset else "utf-8", "replace")
    html = re.sub(r"<script\b.*?</script>", "", html, flags=re.S | re.I)
    html = _rewrite_links(html, res.url, hosts, str(request.base_url))
    base = (f'<base href="{res.url}">'
            '<style>#oc-mark{background:#fff1a8;outline:2px solid #e5b45a;scroll-margin:40vh}</style>')
    html = re.sub(r"<head[^>]*>", lambda m: m.group(0) + base, html, count=1, flags=re.I) \
        if re.search(r"<head[^>]*>", html, re.I) else base + html
    return HTMLResponse(_mark(html, mark), headers={"Content-Security-Policy": FRAME_CSP,
                                                    "Referrer-Policy": "no-referrer"})


# ---------------------------------------------------------------- sources

@app.get("/api/sources", dependencies=[Depends(auth)])
def list_sources(c=Depends(con)):
    from pipeline import coverage
    missed = coverage.missed(c)
    return [dict(s, missed=len(missed.get(s["name"], []))) for s in runner.source_health(c).values()]


@app.get("/api/sources/suggestions", dependencies=[Depends(auth)])
def source_suggestions(c=Depends(con)):
    """Organisations that keep turning up but are not sources yet."""
    from pipeline import scout
    return scout.suggestions(c)


class DismissIn(BaseModel):
    host: str


@app.post("/api/sources/suggestions/dismiss", dependencies=[Depends(auth)])
def dismiss_suggestion(d: DismissIn, c=Depends(con)):
    from pipeline import scout
    scout.dismiss(c, d.host.strip().lower(), db.now())
    c.commit()
    return {"ok": True}


# ---------------------------------------------------------------- newsletters

@app.get("/api/newsletters", dependencies=[Depends(auth)])
def list_newsletters(c=Depends(con)):
    """Newsletters to subscribe to by hand, with the inbox address to use."""
    from pipeline import newsletters
    if newsletters.seed(c, db.now()):
        c.commit()
    return {"address": config.IMAP_USER, "items": newsletters.listing(c)}


class LetterIn(BaseModel):
    id: str
    status: str


@app.post("/api/newsletters/status", dependencies=[Depends(auth)])
def newsletter_status(d: LetterIn, c=Depends(con)):
    from pipeline import newsletters
    try:
        ok = newsletters.set_status(c, d.id, d.status, db.now())
    except ValueError:
        raise HTTPException(400, "status must be todo, subscribed or skip")
    if not ok:
        raise HTTPException(404, "No such newsletter")
    c.commit()
    return {"ok": True}


@app.get("/api/sources/{name}/coverage", dependencies=[Depends(auth)])
def source_coverage(name: str, q: str = "", c=Depends(con)):
    """What the program sees of a site: numbers, missed calls, and the pages
    it decided not to read, so you can point it at one."""
    from pipeline import coverage
    if not c.execute("SELECT 1 FROM sources WHERE name=?", (name,)).fetchone():
        raise HTTPException(404, f"No source called {name}")
    sql = ("SELECT url, title_hint, via, lastmod, swept, pinned FROM pages WHERE source=? AND relevant=0 "
           "AND pinned IS NULL")
    args = [name]
    if q:
        sql += " AND (url LIKE ? OR title_hint LIKE ?)"
        args += [f"%{q}%"] * 2
    no = [dict(r) for r in c.execute(sql + " ORDER BY coalesce(lastmod,first_seen) DESC LIMIT 150", args)]
    pinned = [dict(r) for r in c.execute(
        "SELECT url, title_hint, pinned FROM pages WHERE source=? AND pinned IS NOT NULL ORDER BY pinned_at DESC",
        (name,))]
    return {**coverage.report(c, name), "no_pages": no, "pinned_pages": pinned}


class PinIn(BaseModel):
    url: str
    read: bool | None = None      # True: always read it, False: never, None: let the program decide


@app.post("/api/pages/pin", dependencies=[Depends(auth)])
def pin_page(p: PinIn, c=Depends(con)):
    if db.page(c, p.url) is None:
        raise HTTPException(404, "The program does not know that page")
    if p.read is None:
        c.execute("UPDATE pages SET pinned=NULL, pinned_at=? WHERE url=?", (db.now(), p.url))
    elif p.read:
        # read on the next run, from scratch
        c.execute("UPDATE pages SET pinned=1, pinned_at=?, relevant=1, content_hash=NULL, etag=NULL, "
                  "last_modified=NULL WHERE url=?", (db.now(), p.url))
    else:
        c.execute("UPDATE pages SET pinned=0, pinned_at=?, relevant=0 WHERE url=?", (db.now(), p.url))
    c.commit()
    return dict(db.page(c, p.url))


class SourceIn(BaseModel):
    name: str
    url: str
    place: str = ""
    js: bool = False
    notes: str = ""


@app.post("/api/sources", dependencies=[Depends(auth)])
def add_source(s: SourceIn, c=Depends(con)):
    name, url = s.name.strip(), s.url.strip()
    if not name:
        raise HTTPException(400, "Give the source a name")
    if not url.startswith(("http://", "https://")):
        raise HTTPException(400, "The address must start with http:// or https://")
    if c.execute("SELECT 1 FROM sources WHERE name=?", (name,)).fetchone():
        raise HTTPException(409, f"There is already a source called {name}")
    c.execute("INSERT INTO sources (name,url,place,active,js,notes,managed,added) "
              "VALUES (?,?,?,?,?,?,'admin',?)",
              (name, url, s.place.strip(), 1, int(s.js), s.notes.strip(), db.now()))
    c.commit()
    return runner.source_health(c)[name]


class SourceEdit(BaseModel):
    url: str | None = None
    place: str | None = None
    active: bool | None = None
    js: bool | None = None
    notes: str | None = None


@app.patch("/api/sources/{name}", dependencies=[Depends(auth)])
def edit_source(name: str, e: SourceEdit, c=Depends(con)):
    if not c.execute("SELECT 1 FROM sources WHERE name=?", (name,)).fetchone():
        raise HTTPException(404, f"No source called {name}")
    sets = {k: (int(v) if isinstance(v, bool) else v.strip())
            for k, v in e.model_dump().items() if v is not None}
    if "url" in sets and not sets["url"].startswith(("http://", "https://")):
        raise HTTPException(400, "The address must start with http:// or https://")
    if sets:
        sets["managed"] = "admin"          # sources.csv no longer overrides it
        c.execute(f"UPDATE sources SET {','.join(f'{k}=?' for k in sets)} WHERE name=?",
                  [*sets.values(), name])
        c.commit()
    return runner.source_health(c)[name]


class SourcesBulk(BaseModel):
    names: list[str]
    active: bool


@app.post("/api/sources/bulk", dependencies=[Depends(auth)])
def bulk_sources(b: SourcesBulk, c=Depends(con)):
    """Switch a group of sources on or off at once (e.g. a whole province)."""
    n = 0
    for name in b.names:
        n += c.execute("UPDATE sources SET active=?, managed='admin' WHERE name=? AND active!=?",
                       (int(b.active), name, int(b.active))).rowcount
    c.commit()
    return {"changed": n}


# ---------------------------------------------------------------- runs

RUN = {"running": False, "lines": [], "started": None, "finished": None,
       "result": None, "only": None}
_run_lock = threading.Lock()


def _log(line: str):
    stamp = datetime.now().strftime("%H:%M:%S")
    RUN["lines"].append(f"{stamp}  {line}")
    del RUN["lines"][:-500]


def _do_run(only: str | None):
    try:
        res = runner.run_all(SETTINGS["db_path"], SETTINGS["sources_csv"], only=only,
                             delay=SETTINGS["delay"], log=_log)
        new = sum(r["new"] for r in res)
        upd = sum(r["updated"] for r in res)
        RUN["result"] = f"Done: {new} new calls and {upd} updated, from {len(res)} sources"
    except runner.OllamaDown as e:
        RUN["result"] = str(e)
    except Exception as e:
        RUN["result"] = f"Stopped: {type(e).__name__}: {e}"
    finally:
        _log(RUN["result"])
        RUN["running"] = False
        RUN["finished"] = db.now()


class RunIn(BaseModel):
    source: str | None = None


@app.post("/api/run", dependencies=[Depends(auth)])
def start_run(r: RunIn):
    with _run_lock:
        if RUN["running"]:
            raise HTTPException(409, "A run is already going")
        if GATE["syncing"]:
            raise HTTPException(409, "Syncing with GitHub, try again in a moment")
        RUN.update(running=True, lines=[], started=db.now(), finished=None,
                   result=None, only=r.source)
    _log(f"Run started ({r.source or 'all active sources'}), model {config.OLLAMA_MODEL}")
    threading.Thread(target=_do_run, args=(r.source,), daemon=True).start()
    return run_status()


@app.get("/api/run", dependencies=[Depends(auth)])
def run_status():
    return {k: RUN[k] for k in ("running", "started", "finished", "result", "only")} | \
        {"lines": RUN["lines"][-300:]}


@app.get("/api/runs", dependencies=[Depends(auth)])
def run_history(c=Depends(con)):
    return {"runs": [dict(r) for r in c.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 80")],
            "cost": costs(c), "model": config.OLLAMA_MODEL}


# ---------------------------------------------------------------- publishing

@app.post("/api/export", dependencies=[Depends(auth)])
def export_site(c=Depends(con)):
    path = ROOT / "frontend" / "calls.json"
    n = export.export_json(c, str(path))
    return {"written": n, "path": str(path.relative_to(ROOT))}


# ---------------------------------------------------------------- GitHub sync

class SyncIn(BaseModel):
    message: str | None = None


def _sync_settings():
    if not SETTINGS["data_dir"]:
        raise HTTPException(400, "Start the admin with --data to sync with GitHub")
    return Path(SETTINGS["data_dir"])


def _exclusive(fn):
    """Run fn with the database closed for everyone else."""
    with _gate:
        if GATE["syncing"]:
            raise HTTPException(409, "Already syncing")
        if RUN["running"]:
            raise HTTPException(409, "Wait until the run has finished, then sync")
        GATE["syncing"] = True
        if not _gate.wait_for(lambda: GATE["open_connections"] == 0, timeout=20):
            GATE["syncing"] = False
            raise HTTPException(409, "The database is busy, try again in a moment")
    try:
        return fn()
    except sync.SyncError as e:
        raise HTTPException(502, str(e))
    finally:
        with _gate:
            GATE["syncing"] = False


@app.get("/api/sync", dependencies=[Depends(auth)])
def sync_status():
    if not SETTINGS["data_dir"]:
        return {"enabled": False}
    out = {"enabled": True, "site": bool(SETTINGS["site_dir"]), "syncing": GATE["syncing"]}
    try:
        out |= sync.status(Path(SETTINGS["data_dir"]))
    except sync.SyncError as e:
        out["error"] = str(e)
    return out


@app.post("/api/sync", dependencies=[Depends(auth)])
def sync_now(body: SyncIn | None = None):
    data = _sync_settings()

    def go():
        r = sync.sync(data, role="human", message=(body and body.message) or "Admin: edits and reviews")
        c = db.connect(SETTINGS["db_path"])
        runner.sync_sources(c, SETTINGS["sources_csv"])     # sources.csv may be newer too
        c.close()
        return r
    return _exclusive(go)


@app.post("/api/publish", dependencies=[Depends(auth)])
def publish(body: SyncIn | None = None):
    data = _sync_settings()
    if not SETTINGS["site_dir"]:
        raise HTTPException(400, "Start the admin with --site to publish the website")

    def go():
        r = sync.sync(data, role="human", message="Admin: edits and reviews")
        p = sync.publish_site(data / sync.DB_NAME, Path(SETTINGS["site_dir"]), ROOT / "frontend",
                              message=(body and body.message) or "Update calls")
        return r | p
    return _exclusive(go)


@app.exception_handler(HTTPException)
def http_error(request: Request, exc: HTTPException):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code,
                        headers=getattr(exc, "headers", None))
