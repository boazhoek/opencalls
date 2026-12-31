#!/usr/bin/env python3
"""
Open calls Gelderland: read sites, find calls, fill the spreadsheet.

  python3 run.py run                  all seven steps for every active source
  python3 run.py run --source CODA    one source (name as in sources.csv)
  python3 run.py export               all calls  -> calls.csv  (for the sheet)
  python3 run.py export --new         only rows still to review
  python3 run.py export --json        approved rows -> frontend/calls.json (website)
  python3 run.py review calls.csv     read your Approved/Rejected back in
  python3 run.py import new_calls.csv add rows from collect_overheid.py
  python3 run.py status               what is in the database
  python3 run.py admin                admin page + website on http://127.0.0.1:8000
  python3 run.py admin --data ../opencalls-data --site ../opencalls-site
                                      the same, synced with GitHub
  python3 run.py sync / publish / report / apply-issue   used by the GitHub workflows
  python3 run.py try <url>            test one page: text + what the AI finds
  python3 run.py evaluate             score the pipeline on golden.csv
  python3 run.py evaluate --engine both --models llama3.1,qwen2.5:7b
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date

from pipeline import checks, clean, config, db, discover, export, runner
from pipeline.engines import extract_calls
from pipeline.fetch import Fetcher

DB_PATH = str(config.DATA_DIR / "opencalls.sqlite")
DATA = config.DATA_DIR


def cmd_run(args):
    results = []
    try:
        results = runner.run_all(args.db, args.sources, only=args.source, delay=args.delay)
    except runner.OllamaDown:
        sys.exit(1)
    except ValueError as e:
        sys.exit(str(e))
    con = db.connect(args.db)
    if not args.source:
        try:                                    # "Wat is het" in the Google Sheet, a few a day
            from pipeline import sheet
            sheet.describe_orgs(con)
        except Exception as e:
            print(f"Sheet descriptions skipped: {e}")
        try:                                    # short ArtConnect-style titles for the site
            from pipeline import titles
            titles.fill(con)
        except Exception as e:
            print(f"Listing titles skipped: {e}")
        try:                                    # what the call's own page on the site shows
            from pipeline import details
            details.fill(con)
        except Exception as e:
            print(f"Call details skipped: {e}")
    n = export.export_csv(con, args.out)
    print(f"\n{n} calls in total, written to {args.out}")
    # From 20 to 31 December every source failed and the run still ended green.
    # Everything is saved by now; ending red makes GitHub send an email.
    failed = [r for r in results if r["error"]]
    if len(failed) >= 3 and len(failed) * 2 > len(results):
        sys.exit(f"\nSomething is wrong: {len(failed)} of {len(results)} sources failed. "
                 f"The first one, {failed[0]['source']}: {failed[0]['error']}")


def cmd_admin(args):
    """The admin page and the public site, on this computer only."""
    import uvicorn
    from admin import server
    if args.data:
        from pathlib import Path
        from pipeline import sync
        data = Path(args.data).resolve()
        server.configure(db_path=str(data / sync.DB_NAME), sources_csv=str(data / "sources.csv"),
                         data_dir=str(data), site_dir=str(Path(args.site).resolve()) if args.site else None)
        try:
            r = sync.sync(data, role="human", message="Admin: changes before start")
            print("Data synced with GitHub" + (": fetched newer data" if r["pulled"] else ""))
        except sync.SyncError as e:
            print(f"Could not sync with GitHub ({e}); working with the copy on this computer.")
    else:
        server.configure(db_path=args.db, sources_csv=args.sources)
    where = f"http://{args.host}:{args.port}"
    print(f"Admin:       {where}/admin\nPublic site: {where}/\n(stop with Ctrl+C)")
    uvicorn.run(server.app, host=args.host, port=args.port, log_level="warning")


def cmd_export(args):
    con = db.connect(args.db)
    if args.agenda:
        out = str(config.ROOT / "frontend-visit" / "agenda.json")
        n = export.export_agenda(con, out)
        print(f"{n} exhibitions and events written to {out} (open it through a local "
              f"server: python3 -m http.server -d frontend-visit)")
        return
    if args.json:
        out = args.out if args.out != str(DATA / "calls.csv") else str(config.ROOT / "frontend" / "calls.json")
        n = export.export_json(con, out, include_new=args.include_new)
        print(f"{n} calls written to {out} (open frontend/index.html through a "
              f"local server: python3 -m http.server -d frontend)")
        return
    n = export.export_csv(con, args.out, only_new=args.new)
    print(f"{n} rows written to {args.out}")


def cmd_review(args):
    con = db.connect(args.db)
    print(f"{export.import_review(con, args.file)} decisions read from {args.file}")


def cmd_import(args):
    """Rows from collect_overheid.py (same columns as the sheet)."""
    con = db.connect(args.db)
    n = 0
    with open(args.file, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            call = {"title": r.get("Title"), "organizer": r.get("Organizer"),
                    "type": "grant", "deadline": r.get("Deadline") or None,
                    "deadline_text": r.get("Deadline type"),
                    "place": r.get("Place"), "evidence": r.get("Notes"),
                    "confidence": None}
            row = checks.check(call, {"name": r.get("Organizer", ""),
                                      "place": r.get("Place", "")},
                               r.get("Link", ""))
            if row:
                row["found_via"] = r.get("Found via") or row["found_via"]
                n += db.save_call(con, row) != "same"
    con.commit()
    print(f"{n} rows added or updated from {args.file}")


def cmd_try(args):
    """Steps 3-6 on one address, nothing saved: see what the AI makes of it."""
    import urllib.error
    fetcher = Fetcher(delay=0)
    try:
        res = fetcher.render(args.url) if args.js else fetcher.get(args.url)
    except urllib.error.HTTPError as e:
        sys.exit(f"The site answered {e.code} ({e.reason}) for {args.url}. "
                 "Open it in your browser: if it works there, the site may refuse programs like this one.")
    except urllib.error.URLError as e:
        sys.exit(f"Could not reach {args.url}: {e.reason}")
    except PermissionError as e:
        sys.exit(f"Not opened: {e}")
    title, text = clean.to_text(res.body, res.content_type, res.url)
    print(f"TITLE: {title}\n\nTEXT ({len(text)} characters, first 1500):\n{text[:1500]}\n")
    src = {"name": discover.urllib.parse.urlsplit(res.url).netloc, "place": ""}
    engines = ["crawl4ai", "builtin"] if args.engine == "both" else [args.engine]
    for engine in engines:
        print(f"===== {engine} =====")
        calls = extract_calls(res, title, text, date.today(), engine)
        if not calls:
            print("(no calls found)")
            if engine == "crawl4ai":
                from pipeline import crawl
                print(f"\n-- what Crawl4AI gave the model ({len(crawl.LAST['markdown'])} characters, first 800):\n"
                      f"{crawl.LAST['markdown'][:800]}\n\n-- what the model answered (first 1500):\n"
                      f"{crawl.LAST['raw'][:1500] or '(nothing)'}\n")
        for c in calls:
            print(json.dumps(checks.check(c, src, res.url, page_text=text)
                             or {"dropped": c}, ensure_ascii=False, indent=1))


def cmd_evaluate(args):
    from pipeline import evaluate
    engines = ["crawl4ai", "builtin"] if args.engine == "both" else [args.engine]
    models = [m.strip() for m in (args.models or config.OLLAMA_MODEL).split(",") if m.strip()]
    evaluate.evaluate(args.golden, engines, models, out_path=args.out,
                      refresh=args.refresh, delay=args.delay)


def cmd_sync(args):
    """Bring the database in the data folder in step with GitHub."""
    from pathlib import Path
    from pipeline import sync
    try:
        r = sync.sync(Path(args.data), role=args.role, since=args.since, message=args.message,
                      carry=tuple(args.carry or ()))
    except sync.SyncError as e:
        sys.exit(f"Sync failed: {e}")
    a = r["applied"]
    print(f"Synced ({args.role}): {'fetched newer data, ' if r['pulled'] else ''}"
          f"{a.get('calls', 0)} calls, {a.get('pages', 0)} pages, {a.get('runs', 0)} runs applied; "
          f"{'pushed to GitHub' if r['pushed'] else 'nothing new to push'}")


def cmd_publish(args):
    """Approved calls + the page -> the site repository -> GitHub Pages."""
    from pathlib import Path
    from pipeline import sync
    data = Path(args.data)
    try:
        r = sync.publish_site(data / sync.DB_NAME, Path(args.site),
                              Path(args.frontend), message=args.message,
                              check_sites=args.check_sites)
    except sync.SyncError as e:
        sys.exit(f"Publish failed: {e}")
    print(f"Website: {r['published']} approved calls, "
          f"{'pushed' if r['changed'] else 'no change'}")


def cmd_digest(args):
    """The weekly email of newly approved calls."""
    from pipeline import digest
    con = db.connect(args.db)
    digest.run(con, preview=args.preview)


def cmd_zoektocht(args):
    """Search round: Claude searches the web for calls and grants (every 2 weeks on Monday)."""
    from pipeline import zoektocht
    con = db.connect(args.db)
    zoektocht.import_pending(con)
    if not args.import_only:
        zoektocht.run(con, force=args.force)


def cmd_inbox(args):
    """Read the newsletters in the site's mailbox."""
    from pipeline import inbox
    if args.check:
        print(inbox.check_login())
        return
    con = db.connect(args.db)
    inbox.run(con)


def cmd_golden(args):
    """Add your reviewed calls to the test set."""
    from pipeline import golden
    con = db.connect(args.db)
    r = golden.from_reviews(con, args.golden, args.cache)
    print(f"Test set: {r['call']} call page(s) and {r['none']} trap page(s) added from your reviews; "
          f"{r['total']} pages in {args.golden}")


def cmd_report(args):
    """The review issue's checklist (markdown)."""
    from pipeline import review_issue
    con = db.connect(args.db)
    keep = open(args.keep_ticks_from, encoding="utf-8").read() if args.keep_ticks_from else None
    body, n = review_issue.make_report(con, keep_ticks_from=keep)
    if args.count:
        print(n)
        return
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(body)
    print(f"{n} calls to review written to {args.out}")


def cmd_apply_issue(args):
    from pipeline import review_issue
    con = db.connect(args.db)
    body = open(args.file, encoding="utf-8").read()
    r = review_issue.apply_issue(con, body)
    print(f"{r['approved']} approved, {r['rejected']} rejected "
          f"(of {r['listed']} calls in the issue)")


def cmd_status(args):
    con = db.connect(args.db)
    q = lambda s: con.execute(s).fetchone()[0]
    print(f"sources: {q('SELECT count(*) FROM sources WHERE active=1')} active")
    print(f"pages:   {q('SELECT count(*) FROM pages')} known, "
          f"{q('SELECT count(*) FROM pages WHERE relevant=1')} relevant")
    for row in con.execute("SELECT status, review, count(*) n FROM calls "
                           "GROUP BY status, review ORDER BY status"):
        print(f"calls:   {row['n']:>4}  {row['status']:<7} {row['review']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--db", default=DB_PATH)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--sources", default=str(DATA / "sources.csv"))
    r.add_argument("--source")
    r.add_argument("--out", default=str(DATA / "calls.csv"))
    r.add_argument("--delay", type=float, default=config.DELAY_SECONDS)
    r.set_defaults(fn=cmd_run)
    e = sub.add_parser("export")
    e.add_argument("--out", default=str(DATA / "calls.csv"))
    e.add_argument("--new", action="store_true")
    e.add_argument("--json", action="store_true",
                   help="write frontend/calls.json for the website (approved rows)")
    e.add_argument("--agenda", action="store_true",
                   help="write frontend-visit/agenda.json: things to visit (second site)")
    e.add_argument("--include-new", action="store_true",
                   help="with --json: also rows not reviewed yet (preview)")
    e.set_defaults(fn=cmd_export)
    v = sub.add_parser("review")
    v.add_argument("file")
    v.set_defaults(fn=cmd_review)
    i = sub.add_parser("import")
    i.add_argument("file")
    i.set_defaults(fn=cmd_import)
    s = sub.add_parser("status")
    s.set_defaults(fn=cmd_status)
    a = sub.add_parser("admin")
    a.add_argument("--sources", default=str(DATA / "sources.csv"))
    a.add_argument("--data", help="your clone of the private data repository (turns on sync)")
    a.add_argument("--site", help="your clone of the site repository (turns on Publish)")
    a.add_argument("--host", default="127.0.0.1",
                   help="127.0.0.1 = only this computer can open it")
    a.add_argument("--port", type=int, default=8000)
    a.set_defaults(fn=cmd_admin)
    t = sub.add_parser("try")
    t.add_argument("url")
    t.add_argument("--js", action="store_true", help="open in a real browser")
    t.add_argument("--engine", default=config.EXTRACT_ENGINE,
                   choices=["crawl4ai", "builtin", "both"],
                   help="'both' shows the two side by side")
    t.set_defaults(fn=cmd_try)
    ev = sub.add_parser("evaluate")
    ev.add_argument("--golden", default=str(DATA / "golden.csv"))
    ev.add_argument("--engine", default=config.EXTRACT_ENGINE,
                    choices=["crawl4ai", "builtin", "both"])
    ev.add_argument("--models", help="comma-separated Ollama models, e.g. "
                                     "llama3.1,qwen2.5:7b,gemma3")
    ev.add_argument("--out", default=str(DATA / "eval_results.csv"))
    ev.add_argument("--refresh", action="store_true",
                    help="download the pages again instead of using eval_cache/")
    ev.add_argument("--delay", type=float, default=config.DELAY_SECONDS)
    ev.set_defaults(fn=cmd_evaluate)
    sy = sub.add_parser("sync", help="bring the data folder in step with GitHub")
    sy.add_argument("--data", required=True, help="your clone of the private data repository")
    sy.add_argument("--role", choices=["human", "machine"], default="human")
    sy.add_argument("--since", help="only changes after this time (UTC ISO); default: last sync")
    sy.add_argument("--message", default="Update data")
    sy.add_argument("--carry", action="append", help="also commit this file as it is (weekly run only)")
    sy.set_defaults(fn=cmd_sync)
    pb = sub.add_parser("publish", help="push approved calls to the site repository")
    pb.add_argument("--data", required=True)
    pb.add_argument("--site", required=True, help="your clone of the site repository")
    pb.add_argument("--frontend", default=str(__import__("pathlib").Path(__file__).resolve().parent / "frontend"))
    pb.add_argument("--message", default="Update calls")
    pb.add_argument("--check-sites", type=int, default=0,
                    help="also open this many front pages from the list of websites whose address is not confirmed")
    pb.set_defaults(fn=cmd_publish)
    zt = sub.add_parser("zoektocht", help="search round: Claude searches the web for calls and grants")
    zt.add_argument("--force", action="store_true", help="also when it is not due (not Monday, or too soon)")
    zt.add_argument("--import-only", action="store_true", help="only import finds from pipeline/zoektocht_finds/")
    zt.add_argument("--db", default=argparse.SUPPRESS)
    zt.set_defaults(fn=cmd_zoektocht)
    ib = sub.add_parser("inbox", help="read the newsletters in the site's mailbox (IMAP)")
    ib.add_argument("--db", default=argparse.SUPPRESS)
    ib.add_argument("--check", action="store_true", help="only test the sign-in")
    ib.set_defaults(fn=cmd_inbox)
    gd = sub.add_parser("golden", help="grow the test set (golden.csv) from your reviews")
    gd.add_argument("--db", default=argparse.SUPPRESS)
    gd.add_argument("--golden", default=str(DATA / "golden.csv"))
    gd.add_argument("--cache", default=str(DATA / "eval_cache"))
    gd.set_defaults(fn=cmd_golden)
    dg = sub.add_parser("digest", help="send the weekly email of new calls (or --preview it)")
    dg.add_argument("--db", default=argparse.SUPPRESS)
    dg.add_argument("--preview", action="store_true", help="only write it to logs/, send nothing")
    dg.set_defaults(fn=cmd_digest)
    rp = sub.add_parser("report", help="checklist for the review issue")
    rp.add_argument("--out", default=str(DATA / "review.md"))
    rp.add_argument("--keep-ticks-from", help="old issue body: keep its ticks")
    rp.add_argument("--count", action="store_true", help="only print how many calls wait")
    rp.set_defaults(fn=cmd_report)
    ai_ = sub.add_parser("apply-issue", help="approve the ticked calls in a review issue")
    ai_.add_argument("file", help="the issue body as a file")
    ai_.set_defaults(fn=cmd_apply_issue)
    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
