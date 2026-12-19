"""How good is the pipeline? Run a fixed set of pages whose right answers you
know (golden.csv) through steps 2-6 and score the result, per engine and per
Ollama model.

golden.csv columns:
  url             the page
  expect          call  = there is at least one call on it
                  none  = nothing to apply for (exhibition, winners, news)
  title_contains  a word or two from the call's title, to find the right one
                  (empty: any call counts)
  deadline        the right deadline as YYYY-MM-DD,
                  'none' when the page gives no full date,
                  '?' when you do not know (deadline not scored)
  checked         yes once you have opened the page and confirmed the row
  notes           anything

Pages are downloaded once and kept in eval_cache/, so comparing many models
does not hit the sites again.
"""
from __future__ import annotations

import csv
import hashlib
import json
import time
from datetime import date
from pathlib import Path

from . import ai, checks, clean, config
from .engines import read_items
from .fetch import Fetcher, Result


def load_golden(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f) if r.get("url", "").startswith("http")]
    for r in rows:
        r["expect"] = r.get("expect", "call").strip().lower()
        r["deadline"] = (r.get("deadline") or "?").strip()
    return rows


def cached_get(fetcher: Fetcher, url: str, folder: Path, refresh: bool) -> Result:
    folder.mkdir(exist_ok=True)
    stem = folder / hashlib.sha1(url.encode()).hexdigest()[:16]
    body_f, meta_f = stem.with_suffix(".body"), stem.with_suffix(".json")
    if body_f.exists() and meta_f.exists() and not refresh:
        meta = json.loads(meta_f.read_text())
        return Result(body_f.read_bytes(), meta["url"], meta["content_type"])
    res = fetcher.get(url)
    body_f.write_bytes(res.body or b"")
    meta_f.write_text(json.dumps({"url": res.url, "content_type": res.content_type,
                                  "fetched": date.today().isoformat(), "asked": url}))
    return res


def score_page(gold: dict, rows: list[dict], judged: bool) -> dict:
    """Compare what the pipeline found with the right answer."""
    # step 2 only has to keep the call pages: keeping a news page is fine
    out = {"judge_ok": judged if gold["expect"] == "call" else None}
    if gold["expect"] == "none":
        out.update(found_ok=not rows, deadline_ok=None, match=None)
        return out
    want = (gold.get("title_contains") or "").strip().casefold()
    match = next((r for r in rows if want in r["title"].casefold()), None) \
        if want else (rows[0] if rows else None)
    out.update(found_ok=match is not None, match=match)
    if gold["deadline"] == "?":
        out["deadline_ok"] = None
    elif match is None:
        out["deadline_ok"] = False
    elif gold["deadline"].lower() == "none":
        out["deadline_ok"] = match["deadline"] == ""
    else:
        out["deadline_ok"] = match["deadline"] == gold["deadline"]
    return out


def evaluate(golden_path: str, engines: list[str], models: list[str],
             out_path: str = str(config.DATA_DIR / "eval_results.csv"),
             cache: str = str(config.DATA_DIR / "eval_cache"),
             refresh: bool = False, delay: float = config.DELAY_SECONDS) -> list[dict]:
    golden = load_golden(golden_path)
    fetcher = Fetcher(delay=delay)
    today = date.today()
    pages = {}
    for g in golden:
        try:
            res = cached_get(fetcher, g["url"], Path(cache), refresh)
            title, text = clean.to_text(res.body, res.content_type, res.url)
            pages[g["url"]] = (res, title, text)
        except Exception as e:
            print(f"! cannot open {g['url']}: {e}")

    details, summary = [], []
    original_model = config.OLLAMA_MODEL
    try:
        for model in models:
            config.OLLAMA_MODEL = model
            for engine in engines:
                print(f"\n== {engine} / {model} ==")
                stats = {"engine": engine, "model": model, "pages": 0,
                         "calls_found": 0, "calls_total": 0,
                         "deadline_right": 0, "deadline_total": 0,
                         "false_alarms": 0, "none_total": 0,
                         "judged_right": 0, "date_flags": 0, "seconds": 0.0}
                for g in golden:
                    if g["url"] not in pages:
                        continue
                    res, title, text = pages[g["url"]]
                    t0 = time.time()
                    judged = g["url"] in ai.classify([(g["url"], title)])   # step 2
                    try:
                        # the same reading the daily run does; only the opportunities count here
                        raw = [it for it in read_items(res, title, text, today, engine)
                               if (it.get("kind") or "opportunity") == "opportunity"]
                    except Exception as e:
                        print(f"   ! {g['url']}: {e}")
                        raw = []
                    src = {"name": "", "place": ""}
                    rows = [r for r in (checks.check(c, src, res.url, today, page_text=text)
                                        for c in raw) if r]
                    secs = time.time() - t0
                    sc = score_page(g, rows, judged)

                    stats["pages"] += 1
                    stats["seconds"] += secs
                    if sc["judge_ok"] is not None:
                        stats["judged_right"] += sc["judge_ok"]
                        stats["judged_total"] = stats.get("judged_total", 0) + 1
                    if g["expect"] == "none":
                        stats["none_total"] += 1
                        stats["false_alarms"] += not sc["found_ok"]
                    else:
                        stats["calls_total"] += 1
                        stats["calls_found"] += sc["found_ok"]
                    if sc["deadline_ok"] is not None:
                        stats["deadline_total"] += 1
                        stats["deadline_right"] += sc["deadline_ok"]
                    m = sc.get("match")
                    if m and "not on the page" in (m.get("notes") or ""):
                        stats["date_flags"] += 1

                    mark = "ok " if sc["found_ok"] and sc["deadline_ok"] is not False else "XX "
                    print(f"   {mark} {g['expect']:<4} {g['url'][:70]}"
                          + (f"  -> {m['title'][:40]} | {m['deadline'] or 'no date'}" if m else
                             f"  -> {len(rows)} call(s)"))
                    details.append({
                        "engine": engine, "model": model, "url": g["url"],
                        "expect": g["expect"], "expected_deadline": g["deadline"],
                        "found": len(rows),
                        "matched_title": m["title"] if m else "",
                        "matched_deadline": m["deadline"] if m else "",
                        "found_ok": sc["found_ok"], "deadline_ok": sc["deadline_ok"],
                        "judged_ok": sc["judge_ok"],
                        "notes": m["notes"] if m else "",
                        "all_titles": " | ".join(r["title"] for r in rows),
                        "seconds": round(secs, 1),
                    })
                summary.append(stats)
    finally:
        config.OLLAMA_MODEL = original_model

    if details:
        with open(out_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(details[0]))
            w.writeheader()
            w.writerows(details)
    print_summary(summary)
    print(f"\nDetails per page: {out_path}")
    return summary


def _pct(a, b):
    return f"{a}/{b} ({a / b:.0%})" if b else "-"


def print_summary(summary: list[dict]):
    print("\n" + "=" * 78)
    print(f"{'engine / model':<28}{'calls found':<15}{'deadline right':<16}"
          f"{'false alarms':<14}{'s/page':>6}")
    for s in summary:
        name = f"{s['engine']} / {s['model']}"[:27]
        print(f"{name:<28}{_pct(s['calls_found'], s['calls_total']):<15}"
              f"{_pct(s['deadline_right'], s['deadline_total']):<16}"
              f"{_pct(s['false_alarms'], s['none_total']):<14}"
              f"{s['seconds'] / max(s['pages'], 1):>6.1f}")
    print("-" * 78)
    for s in summary:
        print(f"{s['engine']} / {s['model']}: step 2 kept "
              f"{_pct(s['judged_right'], s.get('judged_total', 0))} call pages to read; "
              f"date check flagged {s['date_flags']} deadline(s) not on the page")
