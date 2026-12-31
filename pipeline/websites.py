"""The list of Dutch websites that matter for open calls, for the "Websites"
tab of the Google Sheet. websites_known.csv holds the sites we know but do not
read yet, plus the kind of each source; the sources themselves, their health
and new finds come from the database. The daily run writes the result next to
the website as websites.csv, and the sheet reads it there. No AI."""
from __future__ import annotations

import csv
import io
import re
import urllib.error
from datetime import date, timedelta
from pathlib import Path

from . import config
from .scout import host, suggestions

MASTER = Path(__file__).with_name("websites_known.csv")
HEAD = ["Provincie", "Plaats", "Organisatie", "Soort", "Website", "Status",
        "Gevonden", "Laatst bekeken", "Adres", "Opmerking"]
BOARDS = "Oproepenborden"         # other call boards: Boaz looks at them himself, the program never opens them
REGIONS = [BOARDS, "Gelderland", "Overijssel", "Utrecht", "Noord-Holland", "Zuid-Holland", "Noord-Brabant", "Limburg",
           "Zeeland", "Flevoland", "Friesland", "Groningen", "Drenthe", "Landelijk", "Internationaal"]
KINDS = ["Fonds", "Overheid", "Kunstruimte", "Museum", "Residentie", "Atelier/werkplaats", "Festival/route",
         "Academie", "Cultuurorganisatie", "Platform", "Onbekend"]
USED, READY, TODO, BROKEN, NEVER, SELF = ("In gebruik", "Staat klaar", "Nog toevoegen", "Kapot", "Niet gebruiken", "Zelf bekijken")
OK, UNKNOWN, BAD, REFUSED = "klopt", "nog controleren", "werkt niet", "weigert programma's"
RECHECK_DAYS = 7


def _clean(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _sources(con, extra: dict[str, dict]) -> list[dict]:
    """The sources, one row per website and province (ArtEZ has three pages)."""
    from .runner import source_health
    from .sheet import province
    checked = {}
    path = config.DATA_DIR / "sources.csv"
    if path.exists():
        with path.open(encoding="utf-8-sig", newline="") as f:
            checked = {r["name"]: r.get("url_checked", "") for r in csv.DictReader(f)}
    groups: dict[tuple, list] = {}
    for name, s in source_health(con).items():
        x = extra.get(name, {})
        s["place"] = x.get("plaats") or s["place"] or ""         # a correction in our own list wins
        reg = province(s["place"], name) or "Landelijk"
        groups.setdefault((host(s["url"]), reg), []).append((name, s))
    out = []
    for (h, reg), group in groups.items():
        group.sort(key=lambda g: not g[1]["active"])
        name, s = group[0]
        live = [g for _, g in group if g["active"]]
        broken = [g for g in live if g["health"] == "broken"]
        status = READY if not live else BROKEN if len(broken) == len(live) else USED
        note = ""
        if "refuses programs" in (s.get("notes") or ""):
            status, note = NEVER, "De site weigert programma's; vraag toestemming"
        elif len(group) > 1:
            note = f"{len(group)} pagina's van deze site"
        elif status == BROKEN:
            note = "De laatste keer lukte het lezen niet"
        last = max((g["last_run"] or "" for _, g in group), default="")[:10]
        name = {"artez.nl": "ArtEZ", "cultuurfonds.nl": "Cultuurfonds" + (" Gelderland" if reg == "Gelderland" else ""),
                "mondriaanfonds.nl": "Mondriaan Fonds"}.get(h, name)
        out.append({"Provincie": reg, "Plaats": "" if s["place"] in ("Nederland", reg) else s["place"] or "",
                    "Organisatie": name, "Soort": extra.get(group[0][0], {}).get("soort") or "Onbekend", "Website": s["url"],
                    "Status": status, "Gevonden": sum(g["calls"] for _, g in group) or "", "Laatst bekeken": last,
                    "Adres": OK if any(checked.get(n) in ("yes", "partly") for n, _ in group)
                    or any(g["health"] == "ok" for g in live) else UNKNOWN,
                    "Opmerking": note})
    return out


def build(con, master: Path = MASTER, previous: dict | None = None) -> list[dict]:
    from .sheet import province
    with Path(master).open(encoding="utf-8", newline="") as f:
        known = list(csv.DictReader(f))
    rows = _sources(con, {r["bron"]: r for r in known if r["bron"]})
    have = {host(r["Website"]) for r in rows}
    for r in known:
        if r["bron"] or host(r["url"]) in have:         # it became a source since
            continue
        have.add(host(r["url"]))
        rows.append({"Provincie": r["regio"], "Plaats": r["plaats"], "Organisatie": r["naam"], "Soort": r["soort"],
                     "Website": r["url"], "Status": r["status"], "Gevonden": "", "Laatst bekeken": "",
                     "Adres": OK if r["adres"] == "ja" else UNKNOWN, "Opmerking": r["opmerking"]})
    # organisers of calls we found that nobody put on the list yet. Only calls:
    # what came in through the private mailbox stays private.
    for s in suggestions(con, limit=500):
        if s["host"] in have or not any(w.startswith("a call on their site") for w in s["why"]):
            continue
        have.add(s["host"])
        c = next((c for c in con.execute("SELECT organizer, place, link FROM calls WHERE link LIKE ?",
                                         (f"%{s['host']}%",)) if host(c["link"]) == s["host"]), None)
        rows.append({"Provincie": province(c["place"] if c else "") or "Landelijk",
                     "Plaats": "", "Organisatie": (c and c["organizer"]) or s["host"], "Soort": "Onbekend",
                     "Website": s["home"], "Status": TODO, "Gevonden": s["count"], "Laatst bekeken": "",
                     "Adres": OK, "Opmerking": "Nieuw: gevonden via een oproep"})
    for r in rows:
        old = (previous or {}).get(host(r["Website"]))
        if old and r["Adres"] != OK and r["Status"] != BROKEN:
            r["Adres"] = old["Adres"] or r["Adres"]
        if old:
            r["Laatst bekeken"] = r["Laatst bekeken"] or old["Laatst bekeken"]
        for k in HEAD:
            r[k] = _clean(r[k])
    order = {USED: 0, BROKEN: 0, READY: 1, TODO: 2, NEVER: 3}
    pos = lambda xs, x: xs.index(x) if x in xs else len(xs)
    boards = [r["naam"] for r in known]                  # the boards keep the order of our list
    rows.sort(key=lambda r: (pos(REGIONS, r["Provincie"]), order.get(r["Status"], 4), pos(KINDS, r["Soort"]),
                             pos(boards, r["Organisatie"]) if r["Provincie"] == BOARDS else 0,
                             r["Organisatie"].lower()))
    return rows


def check(rows: list[dict], today: date, limit: int, fetcher=None, log=print) -> int:
    """Open the front page of a few sites whose address is not confirmed yet,
    or that failed a week ago. Asks robots.txt first, like every visit."""
    if fetcher is None:
        from .fetch import Fetcher
        fetcher = Fetcher()
    again = (today - timedelta(days=RECHECK_DAYS)).isoformat()
    todo = [r for r in rows if r["Status"] not in (BROKEN, SELF) and r["Adres"] != OK
            and (r["Laatst bekeken"] or "") <= again][:limit]
    for r in todo:
        try:
            fetcher.get(r["Website"])
            r["Adres"] = OK
        except PermissionError:
            r["Adres"] = REFUSED
        except urllib.error.HTTPError as e:
            r["Adres"] = REFUSED if e.code in (401, 403, 429) else BAD
        except Exception:
            r["Adres"] = BAD
        r["Laatst bekeken"] = today.isoformat()
        log(f"  {r['Website']}: {r['Adres']}")
    return len(todo)


def read(path: Path) -> dict[str, dict]:
    """The list as published last time, by host."""
    try:
        with Path(path).open(encoding="utf-8", newline="") as f:
            return {host(r["Website"]): r for r in csv.DictReader(f)}
    except (OSError, KeyError, csv.Error):
        return {}


def text(rows: list[dict]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, HEAD, lineterminator="\n")
    w.writeheader()
    for r in rows:
        # a cell that starts with = + - @ could run as a formula in a spreadsheet
        w.writerow({k: v.lstrip("=+-@ ") for k, v in r.items()})
    return buf.getvalue()
