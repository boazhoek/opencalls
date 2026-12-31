"""Search round ("zoektocht"): Claude searches the web for open calls AND
grants that the daily run does not see, because their organisations are not
on the sources list yet.

Every two weeks on Monday, right after the daily run (see DUE_*). It asks
Claude Haiku with the web search and web fetch tools, once per region and
focus (calls / grants), so six questions a round. Everything found goes to
the review queue as "New", found via "zoektocht"; the program then opens each
link itself to check the deadline is really on the page. New organisations
show up in the admin as suggested sources.

The cost (tokens + $10 per 1000 searches) is recorded like any run and
counts towards the monthly limit. Nothing is ever submitted anywhere."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

from . import ai, budget, checks, clean, config, db

SOURCE_NAME = "Zoektocht (agents)"
LEADS_NAME = "Newsletter leads"        # its own name: it must not count as a search round
FINDS_DIR = Path(__file__).with_name("zoektocht_finds")
SEARCH_USD = 0.01                       # $10 per 1000 searches

REGIONS = [
    ("Gelderland, Overijssel en Utrecht",
     "Arnhem, Nijmegen, Apeldoorn, Ede, Zutphen, Doetinchem, Deventer, Enschede, Zwolle, Utrecht, Amersfoort"),
    ("Noord-Holland en Zuid-Holland",
     "Amsterdam, Haarlem, Hoorn, Alkmaar, Zaanstad, Rotterdam, Den Haag, Leiden, Delft"),
    ("heel Nederland (landelijke fondsen) en de overige provincies",
     "Mondriaan Fonds, Stimuleringsfonds, Cultuurfonds, Brabant, Limburg, Zeeland, Groningen, Friesland, Drenthe, Flevoland"),
]
FOCUS = [
    ("calls", "open calls, oproepen, residenties, prijzen en betaalde kunstopdrachten (ook kunst in de openbare ruimte)"),
    ("grants", "subsidies, beurzen, werkbijdragen, fondsen en regelingen voor individuele beeldend kunstenaars"),
]
TYPES = {"open call", "grant", "residency", "prize", "commission", "programme", "other"}

PROMPT = """Je zoekt kansen voor beeldend kunstenaars in Nederland. Vandaag is {today}.
Zoek naar: {focus}.
Gebied: {region} (denk aan {places}).

Werkwijze:
- Zoek in het Nederlands én Engels, met korte zoekopdrachten.
- Open de pagina van de organisatie zelf en neem feiten alleen daarvan over.
- Neem niets over van andere overzichtssites (zoals ArtConnect, TransArtists, opencalls.ai): zoek de organisatie zelf op.
- Alleen wat NU open is: deadline na {today}, of doorlopend (altijd aanvragen).
- Sla over: oude edities, publieksevenementen, cursussen, vacatures, en wat al op deze lijst staat:
{known}
- Doe nooit een aanmelding en vul geen formulieren in.

Geef aan het eind ALLEEN een JSON-lijst tussen <finds> en </finds>, maximaal 12 stuks, elk:
{{"title": "...", "organizer": "...", "summary": "één zin in het Nederlands, max 20 woorden: wat het is en wat je krijgt",
 "type": "open call|grant|residency|prize|commission", "deadline": "YYYY-MM-DD of null als doorlopend",
 "deadline_text": "zoals op de pagina, kort", "place": "plaats", "who_can_apply": "kort",
 "pays_artist": "vergoeding of budget, kort", "entry_fee": "kosten om mee te doen, of null",
 "applicant": "individual|collective|organisation|any", "link": "https://... de pagina van de call",
 "evidence": "letterlijk citaat van max 15 woorden van die pagina dat de deadline of 'open' laat zien",
 "confidence": 0.0-1.0}}
Geen resultaten? Geef <finds>[]</finds>."""


# ---------------------------------------------------------------- when

def last_round(con) -> str | None:
    r = con.execute("SELECT max(started) FROM runs WHERE source=?", (SOURCE_NAME,)).fetchone()
    return r[0] if r else None


def is_due(con, today: date) -> bool:
    """Mondays, when the last round is at least DAYS-1 days ago (so a run that
    started a bit later than last time still counts)."""
    if today.weekday() != 0:
        return False
    last = last_round(con)
    if not last:
        return True
    return (today - datetime.fromisoformat(last[:10]).date()).days >= config.ZOEKTOCHT_EVERY_DAYS - 1


def next_round(con, today: date) -> date:
    last = last_round(con)
    d = today if not last else max(today, datetime.fromisoformat(last[:10]).date()
                                    + timedelta(days=config.ZOEKTOCHT_EVERY_DAYS - 1))
    while d.weekday() != 0:
        d += timedelta(days=1)
    if d == today and last and last[:10] == today.isoformat():
        d += timedelta(days=7)
    return d


# ---------------------------------------------------------------- asking Claude

def _post(body: dict) -> dict:
    req = urllib.request.Request(config.ANTHROPIC_URL, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"content-type": "application/json", "anthropic-version": "2023-06-01",
                                          "x-api-key": ai._key("anthropic")})
    try:
        with urllib.request.urlopen(req, timeout=config.ZOEKTOCHT_TIMEOUT_SECONDS) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise ai.AIError(f"api.anthropic.com answered {e.code}: {e.read().decode('utf-8', 'replace')[:300]}") from None


TOOLS_NEW = [{"type": "web_search_20260318", "name": "web_search", "max_uses": 6,
              "user_location": {"type": "approximate", "country": "NL", "timezone": "Europe/Amsterdam"}},
             {"type": "web_fetch_20260318", "name": "web_fetch", "max_uses": 8, "max_content_tokens": 6000}]
TOOLS_OLD = [{"type": "web_search_20250305", "name": "web_search", "max_uses": 6,
              "user_location": {"type": "approximate", "country": "NL", "timezone": "Europe/Amsterdam"}},
             {"type": "web_fetch_20250910", "name": "web_fetch", "max_uses": 8, "max_content_tokens": 6000}]


def ask(prompt: str, model: str, post=_post) -> tuple[list[dict], dict]:
    """One search question. Returns (finds, usage) with usage =
    {tokens_in, tokens_out, searches}."""
    use = {"tokens_in": 0, "tokens_out": 0, "searches": 0}
    messages = [{"role": "user", "content": prompt}]
    tools = TOOLS_NEW
    text = ""
    for _ in range(6):                                     # pause_turn: carry on, a few times at most
        body = {"model": model, "max_tokens": 6000, "messages": messages, "tools": tools}
        try:
            data = post(body)
        except ai.AIError as e:
            if tools is TOOLS_NEW and " 400" in str(e) and "tool" in str(e).lower():
                tools = TOOLS_OLD                           # an older account: the first versions of the tools
                continue
            raise
        u = data.get("usage") or {}
        use["tokens_in"] += (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) \
            + (u.get("cache_creation_input_tokens") or 0)
        use["tokens_out"] += u.get("output_tokens") or 0
        use["searches"] += ((u.get("server_tool_use") or {}).get("web_search_requests") or 0)
        content = data.get("content") or []
        text += "".join(b.get("text", "") for b in content if b.get("type") == "text")
        if data.get("stop_reason") != "pause_turn":
            break
        messages = messages + [{"role": "assistant", "content": content}]
    return parse_finds(text), use


def parse_finds(text: str) -> list[dict]:
    m = re.search(r"<finds>(.*?)</finds>", text or "", re.S) or re.search(r"(\[\s*\{.*\}\s*\])", text or "", re.S)
    if not m:
        return []
    try:
        out = json.loads(m.group(1))
    except json.JSONDecodeError:
        return []
    return [f for f in out if isinstance(f, dict)] if isinstance(out, list) else []


# ---------------------------------------------------------------- saving

# Other platforms' lists are their work: we never take calls from them, only
# from the organiser's own page ("How we work" on the site promises this).
PLATFORMS = ("artconnect.com", "transartists.org", "opencalls.ai", "cultureel-avonturiers.nl", "boknet.nl",
             "oproepenvoorkunstenaars.nl", "bkinformatie.nl", "artoffice.info", "resartis.org", "curatorspace.com",
             "callforentry.org", "artrabbit.com", "e-flux.com", "on-the-move.org", "artopencalls.com",
             "mestmag.nl", "cultuurfondswijzer.nl", "fondswervingonline.nl", "callopen.art", "artjobs.com",
             "reviewedbyartists.com", "artificialnouveau.com", "opencallradar.com", "artistcalls.com",
             "culture360.asef.org")


def from_platform(link: str) -> bool:
    host = (urllib.parse.urlsplit(link).hostname or "").lower()
    return any(host == p or host.endswith("." + p) for p in PLATFORMS)


# A call another platform mentions in its newsletter is a signpost: we keep only
# its name and organiser, and look for the organiser's own page. Nothing is
# taken over from the platform.
LEADS_PER_RUN = 12
LEADS_REGION = "wegwijzers uit nieuwsbrieven"


def _leads(con):
    con.execute("CREATE TABLE IF NOT EXISTS leads (title TEXT, organizer TEXT, place TEXT, via TEXT, at TEXT, "
                "done TEXT, PRIMARY KEY (title, organizer))")


def add_lead(con, title, organizer, place, via: str) -> None:
    clean = lambda s: " ".join(str(s or "").split())[:160]
    if clean(title):
        _leads(con)
        con.execute("INSERT OR IGNORE INTO leads VALUES (?,?,?,?,?,NULL)",
                    (clean(title), clean(organizer), clean(place), via, db.now()))


def follow_leads(con, today: date, model: str, post, fetch, log=print) -> tuple[dict, dict]:
    """One question to Claude: find the organisers' own pages of the open leads."""
    _leads(con)
    rows = con.execute("SELECT rowid, * FROM leads WHERE done IS NULL ORDER BY at LIMIT ?", (LEADS_PER_RUN,)).fetchall()
    if not rows:
        return {}, {}
    names = "\n".join(f"- {r['title']} ({', '.join(x for x in (r['organizer'], r['place']) if x) or 'organisator onbekend'})"
                      for r in rows)
    prompt = PROMPT.format(today=today.isoformat(), region="heel Nederland", places="de plaatsen hieronder",
                           known=known_list(con, today),
                           focus="alleen deze oproepen, op de eigen website van de organisator:\n" + names)
    finds, use = ask(prompt, model, post=post)
    got = save_finds(con, finds, today, fetch=fetch, log=log, via="newsletter lead")
    con.executemany("UPDATE leads SET done=? WHERE rowid=?", [(db.now(), r["rowid"]) for r in rows])
    con.commit()
    log(f"   {LEADS_REGION}: {len(rows)} followed, {got['new']} new")
    return {"asked": 1, "found": len(finds), "new": got["new"]}, use


def save_finds(con, finds: list[dict], today: date, fetch=None, log=print, via: str = "zoektocht",
               unchecked_note: str = "page not checked by the program: look before approving") -> dict:
    """Clean each find like any other call, check its page ourselves when we
    can, and put it in the review queue. fetch(url) -> (content_type, bytes) or None."""
    n = {"new": 0, "same": 0, "skipped": 0}
    for f in finds:
        link = (f.get("link") or "").strip()
        if not link.startswith("http") or from_platform(link):
            n["skipped"] += 1
            continue
        f = dict(f)
        if f.get("type") not in TYPES:
            f["type"] = {"rolling": "open call", "exhibition call": "open call"}.get(f.get("type"), "open call")
        f.setdefault("organizer", f.get("organisation"))
        f.setdefault("who_can_apply", f.get("who"))
        f.setdefault("pays_artist", f.get("pays"))
        if not f.get("deadline"):
            f["timing"] = "rolling"
        page_text = None
        if fetch:
            try:
                got = fetch(link)
                if got:
                    page_text = clean.to_text(got[1], got[0], link)[1] or None
            except Exception:
                page_text = None
        row = checks.check(f, {"name": f.get("organizer") or via, "place": f.get("place") or ""}, link, today,
                           page_text=page_text, trust=True)
        if not row or row["status"] == "Closed":
            n["skipped"] += 1
            continue
        row["found_via"] = via
        row["summary"] = (f.get("summary") or "")[:240]
        if page_text is None and unchecked_note:
            row["notes"] = " · ".join(filter(None, [row["notes"], unchecked_note]))
        r = db.save_call(con, row)
        n["new" if r == "new" else "same"] += 1
    con.commit()
    return n


def import_pending(con, today: date | None = None, folder: Path = FINDS_DIR, log=print) -> int:
    """Finds from a search round done by hand (JSON files in zoektocht_finds/),
    each file imported once."""
    con.execute("CREATE TABLE IF NOT EXISTS zoektocht_files (name TEXT PRIMARY KEY, at TEXT)")
    done = {r[0] for r in con.execute("SELECT name FROM zoektocht_files")}
    total = 0
    for p in sorted(folder.glob("*.json")) if folder.exists() else []:
        if p.name in done:
            continue
        finds = json.loads(p.read_text(encoding="utf-8"))
        r = save_finds(con, finds, today or date.today(), fetch=None, log=log,
                       unchecked_note=f"found by a search agent on {p.stem}; it read the organisation's own page")
        con.execute("INSERT INTO zoektocht_files VALUES (?, ?)", (p.name, db.now()))
        con.commit()
        total += r["new"]
        log(f"Search round {p.stem}: {r['new']} new in the review queue, {r['same']} already known, "
            f"{r['skipped']} skipped")
    return total


def known_list(con, today: date, limit: int = 60) -> str:
    rows = con.execute("SELECT organizer, title FROM calls WHERE review != 'Rejected' AND "
                       "(deadline = '' OR deadline >= ?) ORDER BY updated DESC LIMIT ?",
                       (today.isoformat(), limit)).fetchall()
    return "\n".join(f"  - {r[0]}: {r[1]}" for r in rows) or "  (nog niets)"


# ---------------------------------------------------------------- the round

def run(con, today: date | None = None, force: bool = False, log=print, post=_post, fetch=None) -> dict:
    today = today or date.today()
    kind, model = config.provider()
    if kind != "anthropic":
        log("Search round: needs Claude (AI_MODEL anthropic:...); skipped.")
        return {"skipped": "model"}
    _leads(con)
    due = force or is_due(con, today)
    leads = con.execute("SELECT count(*) FROM leads WHERE done IS NULL").fetchone()[0]
    if not due and not leads:
        log(f"Search round: not today (next: {next_round(con, today).isoformat()}).")
        return {"skipped": "not due"}
    if budget.reached(con, today):
        log("Search round: the monthly limit is reached; skipped.")
        return {"skipped": "limit"}
    if fetch is None:
        from .fetch import Fetcher
        fetcher = Fetcher(delay=1.0)

        def fetch(url):
            res = fetcher.get(url)
            return (res.content_type, res.body) if res.body else None
    started = db.now()
    use = {"tokens_in": 0, "tokens_out": 0, "searches": 0}
    totals = {"asked": 0, "found": 0, "new": 0}
    error = ""
    cap = config.ZOEKTOCHT_MAX_USD
    if leads:                                   # any day: a deadline does not wait two weeks
        try:
            got, u = follow_leads(con, today, model, post, fetch, log)
            for k in got:
                totals[k] += got[k]
            for k in u:
                use[k] += u[k]
        except ai.AIError as e:
            error = str(e)[:300]
            log(f"   ! {LEADS_REGION}: {error}")
    for region, places in (REGIONS if due else []):
        for key, focus in FOCUS:
            spent = (config.cost_usd(use["tokens_in"], use["tokens_out"], model) or 0) + use["searches"] * SEARCH_USD
            if spent >= cap or budget.reached(con, today):
                log(f"   stopped: this round's cap (${cap:.2f}) or the monthly limit is reached")
                break
            prompt = PROMPT.format(today=today.isoformat(), focus=focus, region=region, places=places,
                                   known=known_list(con, today))
            try:
                finds, u = ask(prompt, model, post=post)
            except ai.AIError as e:
                error = str(e)[:300]
                log(f"   ! {region} / {key}: {error}")
                break
            for k in use:
                use[k] += u[k]
            r = save_finds(con, finds, today, fetch=fetch, log=log)
            totals["asked"] += 1
            totals["found"] += len(finds)
            totals["new"] += r["new"]
            log(f"   {region} / {key}: {len(finds)} found, {r['new']} new, {u['searches']} searches")
        else:
            continue
        break
    cost = round((config.cost_usd(use["tokens_in"], use["tokens_out"], model) or 0) + use["searches"] * SEARCH_USD, 4)
    con.execute("INSERT INTO runs (source,started,finished,found,judged,opened,new,updated,error,"
                "tokens_in,tokens_out,cost_usd,items_new) VALUES (?,?,?,?,?,?,?,0,?,?,?,?,0)",
                (SOURCE_NAME if due else LEADS_NAME, started, db.now(), totals["found"], totals["asked"], use["searches"], totals["new"],
                 error, use["tokens_in"], use["tokens_out"], cost))
    con.commit()
    log(f"Search round: {totals['found']} found, {totals['new']} new in the review queue, "
        f"{use['searches']} searches, ${cost:.2f}")
    return {**totals, **use, "cost_usd": cost, "error": error}
