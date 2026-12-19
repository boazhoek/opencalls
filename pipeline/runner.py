"""The seven steps for one source, and a run over all sources. Used by the
command line (run.py run) and by the admin's Run button. `log` receives
every progress line, so the admin can show them live."""
from __future__ import annotations

import csv
import hashlib
import urllib.error
import urllib.parse
from datetime import date, timedelta

from . import ai, checks, clean, config, coverage, db, discover
from .engines import read_items
from . import lessons, newsletters
from .fetch import Fetcher


class OllamaDown(RuntimeError):
    pass


def sync_sources(con, path: str | None) -> None:
    """sources.csv seeds the database. New rows are added; rows you edited in
    the admin (managed='admin') are left alone, others follow the file."""
    if not path:
        return
    try:
        with open(path, newline="", encoding="utf-8") as f:
            rows = [r for r in csv.DictReader(f) if r.get("url")]
    except FileNotFoundError:
        return
    for r in rows:
        vals = (r["url"], r.get("place", ""),
                0 if r.get("active", "yes").strip().lower() == "no" else 1,
                1 if r.get("js", "no").strip().lower() == "yes" else 0,
                r.get("notes", ""), (r.get("scope") or "").strip(),
                (r.get("kind") or "listing").strip().lower())
        old = con.execute("SELECT managed FROM sources WHERE name=?", (r["name"],)).fetchone()
        if old is None:
            con.execute("INSERT INTO sources (name,url,place,active,js,notes,scope,kind,managed,added) "
                        "VALUES (?,?,?,?,?,?,?,?,'csv',?)", (r["name"], *vals, db.now()))
        elif (old["managed"] or "csv") == "csv":
            con.execute("UPDATE sources SET url=?,place=?,active=?,js=?,notes=?,scope=?,kind=? WHERE name=?",
                        (*vals, r["name"]))
    con.commit()


def run_source(con, fetcher: Fetcher, source: dict, today: date, log=print) -> dict:
    stats = {"found": 0, "judged": 0, "opened": 0, "new": 0, "updated": 0, "items_new": 0,
             "rescued": 0, "followed": 0, "swept": 0}
    name = source["name"]
    taught = lessons.for_source(con, name)     # your corrections for this source

    # 1. Find pages ----------------------------------------------------------
    if (source.get("kind") or "listing") == "page":
        # a scheme page: watch this one page, nothing to discover or judge
        found = {source["url"]: {"title": name, "lastmod": None}}
        if db.page(con, source["url"]) is None:
            db.save_page(con, source["url"], source=name, title_hint=name, relevant=1)
        else:
            db.save_page(con, source["url"], relevant=1)
    else:
        found = discover.discover(fetcher, source["url"], js=bool(source["js"]),
                                  scope=source.get("scope") or "")
    stats["found"] = len(found)
    for url, info in found.items():
        row = db.page(con, url)
        if row is None:
            db.save_page(con, url, source=name, title_hint=info["title"],
                         lastmod=info["lastmod"], via=info.get("via") or "")
        else:
            upd = {}
            if info["lastmod"] and info["lastmod"] != row["lastmod"]:
                upd["lastmod"] = info["lastmod"]
            if info["title"] and not row["title_hint"]:
                upd["title_hint"] = info["title"]
            if upd:
                db.save_page(con, url, **upd)
    con.commit()
    log(f"   {len(found)} pages found")

    # 2. Pick new and relevant (AI judges address + title) -------------------
    sections = coverage.learned_prefixes(con, name)
    reopened = coverage.reopen_learned(con, name)
    if reopened:
        stats["rescued"] += reopened
        log(f"   {reopened} page(s) opened after all: they sit where calls on this site live")
    cutoff = (today - timedelta(days=config.LASTMOD_DAYS)).isoformat()
    unjudged = con.execute(
        "SELECT url, title_hint FROM pages WHERE source=? AND relevant IS NULL "
        "AND (lastmod IS NULL OR lastmod >= ?) ORDER BY lastmod DESC LIMIT ?",
        (name, cutoff, config.MAX_CLASSIFY_PER_SOURCE)).fetchall()
    if unjudged:
        try:
            keep = ai.classify_tiers([(r["url"], r["title_hint"]) for r in unjudged])
        except (urllib.error.URLError, ai.AIError) as e:
            raise OllamaDown(str(e)) from e
        rescued = 0
        for r in unjudged:
            pri = keep.get(r["url"], 0)
            if coverage.must_open(r["url"], r["title_hint"], sections):
                rescued += pri == 0            # the words say "call": open it, and first
                pri = 2
            db.save_page(con, r["url"], relevant=1 if pri else 0, pri=pri or None)
        stats["rescued"] += rescued
        likely = sum(1 for v in keep.values() if v == 2)
        stats["judged"] = len(unjudged)
        con.commit()
        log(f"   AI judged {len(unjudged)} new pages: {len(keep)} worth opening, {likely} likely calls"
            + (f", {rescued} more opened for their words" if rescued else ""))

    recheck = (today - timedelta(days=config.RECHECK_DAYS)).isoformat()
    todo = con.execute(
        "SELECT * FROM pages WHERE source=? AND relevant=1 AND ("
        " content_hash IS NULL"
        " OR (lastmod IS NOT NULL AND lastmod > substr(last_checked,1,10))"
        " OR (lastmod IS NULL AND last_checked < ?))"
        " ORDER BY coalesce(pri, 1) DESC, lastmod DESC LIMIT ?",
        (name, recheck, config.MAX_PAGES_PER_SOURCE)).fetchall()

    for p in todo:
        url = p["url"]
        # 3. Fetch politely --------------------------------------------------
        try:
            res = (fetcher.render(url) if source["js"] and not url.lower().endswith(".pdf")
                   else fetcher.get(url, p["etag"] or "", p["last_modified"] or ""))
        except PermissionError as e:
            log(f"   - skipped {url}: {e}")
            db.save_page(con, url, relevant=0, last_checked=db.now())
            continue
        except (urllib.error.URLError, OSError) as e:
            log(f"   ! could not open {url}: {e}")
            db.save_page(con, url, last_checked=db.now())
            continue
        if res.body is None:                         # 304: not changed
            db.save_page(con, url, last_checked=db.now())
            continue
        stats["opened"] += 1

        # 4. Clean to text ---------------------------------------------------
        title, text = clean.to_text(res.body, res.content_type, res.url)
        if "html" in (res.content_type or ""):
            try:                                     # a newsletter sign-up on their site?
                if newsletters.spot(con, res.body, res.url, name, source.get("place") or "", db.now()):
                    log(f"   + newsletter sign-up spotted on {res.url}")
            except Exception:
                pass
        digest = hashlib.sha256(text.encode()).hexdigest()
        meta = {"etag": res.etag, "last_modified": res.last_modified,
                "last_checked": db.now(), "page_text": text[:60000]}
        # links inside a page worth opening become candidates: calls two clicks deep
        if digest != p["content_hash"] and "html" in (res.content_type or "") \
                and source.get("kind") != "page":
            stats["followed"] += _follow_links(con, res, name, source.get("scope") or "")
        if digest == p["content_hash"] or len(text) < 80:
            db.save_page(con, url, content_hash=digest, **meta)
            continue

        if not checks.page_worth_reading(text):     # no words of interest: skip the AI
            db.save_page(con, url, content_hash=digest, **meta)
            continue

        # 5. Read the page: every item on it, each with its kind -------------
        try:
            items = read_items(res, title, text, today, config.EXTRACT_ENGINE, lessons=taught)
        except (urllib.error.URLError, ai.AIError) as e:
            raise OllamaDown(str(e)) from e
        calls = [i for i in items if i.get("kind") == "opportunity"]
        log(f"   {len(calls)} call(s), {len(items) - len(calls)} other item(s) on {url}")

        # 6. Check and dedupe -> 7. database ---------------------------------
        for c in calls:
            row = checks.check(c, source, res.url, today, page_text=text)
            if row:
                outcome = db.save_call(con, row)
                if outcome in stats:
                    stats[outcome] += 1
        for it in items:
            if it.get("kind") == "opportunity":
                continue
            row = checks.check_item(it, source, res.url, today, page_text=text)
            if row and db.save_item(con, row) == "new":
                stats["items_new"] += 1
        db.save_page(con, url, content_hash=digest, **meta)
        con.commit()

    # 8. Second look at pages judged "no" ------------------------------------
    if (source.get("kind") or "listing") != "page" and config.SWEEP_PER_RUN:
        stats["swept"], found_again = _sweep(con, fetcher, source, today, cutoff)
        if found_again:
            log(f"   second look: {found_again} page(s) judged 'no' do mention a call; read next run")
    return stats


def _follow_links(con, res, name: str, scope: str) -> int:
    """New pages linked from a page the program reads (same site, same scope)."""
    html_text = res.body.decode("utf-8", "replace")
    links = discover.links_on_page(html_text, res.url)
    n = 0
    for link, text in list(links.items())[:config.FOLLOW_LINKS_PER_PAGE]:
        if scope and not urllib.parse.urlsplit(link).path.startswith(scope):
            continue
        if db.page(con, link) is None:
            db.save_page(con, link, source=name, title_hint=text or None, via="link")
            n += 1
    return n


def _sweep(con, fetcher, source: dict, today: date, cutoff: str) -> tuple[int, int]:
    name, looked, flipped = source["name"], 0, 0
    for p in coverage.sweep_list(con, name, today, config.SWEEP_PER_RUN, cutoff):
        try:
            res = fetcher.get(p["url"], p["etag"] or "", p["last_modified"] or "")
        except (PermissionError, urllib.error.URLError, OSError):
            db.save_page(con, p["url"], swept=db.now())
            continue
        looked += 1
        if res.body is None:                          # not changed since we last looked
            db.save_page(con, p["url"], swept=db.now())
            continue
        _, text = clean.to_text(res.body, res.content_type, res.url)
        digest = hashlib.sha256(text.encode()).hexdigest()
        says = digest != p["sweep_hash"] and bool(coverage.TEXT_SAYS_CALL.search(text))
        # when it turns out to mention a call, forget the etag so it is read in full
        db.save_page(con, p["url"], swept=db.now(), sweep_hash=digest,
                     **({"relevant": 1, "content_hash": None, "etag": None, "last_modified": None}
                        if says else {"etag": res.etag, "last_modified": res.last_modified}))
        flipped += says
    con.commit()
    return looked, flipped


def run_all(db_path: str, sources_csv: str | None = str(config.DATA_DIR / "sources.csv"),
            only: str | None = None, delay: float = config.DELAY_SECONDS,
            log=print) -> list[dict]:
    """Run every active source (or the one called `only`). Each source's
    result is stored in the runs table. Returns those results."""
    con = db.connect(db_path)
    try:            # closed at the end: Windows cannot replace a database that is still open
        return _run_all(con, sources_csv, only, delay, log)
    finally:
        con.close()


def _run_all(con, sources_csv, only, delay, log) -> list[dict]:
    sync_sources(con, sources_csv)
    sources = [dict(r) for r in con.execute("SELECT * FROM sources WHERE active=1 ORDER BY name")]
    if only:
        sources = [s for s in sources if s["name"].lower() == only.lower()]
        if not sources:
            raise ValueError(f"No active source called {only!r}")
    fetcher = Fetcher(delay=delay)
    today = date.today()
    results = []
    from . import budget
    for s in sources:
        if budget.reached(con, today):
            b = budget.status(con, today)
            log(f"Monthly limit reached: ${b['spent']:.2f} of {b['limit']:.0f} this month. "
                f"Reading stops until the 1st; {len(sources) - len(results)} source(s) left for then.")
            break
        log(f"{s['name']}  {s['url']}")
        started = db.now()
        st, error = {"found": 0, "judged": 0, "opened": 0, "new": 0, "updated": 0, "items_new": 0}, None
        ai.take_usage()
        try:
            st = run_source(con, fetcher, s, today, log=log)
            log(f"   {st['opened']} opened, {st['new']} new calls, {st['updated']} updated, "
                f"{st.get('items_new', 0)} new other items")
        except OllamaDown as e:
            if config.provider()[0] == "ollama":
                msg = ("Cannot reach Ollama. Is it running? (open the Ollama app or run "
                       f"`ollama serve`; model: {config.OLLAMA_MODEL})")
            else:
                msg = f"The AI service refused: {e}"
            con.execute("INSERT INTO runs (source,started,finished,found,judged,opened,new,updated,error) "
                        "VALUES (?,?,?,?,?,?,?,?,?)",
                        (s["name"], started, db.now(), st["found"], st["judged"],
                         st["opened"], st["new"], st["updated"], "AI not reachable"))
            con.commit()
            log(msg)
            raise OllamaDown(msg)
        except Exception as e:                       # one broken site must not stop the run
            error = f"{type(e).__name__}: {e}"[:300]
            log(f"   ! skipped: {error}")
        use = ai.take_usage()
        cost = config.cost_usd(use["tokens_in"], use["tokens_out"])
        if use["calls"] and config.provider()[0] != "ollama":
            log(f"   AI: {use['calls']} questions, {use['tokens_in']:,} + {use['tokens_out']:,} tokens"
                + (f", ${cost:.4f}" if cost is not None else ""))
        con.execute("INSERT INTO runs (source,started,finished,found,judged,opened,new,updated,error,"
                    "tokens_in,tokens_out,cost_usd,items_new) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (s["name"], started, db.now(), st["found"], st["judged"],
                     st["opened"], st["new"], st["updated"], error,
                     use["tokens_in"], use["tokens_out"], cost, st.get("items_new", 0)))
        con.commit()
        results.append({"source": s["name"], **st, "error": error, "cost_usd": cost})
    return results


def source_health(con) -> dict[str, dict]:
    """Per source: last run, totals, and a plain-language health word."""
    out = {}
    for s in con.execute("SELECT * FROM sources ORDER BY name"):
        runs = con.execute("SELECT * FROM runs WHERE source=? ORDER BY id DESC LIMIT 3",
                           (s["name"],)).fetchall()
        pages = con.execute("SELECT count(*), sum(relevant=1) FROM pages WHERE source=?",
                            (s["name"],)).fetchone()
        calls, approved, rejected = con.execute(
            "SELECT count(*), sum(c.review='Approved'), sum(c.review='Rejected') "
            "FROM calls c JOIN pages p ON p.url=c.link WHERE p.source=?",
            (s["name"],)).fetchone()
        items = con.execute("SELECT count(*) FROM items i JOIN pages p ON p.url=i.link "
                            "WHERE p.source=?", (s["name"],)).fetchone()[0]
        cost = con.execute("SELECT sum(cost_usd) FROM runs WHERE source=?",
                           (s["name"],)).fetchone()[0]
        if not s["active"]:
            health, why = "paused", "Switched off"
        elif not runs:
            health, why = "new", "Not run yet"
        elif runs[0]["error"]:
            health, why = "broken", runs[0]["error"]
        elif len(runs) == 3 and all((r["found"] or 0) == 0 for r in runs):
            health, why = "broken", "No pages found in the last 3 runs"
        elif (runs[0]["found"] or 0) == 0:
            health, why = "warning", "No pages found in the last run"
        else:
            health, why = "ok", f"{runs[0]['found']} pages found in the last run"
        out[s["name"]] = {
            **dict(s), "health": health, "health_reason": why,
            "last_run": runs[0]["finished"] if runs else None,
            "pages_known": pages[0] or 0, "pages_relevant": pages[1] or 0,
            "calls": calls or 0, "approved": approved or 0, "rejected": rejected or 0,
            # of the calls you decided on, the share you kept: is this source worth it?
            "accepted_share": (round(approved / (approved + rejected), 2)
                               if (approved or 0) + (rejected or 0) else None),
            "items": items or 0, "cost_usd": round(cost, 4) if cost else 0.0,
        }
    return out
