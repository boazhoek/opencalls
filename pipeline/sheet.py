"""The Google Sheet "Open Calls": a read-only overview of everything the
program collected, in the style of Boaz's Belastingaangifte sheet (no
gridlines, thin yellow lines between columns, grey header lines, grey
banding, muted colour codes).

The layout is made here, once, as a "plan": values, colours, borders, merges
and row groups per tab. Two dumb painters follow the plan:
- to_xlsx(): an .xlsx for the first upload to Google Drive;
- apps_script/OpenCallsSheet.gs: refreshes the Google Sheet from
  sheet.json in the data repository (written at every sync).
Decisions stay in the admin; the sheet only shows."""
from __future__ import annotations

import json
import re
from datetime import date, datetime

from . import config, db

# ---------------------------------------------------------------- colours (Belastingaangifte + muted codes)
YELLOW, GREY, DARK = "#E8C96A", "#9AA0A6", "#5F6368"
BAND, TOTAL, INK, MUTE = "#F2F2F2", "#E8EAED", "#202124", "#80868B"
TYPE_COL = {   # (background, text)
    "Open call": ("#DCE5F0", "#2D4A6B"), "Residentie": ("#DDE9DC", "#2F5130"), "Subsidie": ("#F1E7CF", "#6B5522"),
    "Prijs": ("#E6DEEE", "#4F3B66"), "Opdracht": ("#F0DCD6", "#6E3A2E"), "Doorlopend": ("#D9EAE8", "#2B5753"),
    "Programma": ("#D9EAE8", "#2B5753"), "Anders": ("#E8EAED", "#4A4F55"),
    "Expositie": ("#E9E6E1", "#5A5148"), "Evenement": ("#E9E6E1", "#5A5148"), "Nieuws": ("#E8EAED", "#4A4F55"),
    "Betaald werk": ("#F0DCD6", "#6E3A2E"), "Atelier": ("#D9EAE8", "#2B5753"), "Uitslag": ("#E8EAED", "#4A4F55"),
}
STATUS_COL = {
    "Te beoordelen": ("#F6E7C1", "#6B4E0C"), "Op de website": ("#D6E9D8", "#24502C"), "Verlopen": ("#ECECEC", "#6F6F6F"),
    "Afgewezen": ("#EFD9D6", "#7A2E25"), "Automatisch": ("#E8EAED", "#4A4F55"),
    "Aangemeld": ("#D6E9D8", "#24502C"), "Te doen": ("#F6E7C1", "#6B4E0C"), "Overgeslagen": ("#ECECEC", "#6F6F6F"),
    "Wordt gelezen": ("#D6E9D8", "#24502C"), "Kapot": ("#EFD9D6", "#7A2E25"), "Waarschuwing": ("#F6E7C1", "#6B4E0C"),
    "Gepauzeerd": ("#ECECEC", "#6F6F6F"),
}
SOON, NEAR = ("#F3DAD5", "#7A2E25"), ("#F8ECD3", "#6B4E0C")
TYPE_NL = {"open call": "Open call", "grant": "Subsidie", "residency": "Residentie", "prize": "Prijs",
           "commission": "Opdracht", "programme": "Programma", "other": "Anders"}
KIND_NL = {"exhibition": "Expositie", "event": "Evenement", "news": "Nieuws", "paid_work": "Betaald werk",
           "studio_space": "Atelier", "result": "Uitslag"}
REVIEW_NL = {"New": "Te beoordelen", "Approved": "Op de website", "Rejected": "Afgewezen", "Auto": "Automatisch"}
CARRIES_NL = {"open calls": "open calls", "residencies": "residenties", "grants": "subsidies", "commissions": "opdrachten",
              "prizes": "prijzen", "exhibitions": "exposities", "jobs": "vacatures", "studios": "ateliers"}
FREQ_NL = {"weekly": "wekelijks", "monthly": "maandelijks", "irregular": "af en toe", "quarterly": "per kwartaal"}
PROVINCES = {
    "Gelderland": "arnhem nijmegen apeldoorn zutphen ede doetinchem wageningen tiel harderwijk culemborg winterswijk gelderland",
    "Overijssel": "deventer enschede almelo diepenheim zwolle hengelo kampen overijssel",
    "Utrecht": "utrecht amersfoort nieuwegein",
    "Noord-Holland": "amsterdam haarlem hoorn alkmaar zaandam zaanstad hilversum vijfhuizen noord-holland",
    "Zuid-Holland": "den haag rotterdam delft leiden dordrecht schiedam zoetermeer vlaardingen zuid-holland",
    "Noord-Brabant": "tilburg breda helmond eindhoven bosch brabant",
    "Limburg": "maastricht heerlen venlo sittard limburg", "Zeeland": "middelburg vlissingen terneuzen borsele zeeland",
    "Groningen": "groningen bellingwolde westerwolde ten boer", "Friesland": "leeuwarden friesland fryslân beetsterzwaag",
    "Drenthe": "assen emmen dwingeloo havelte drenthe", "Flevoland": "almere lelystad flevoland",
    "Landelijk": "nederland national landelijk", "Internationaal": "international internationaal europe europa",
}
PROV_ORDER = ["Gelderland", "Noord-Holland", "Landelijk", "Overijssel", "Utrecht", "Zuid-Holland"]


def province(*texts) -> str:
    t = " ".join(x for x in texts if x).lower()
    for prov, towns in PROVINCES.items():
        if any(re.search(r"\b" + re.escape(w) + r"\b", t) for w in towns.split()):
            return prov
    return ""


def host(url: str) -> str:
    from .newsletters import host as h
    return h(url)


def nl_date(iso: str) -> str:
    try:
        return datetime.fromisoformat(iso[:10]).strftime("%d-%m-%Y")
    except (TypeError, ValueError):
        return ""


# ---------------------------------------------------------------- a tab: cells, styles, borders
class Tab:
    def __init__(self, name: str, widths: list[int]):
        self.name, self.widths = name, widths
        self.cells: dict[tuple[int, int], dict] = {}
        self.heights: dict[int, int] = {}
        self.merges: list[list[int]] = []
        self.borders: list[dict] = []
        self.groups: list[dict] = []
        self.freeze = 0
        self.rows = 0
        self.filter = None

    def put(self, r, c, v="", **st):
        cell = self.cells.setdefault((r, c), {})
        if v is not None:
            cell["v"] = v
        cell.update({k: x for k, x in st.items() if x is not None})
        self.rows = max(self.rows, r + 1)

    def style_row(self, r, c0, c1, **st):
        for c in range(c0, c1 + 1):
            self.put(r, c, None, **st)

    def merge(self, r, c, nc):
        if nc > 1:
            self.merges.append([r, c, 1, nc])

    def border(self, r, c, nr, nc, color, top=None, left=None, bottom=None, right=None, vertical=None, horizontal=None):
        self.borders.append({"r": r, "c": c, "nr": nr, "nc": nc, "color": color, "top": top, "left": left,
                             "bottom": bottom, "right": right, "vertical": vertical, "horizontal": horizontal})

    def block(self, r0, r1, c0, c1, header=(), totals=(), groups=()):
        """A boxed table like the belasting sheet: yellow lines between the
        columns, grey on the outside, grey lines around header and group rows,
        a dark line above totals."""
        n, w = r1 - r0 + 1, c1 - c0 + 1
        self.border(r0, c0, n, w, YELLOW, vertical=True)
        self.border(r0, c0, n, 1, GREY, left=True)
        self.border(r0, c1, n, 1, GREY, right=True)
        for r in header:
            self.border(r, c0, 1, w, GREY, top=True, bottom=True)
            self.style_row(r, c0, c1, bold=True, align="center", bg="#FFFFFF")
            self.heights[r] = 30
        for r in groups:
            self.border(r, c0, 1, w, GREY, top=True, bottom=True)
            self.style_row(r, c0, c1, bold=True, bg=TOTAL)
        for r in totals:
            self.border(r, c0, 1, w, DARK, top=True)
            self.border(r, c0, 1, w, GREY, bottom=True)
            self.style_row(r, c0, c1, bold=True, bg=TOTAL)
        self.border(r1, c0, 1, w, GREY, bottom=True)

    def group(self, r0, r1, collapsed=False):
        if r1 >= r0:
            self.groups.append({"r": r0, "n": r1 - r0 + 1, "collapsed": collapsed})

    def plan(self) -> dict:
        R, C = self.rows, len(self.widths)
        grid = lambda key, default: [[self.cells.get((r, c), {}).get(key, default) for c in range(C)] for r in range(R)]
        values = [[("" if v is None else v) for v in row] for row in grid("v", "")]
        return {"name": self.name, "widths": self.widths, "values": values,
                "bg": grid("bg", "#FFFFFF"), "fg": grid("fg", INK),
                "bold": [[bool(b) for b in row] for row in grid("bold", False)],
                "italic": [[bool(b) for b in row] for row in grid("italic", False)],
                "align": grid("align", "left"), "size": grid("size", 9),
                "notes": grid("note", ""), "fmt": grid("fmt", ""), "filter": self.filter,
                "heights": {str(k): v for k, v in self.heights.items()}, "merges": self.merges,
                "borders": self.borders, "groups": self.groups, "freeze": self.freeze}


def link(url: str, text: str = "open") -> str:
    if not url or not url.startswith(("http", "mailto:")):
        return ""
    return f'=HYPERLINK("{url.replace(chr(34), "%22")}","{text}")'


def date_cell(d: date) -> str:
    """A real date in the sheet (sorts and filters as a date), shown as 15-01-2027."""
    return f"=DATE({d.year},{d.month},{d.day})"


# ---------------------------------------------------------------- short texts
def short(text: str, n: int) -> str:
    text = re.sub(r"\s+", " ", (text or "")).strip()
    if len(text) <= n:
        return text
    cut = text[:n - 1].rsplit(" ", 1)[0].rstrip(",;:·–-")
    return cut + "…"


def short_title(title: str, organizer: str) -> str:
    t = re.sub(r"\s+", " ", title or "").strip()
    t = re.sub(r"^(open call|oproep|call for applications)\b\s*[:\-–]?\s*", "", t, flags=re.I) or t
    org = (organizer or "").strip()
    if org and t.lower().startswith(org.lower()) and len(t) > len(org) + 5:
        t = t[len(org):].lstrip(" :-–")
    if len(t) > 42 and " – " in t:
        t = t.split(" – ")[0]
    if len(t) > 42 and " (" in t:
        t = t.split(" (")[0]
    return short(t[:1].upper() + t[1:], 46)


def short_org(name: str) -> str:
    n = re.sub(r"\s*\(.*?\)", "", name or "").strip()
    n = n.split(" | ")[0].split(" / ")[0]
    return short(n, 30)


AMOUNT = re.compile(r"(?:(tot|max\.?|maximaal|t/m|up to)\s*)?€\s?\d[\d.,]*(?:\s?(?:-|–|tot)\s?€?\s?\d[\d.,]*)?", re.I)


MONEY_WORDS = (("stipendium", "stipend"), ("stipend", "stipend"), ("honorarium", "fee"), ("fee", "fee"),
               ("lening", "loan"), ("loan", "loan"), ("verblijf", "stay"), ("budget", "budget"), ("atelier", "studio"))
MONEY_NL = {"stipend": "stipendium", "fee": "honorarium", "loan": "lening", "stay": "verblijf", "budget": "budget", "studio": "atelier"}


def money_parts(text: str) -> dict:
    """{'upto': True, 'amount': '€ 10.000'} or {'word': 'stipend'} or {} - for the sheet and the site."""
    t = (text or "").replace("EUR ", "€").replace("euro", "€")
    m = AMOUNT.search(t)
    if m:
        s = re.sub(r"€\s?", "€ ", m.group(0)).strip().rstrip(",.;")
        upto = bool(re.match(r"(tot|max\.?|maximaal|t/m|up to)\b", s, re.I))
        s = re.sub(r"^(tot|max\.?|maximaal|t/m|up to)\s*", "", s, flags=re.I)
        return {"upto": upto, "amount": s}
    low = t.lower()
    for word, key in MONEY_WORDS:
        if word in low:
            return {"word": key}
    return {}


def short_money(text: str) -> str:
    """'Kunstprojecten tot €10.000 per aanvraag; ...' -> 'tot € 10.000'."""
    m = money_parts(text)
    if "amount" in m:
        return ("tot " if m["upto"] else "") + m["amount"]
    if "word" in m:
        return MONEY_NL[m["word"]]
    return short(text, 18) if text else ""


def short_fee(text: str) -> str:
    t = (text or "").strip().lower()
    if not t or t in ("0", "€0", "€ 0", "gratis", "geen", "nee", "free", "none", "–", "-") or "geen" in t or "gratis" in t:
        return ""
    return short_money(text) or short(text, 12)


WHO_NL = {"orgs": "alleen instellingen", "collectives": "collectieven", "everyone": "iedereen",
          "students": "ook studenten"}


def who_tags(r: dict) -> list:
    """Who can apply, as short tags: [['starters', 4], ['age', 35], ['from', 'Drenthe'], ...]."""
    out = []
    for t in _who_nl(r, raw=True):
        out.append(t)
    return out


def short_who(r: dict) -> str:
    tags = _who_nl(r, raw=True)
    if tags and tags[0][0] == "text":
        return tags[0][1]
    words = []
    for k, v in tags:
        words.append(WHO_NL.get(k) or {"starters": f"starters ≤ {v} jr" if v else "starters", "age": f"tot {v} jaar",
                                       "from": f"uit {v}"}.get(k, str(v)))
    return " · ".join(words) or "–"


def _who_nl(r: dict, raw: bool = False) -> list:
    """Who can apply, in a few words, from the fields the reader filled in
    or from the sentence on the page."""
    tags = []
    text = (r.get("who_can_apply") or "").lower()
    app = r.get("applicant") or ""
    orgs = re.search(r"stichting|vereniging|organisatie|instelling", text)
    people = re.search(r"kunstenaar|maker|(?<!geen )individu|particulier|zzp", text)
    if app == "organisation" or (orgs and not people):
        tags.append(["orgs", None])
    elif orgs and people:
        tags.append(["everyone", None])
    elif app == "collective":
        tags.append(["collectives", None])
    if r.get("years_max") or re.search(r"start|jong talent|beginnend|recent afgestudeerd|debuut|alumni|pas afgestudeerd|emerging", text):
        tags.append(["starters", r.get("years_max")])
    if r.get("max_age"):
        tags.append(["age", r["max_age"]])
    elif m := re.search(r"(?:t/m|tot|onder|jonger dan|max\.?|under|up to)\s*(\d{2})\s*(?:jaar|years)", text):
        tags.append(["age", int(m.group(1))])
    if r.get("students_ok") == 1 or "student" in text:
        tags.append(["students", None])
    res = r.get("residence") or ""
    prov = province(res, text) if (res or re.search(r"\b(uit|in|wonend|woonachtig|gevestigd)\b", text)) else ""
    city = re.search(r"\b(haagse|amsterdamse|rotterdamse|haarlemse|arnhemse|nijmeegse|utrechtse|leidse|zwolse)\b", text)
    if city:
        tags.append(["from", {"haagse": "Den Haag", "amsterdamse": "Amsterdam", "rotterdamse": "Rotterdam",
                              "haarlemse": "Haarlem", "arnhemse": "Arnhem", "nijmeegse": "Nijmegen", "utrechtse": "Utrecht",
                              "leidse": "Leiden", "zwolse": "Zwolle"}[city.group(1)]])
    elif prov and prov not in ("Landelijk", "Internationaal"):
        tags.append(["from", prov])
    if not tags:
        if re.search(r"international|iedereen|all artists|wereldwijd", text):
            return [["everyone", None]]
        txt = short(r.get("who_can_apply") or "", 28)
        return [["text", txt]] if txt else []
    return tags


def bucket(o: dict) -> str:
    if o["status"] in ("Verlopen",) or (o["days"] is not None and o["days"] < 0):
        return "verlopen"
    n = o["days"]
    if n is None:
        return "doorlopend"
    return "binnen 2 weken" if n <= 14 else "binnen een maand" if n <= 31 else "1–3 maanden" if n <= 92 else "later"


# ---------------------------------------------------------------- the data
def _opps(con, today: date) -> list[dict]:
    out = []
    for r in con.execute("SELECT * FROM calls"):
        r = dict(r)
        d = None
        try:
            d = date.fromisoformat(r["deadline"]) if r["deadline"] else None
        except ValueError:
            pass
        status = REVIEW_NL.get(r["review"], r["review"] or "")
        if status == "Op de website" and (r["status"] == "Closed" or (d and d < today)):
            status = "Verlopen"
        soort = TYPE_NL.get(r["type"] or "open call", "Open call")
        rolling = not d and (r.get("timing") == "rolling" or "doorlopend" in (r["deadline_text"] or "").lower())
        if rolling and soort in ("Anders", "Programma"):
            soort = "Open call"
        out.append({"d": d, "days": (d - today).days if d else None, "rolling": rolling,
                    "dtext": r["deadline_text"] or "", "inst": r["organizer"] or "", "titel": r["title"] or "",
                    "wat": r.get("listing_title") or r["title"] or "",
                    "lt": bool(r.get("listing_title")), "sam": r.get("summary") or "", "soort": soort, "plaats": r["place"] or "",
                    "prov": province(r["place"], r.get("residence") or "", r["organizer"] or ""),
                    "voor": r["who_can_apply"] or "", "voor_kort": short_who(r),
                    "verg": r["pays_artist"] or "", "kosten": r["entry_fee"] or "",
                    "status": status, "why": r.get("reject_reason") or "", "via": r["found_via"] or "",
                    "link": r["link"] or "", "notes": r["notes"] or ""})
    return out


def _items(con) -> list[dict]:
    out = []
    for r in con.execute("SELECT * FROM items WHERE review != 'Rejected'"):
        r = dict(r)
        d = None
        try:
            d = date.fromisoformat(r["starts"]) if r["starts"] else None
        except ValueError:
            pass
        end = nl_date(r["ends"] or "")
        out.append({"soort": KIND_NL.get(r["kind"], r["kind"] or ""), "status": "Andere vondst",
                    "inst": r["organizer"] or r["venue"] or "", "wat": r["title"] or "", "sam": r["summary"] or "",
                    "plaats": r["place"] or "", "prov": province(r["place"]), "d": d,
                    "when": (f"t/m {end}" if end else r["time_text"] or ""), "link": r["link"] or ""})
    return out


def _orgs(con) -> list[dict]:
    from . import newsletters, runner
    orgs: dict[str, dict] = {}
    try:
        health = runner.source_health(con)
    except Exception:
        health = {}
    for s in con.execute("SELECT * FROM sources"):
        h = host(s["url"])
        hl = (health.get(s["name"]) or {}).get("health")
        site = "gepauzeerd" if not s["active"] else "kapot" if hl == "broken" else "let op" if hl == "warning" else "wordt gelezen"
        o = orgs.setdefault(h, {"host": h, "name": s["name"], "place": s["place"] or "", "site": site, "nl": "",
                                "letter": None, "found": 0, "onsite": 0, "url": s["url"]})
        if o["site"] == "gepauzeerd" and site != "gepauzeerd":
            o["site"] = site
    letters = []                                 # reading only: making the sheet never changes the data
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='newsletters'").fetchone():
        letters = newsletters.listing(con)
    for n in letters:
        h = n["id"]
        o = orgs.setdefault(h, {"host": h, "name": n["organisation"] or n["name"], "place": n["region"] or "", "site": "",
                                "nl": "", "letter": None, "found": 0, "onsite": 0, "url": n["site"]})
        o["nl"] = {"todo": "te doen", "subscribed": "aangemeld", "skip": "overgeslagen"}.get(n["status"], "te doen")
        o["letter"] = n
    for r in con.execute("SELECT link, review FROM calls"):
        h = host(r["link"])
        if h in orgs:
            orgs[h]["found"] += 1
            orgs[h]["onsite"] += r["review"] == "Approved"
    try:
        about = {r[0]: r[1] for r in con.execute("SELECT host, about FROM org_about")}
    except Exception:
        about = {}
    for o in orgs.values():
        o["about"] = about.get(o["host"], "")
        o["prov"] = province(o["place"], (o["letter"] or {}).get("region") or "")
    return list(orgs.values())


def _summary_block(t: Tab, r: int, title_cols: list, rows: list, total=None, note_col=None):
    """A small boxed table at the top, like the quarters in the belasting sheet."""
    for c, text in title_cols:
        t.put(r, c, text)
    for i, cells in enumerate(rows):
        rr = r + 1 + i
        t.style_row(rr, title_cols[0][0], title_cols[-1][0], bg=BAND if i % 2 else None)
        for c, v, st in cells:
            t.put(rr, c, v, **st)
    end = r + len(rows)
    if total:
        end += 1
        for c, v, st in total:
            t.put(end, c, v, **st)
    t.block(r, end, title_cols[0][0], title_cols[-1][0], header=[r], totals=[end] if total else [])
    return end


# ---------------------------------------------------------------- tab 1: Overzicht
STATUS_ORDER = {"Te beoordelen": 0, "Op de website": 1, "Andere vondst": 2, "Verlopen": 3, "Afgewezen": 4}
SOORT_ORDER = ["Open call", "Residentie", "Subsidie", "Prijs", "Opdracht"]


def tab_overzicht(con, today: date) -> Tab:
    #     A   B    C    D    E    F    G    H    I    J    K    L   M    N
    W = [18, 104, 96, 112, 90, 104, 180, 260, 300, 150, 110, 64, 40]
    t = Tab("Overzicht", W)
    opps, items = _opps(con, today), _items(con)
    t.put(0, 1, "Open Calls", bold=True, size=16)
    t.merge(0, 1, 2)
    last = con.execute("SELECT max(finished) FROM runs").fetchone()[0]
    when = datetime.fromisoformat(last).astimezone().strftime("%d-%m-%Y %H:%M") if last else "nog geen run"
    t.put(0, 3, f"Laatste run {when} · beslissen doe je in de admin · filter met de knopjes in de kopregel van de lijst "
                "· ga met de muis op ‘Wat’ staan voor alle details", fg=MUTE, size=8)
    t.merge(0, 3, 8)
    t.heights[0] = 30

    # --- summary per soort (numbers only, no colours)
    live = [o for o in opps if o["status"] in ("Te beoordelen", "Op de website")]
    rows = []
    for s in SOORT_ORDER:
        mine = [o for o in live if o["soort"] == s]
        up = sorted([o for o in mine if o["d"] and o["days"] >= 0], key=lambda o: o["d"])
        nx = up[0] if up else None
        soon = sum(1 for o in mine if o["days"] is not None and 0 <= o["days"] <= 14)
        rows.append([(1, s, {}),
                     (2, sum(o["status"] == "Te beoordelen" for o in mine) or "–", {"align": "center"}),
                     (3, sum(o["status"] == "Op de website" for o in mine) or "–", {"align": "center"}),
                     (4, soon or "–", {"align": "center", "fg": SOON[1] if soon else MUTE, "bold": bool(soon)}),
                     (5, sum(1 for o in mine if o["rolling"]) or "–", {"align": "center"}),
                     (6, f'{nx["d"]:%d-%m-%Y} · {short_org(nx["inst"])}' if nx else "–", {"fg": None if nx else MUTE})])
        t.merge(2 + len(rows), 6, 2)
    tot = [(1, "Totaal", {}), (2, sum(o["status"] == "Te beoordelen" for o in live), {"align": "center"}),
           (3, sum(o["status"] == "Op de website" for o in live), {"align": "center"}),
           (4, sum(1 for o in live if o["days"] is not None and 0 <= o["days"] <= 14), {"align": "center"}),
           (5, sum(1 for o in live if o["rolling"]), {"align": "center"}),
           (6, f"+ {len(items)} andere vondsten · {sum(o['status'] == 'Afgewezen' for o in opps)} afgewezen", {"fg": MUTE})]
    end = _summary_block(t, 2, [(1, "Soort"), (2, "Te beoordelen"), (3, "Op de website"), (4, "Binnen 2 weken"),
                                (5, "Doorlopend"), (6, "Eerstvolgende deadline"), (7, "")], rows, tot)
    t.merge(2, 6, 2); t.merge(end, 6, 2)

    # --- the list: one flat table with a filter, like the belasting sheet
    r = end + 2
    head = r
    H = ["", "Status", "Deadline", "Wanneer", "Soort", "Provincie", "Instelling", "Wat", "Kort", "Voor wie",
         "Vergoeding", "Kosten", "Link"]
    for c, text in enumerate(H):
        if c:
            t.put(r, c, text)
    entries = [dict(o, kind="opp") for o in opps] + [dict(i, kind="item") for i in items]
    entries.sort(key=lambda o: (STATUS_ORDER.get(o["status"], 9), o.get("d") is None, o.get("d") or date.max,
                                o["inst"].lower()))
    r += 1
    for i, o in enumerate(entries):
        grey = o["status"] in ("Verlopen", "Afgewezen")
        fg = MUTE if grey else None
        t.style_row(r, 1, 12, bg=BAND if i % 2 else None, fg=fg)
        t.put(r, 1, o["status"], bold=o["status"] == "Te beoordelen")
        if o["kind"] == "opp":
            n = o["days"]
            col = None if grey or n is None else SOON if 0 <= n <= 14 else NEAR if 0 <= n <= 31 else None
            if o["d"]:
                t.put(r, 2, date_cell(o["d"]), fmt="dd-mm-yyyy", bg=col and col[0], fg=col and col[1], bold=col is SOON)
            else:
                t.put(r, 2, "doorlopend" if o["rolling"] else "–", fg=MUTE)
            t.put(r, 3, bucket(o))
            t.put(r, 10, short_money(o["verg"]) or "–", fg=fg if short_money(o["verg"]) else MUTE)
            t.put(r, 11, short_fee(o["kosten"]))
            t.put(r, 9, o["voor_kort"])
            detail = [o["wat"], "", o["sam"],
                      f"Deadline: {o['dtext']}" if o["dtext"] else "",
                      f"Voor wie: {o['voor']}" if o["voor"] else "",
                      f"Vergoeding: {o['verg']}" if o["verg"] else "",
                      f"Kosten: {o['kosten']}" if o["kosten"] else "",
                      f"Afgewezen: {o['why']}" if o["why"] else "",
                      f"Gevonden via: {o['via']}" if o["via"] else "",
                      f"Let op: {o['notes']}" if o["notes"] else ""]
        else:
            if o["d"]:
                t.put(r, 2, date_cell(o["d"]), fmt="dd-mm-yyyy")
            t.put(r, 3, o["when"] or "–", fg=MUTE)
            detail = [o["wat"], "", o["sam"], o["when"]]
        t.put(r, 4, o["soort"])
        t.put(r, 5, o["prov"] or "–", fg=fg if o["prov"] else MUTE)
        t.put(r, 6, short_org(o["inst"]))
        t.put(r, 7, short(o["wat"], 60) if o.get("lt") else short_title(o["wat"], o["inst"]), note="\n".join(x for x in detail if x is not None).strip())
        t.put(r, 8, short(o["sam"], 52) if o["sam"] else "")
        t.put(r, 12, link(o["link"]), fg=fg or "#1155CC")
        r += 1
    t.block(head, r - 1, 1, 12, header=[head])
    t.filter = {"r": head, "c": 1, "nr": r - head, "nc": 12, "hide": {"1": ["Afgewezen"]}}
    return t


# ---------------------------------------------------------------- tab 2: Instellingen
def tab_instellingen(con, today: date) -> Tab:
    #     A    B    C    D    E    F   G   H    I    J    K
    W = [18, 220, 330, 104, 104, 64, 58, 100, 84, 200, 90]
    t = Tab("Instellingen", W)
    orgs = _orgs(con)
    t.put(0, 1, "Instellingen", bold=True, size=16)
    t.put(0, 2, "Eén regel per organisatie: wat het is, of we hun site lezen, wat het opleverde en of je op hun "
                "nieuwsbrief zit · filter met de knopjes in de kopregel", fg=MUTE, size=8)
    t.merge(0, 2, 8)
    t.heights[0] = 30
    sites = [o for o in orgs if o["site"]]
    letters = [o for o in orgs if o["nl"]]
    cnt = lambda lst, k, v: sum(o[k] == v for o in lst)
    rows = [
        [(1, "Websites", {}), (2, f"{cnt(sites, 'site', 'wordt gelezen')} gelezen · {cnt(sites, 'site', 'let op')} let op · "
                                  f"{cnt(sites, 'site', 'gepauzeerd')} gepauzeerd", {}),
         (3, f"{cnt(sites, 'site', 'kapot')} kapot", {"fg": SOON[1] if cnt(sites, 'site', 'kapot') else MUTE})],
        [(1, "Nieuwsbrieven", {}), (2, f"{cnt(letters, 'nl', 'aangemeld')} aangemeld · {cnt(letters, 'nl', 'te doen')} te doen", {}),
         (3, "aanmelden met het Gmail-adres van de site", {"fg": MUTE})],
    ]
    tot = [(1, "Totaal", {}), (2, f"{len(orgs)} organisaties · {sum(o['found'] for o in orgs)} gevonden · "
                                  f"{sum(o['onsite'] for o in orgs)} op de website", {}), (3, "", {})]
    end = _summary_block(t, 2, [(1, "Onderdeel"), (2, "Stand"), (3, "Te doen"), (4, ""), (5, "")], rows, tot)
    for rr in range(2, end + 1):
        t.merge(rr, 3, 3)

    r = end + 2
    head = r
    for c, text in enumerate(["", "Instelling", "Wat is het", "Provincie", "Website", "Gevonden", "Op site",
                              "Nieuwsbrief", "Aanmelden", "Wat zit erin", "Hoe vaak"]):
        if c:
            t.put(r, c, text)
    rank = {p: i for i, p in enumerate(PROV_ORDER)}
    orgs.sort(key=lambda o: (rank.get(o["prov"], 9), -(o["onsite"] * 10 + o["found"]), not o["nl"], o["name"].lower()))
    r += 1
    for i, o in enumerate(orgs):
        t.style_row(r, 1, 10, bg=BAND if i % 2 else None)
        letter = o["letter"] or {}
        t.put(r, 1, short_org(o["name"]))
        t.put(r, 2, short(o["about"], 60) if o["about"] else "–", fg=None if o["about"] else MUTE,
              note=o["about"] if len(o["about"]) > 60 else None)
        t.put(r, 3, o["prov"] or "–", fg=None if o["prov"] else MUTE)
        t.put(r, 4, o["site"] or "geen bron", fg=SOON[1] if o["site"] == "kapot" else (MUTE if o["site"] in ("", "gepauzeerd") else None))
        t.put(r, 5, o["found"] or "–", align="center", fg=None if o["found"] else MUTE)
        t.put(r, 6, o["onsite"] or "–", align="center", fg=None if o["onsite"] else MUTE)
        t.put(r, 7, o["nl"] or "–", fg=MUTE if o["nl"] in ("", "overgeslagen") else None, bold=o["nl"] == "te doen")
        if o["nl"]:
            how = letter.get("how") or "form"
            t.put(r, 8, link("mailto:" + how[6:].strip(), "mail") if how.startswith("email:")
                  else link(letter.get("signup_url") or letter.get("site") or "", "aanmelden"), fg="#1155CC")
            t.put(r, 9, ", ".join(CARRIES_NL.get(x, x) for x in letter.get("carries") or []))
            t.put(r, 10, FREQ_NL.get(letter.get("frequency") or "", ""), fg=MUTE)
        r += 1
    t.block(head, r - 1, 1, 10, header=[head])
    t.filter = {"r": head, "c": 1, "nr": r - head, "nc": 10, "hide": {}}
    return t


# ---------------------------------------------------------------- tab 3: Uitleg
def tab_lijsten() -> Tab:
    t = Tab("Uitleg", [18, 160, 420])
    t.put(0, 1, "Uitleg", bold=True, size=16)
    t.heights[0] = 30
    rows = [
        ("Kleuren", "In Overzicht heeft alleen de deadline kleur: rood = binnen 2 weken, geel = binnen een maand.", None),
        ("", "Grijze regels zijn verlopen of afgewezen. Verder is alles zwart op wit.", None),
        ("Filteren", "Klik op het driehoekje in een kopregel (Status, Wanneer, Soort, Provincie …).", None),
        ("", "Afgewezen staat standaard uit; zet hem aan in het filter op Status.", None),
        ("Details", "Ga met de muis op een cel in ‘Wat’ staan: daar staan de hele tekst, voor wie, geld, kosten.", None),
        ("Wanneer", "binnen 2 weken · binnen een maand · 1–3 maanden · later · doorlopend · verlopen", None),
        ("Status", "Te beoordelen (wacht op jou in de admin) · Op de website · Andere vondst · Verlopen · Afgewezen", None),
        ("Wie leest", f"Elke dag {config.DAILY_RUN_UTC} UTC leest Claude Haiku alle bronnen en de nieuwsbrieven; "
                      f"om de {config.ZOEKTOCHT_EVERY_DAYS // 7} weken op maandag zoeken agents op het web.", None),
    ]
    r = 2
    t.put(r, 1, "Onderwerp"); t.put(r, 2, "Hoe het werkt")
    for i, (a, b, _) in enumerate(rows):
        rr = r + 1 + i
        t.style_row(rr, 1, 2, bg=BAND if i % 2 else None)
        t.put(rr, 1, a, bold=bool(a)); t.put(rr, 2, b)
    t.block(r, r + len(rows), 1, 2, header=[r])
    t.put(r + len(rows) + 2, 1, "Voorbeeld", bold=True)
    t.put(r + len(rows) + 2, 2, "15-01-2027 (binnen 2 weken)", bg=SOON[0], fg=SOON[1], bold=True)
    t.put(r + len(rows) + 3, 2, "05-02-2027 (binnen een maand)", bg=NEAR[0], fg=NEAR[1])
    # the "Websites" tab is fed by websites.csv (pipeline/websites.py), not by this plan
    w = r + len(rows) + 5
    t.put(w, 1, "Websites", bold=True)
    for i, line in enumerate([
            "In gebruik = we lezen hem elke dag. Staat klaar = zit in het programma, maar staat uit.",
            "Nog toevoegen = kennen we, lezen we nog niet. Kapot = lezen lukte de laatste keer niet.",
            "Zelf bekijken = oproepenborden; het programma leest ze niet. Niet gebruiken = de site weigert programma's.",
            "Aan- en uitzetten doe je in de admin. Het tabblad ‘Websites data’ voedt de lijst; laat dat staan."]):
        t.put(w + i, 2, line)
    return t


# ---------------------------------------------------------------- tab 4: the data behind "Voor mij"
# "Voor mij" itself is made in the sheet and never repainted: one fixed row per
# call, found by its key, with your own Stand and Notitie next to it. The
# formulas here compare every call with the hidden tab "Mijn gegevens".
MIJ = ["Kan ik?", "Deadline", "Nog", "Soort", "Wat", "Instelling", "Vergoeding", "Voorwaarden", "Kort", "Sleutel",
       "Link", "Volgorde", "Wonen of werken in", "Alleen voor", "Jaren vanaf", "Jaren t/m", "Leeftijd t/m", "Alumni van",
       "Let op", "Status", "Voor wie", "Provincie", "Waarom niet", "Uitzoeken"]
MIJ_TAB = "Voor mij data"
# where your answers are on "Mijn gegevens"
ME = {"town": "$C$3", "province": "$C$4", "work": "$C$5", "work_province": "$C$6", "school": "$C$7", "years": "$C$8",
      "age": "$C$9"}


def mij_formulas(n: int, sep: str = ",") -> dict[int, str]:
    """Row n (as the sheet counts) of the formula columns."""
    me = {k: f"'Mijn gegevens'!{v}" for k, v in ME.items()}
    years, age, school = me["years"], me["age"], me["school"]
    places = f'"(?i)(^|, )("&TEXTJOIN("|",TRUE,{me["town"]},{me["province"]},{me["work"]},{me["work_province"]},"Nederland")&")(,|$)"'
    no = (f'=TEXTJOIN(" · ",TRUE,IF(N{n}<>"","Alleen voor "&N{n},""),'
          f'IF(OR(M{n}="",M{n}="?"),"",IF(REGEXMATCH(M{n},{places}),"","Je woont of werkt niet in "&M{n})),'
          f'IF(OR(O{n}="",{years}=""),"",IF({years}<O{n},"Vraagt minstens "&O{n}&" jaar praktijk, jij hebt "&{years},"")),'
          f'IF(OR(P{n}="",{years}=""),"",IF({years}>P{n},"Hoogstens "&P{n}&" jaar praktijk, jij hebt "&{years},"")),'
          f'IF(OR(Q{n}="",{age}=""),"",IF({age}>Q{n},"Tot en met "&Q{n}&" jaar, jij bent "&{age},"")),'
          f'IF(OR(R{n}="",{school}=""),"",IF(REGEXMATCH(R{n},"(?i)"&{school}),"","Alleen oud-studenten van "&R{n}&", jij deed "&{school})))')
    ask = (f'=TEXTJOIN(" · ",TRUE,IF(M{n}="?","moet je er wonen of werken? Staat niet duidelijk vermeld",""),'
           f'IF(AND({years}="",O{n}&P{n}<>""),"praktijk: "&IF(O{n}="","tot "&P{n},IF(P{n}="","vanaf "&O{n},O{n}&" tot "&P{n}))&" jaar",""),'
           f'IF(AND({age}="",Q{n}<>""),"leeftijd t/m "&Q{n},""),'
           f'IF(AND({school}="",R{n}<>""),"oud-studenten van "&R{n},""),S{n})')
    out = {0: f'=IF(W{n}<>"","Nee",IF(X{n}<>"","Uitzoeken","Ja"))',
           2: f'=IF(ISNUMBER(B{n}),B{n}-TODAY(),"")',
           7: f'=IF(W{n}<>"",W{n},IF(X{n}<>"","Check: "&X{n},U{n}))',
           11: f'=IF(A{n}="Ja",1,IF(A{n}="Uitzoeken",2,3))', 22: no, 23: ask}
    if sep != ",":              # a Dutch sheet wants ; between arguments, outside quotes only
        out = {k: "".join(p if i % 2 else p.replace(",", sep) for i, p in enumerate(re.split(r'("[^"]*")', f)))
               for k, f in out.items()}
    return out


def mij_row(o: dict, rules: dict, key: str = "") -> list:
    """The plain columns of one call (the formula columns stay empty)."""
    b = lambda v: "" if v is None else v
    return ["", date_cell(o["d"]) if o["d"] else "doorlopend" if o["rolling"] else "onbekend", "", o["soort"],
            o["wat"], short_org(o["inst"]), short_money(o["verg"]) or "", "", o["sam"], key, o["link"], "",
            rules["residence"], rules["only_for"] or ("instellingen" if rules["orgs_only"] else ""),
            b(rules["years_min"]), b(rules["years_max"]), b(rules["max_age"]), rules["alumni_of"], rules["note"],
            o["status"], o["voor"], o["prov"], "", ""]


def tab_mij_data(con, today: date) -> Tab:
    from . import rules
    t = Tab(MIJ_TAB, [80, 80, 50, 80, 260, 170, 110, 260, 260, 80, 200, 60, 200, 110, 70, 70, 70, 110, 220, 100, 260,
                      100, 220, 220])
    for c, h in enumerate(MIJ):
        t.put(0, c, h, bold=True)
    # what you moved to "news" is off the website, but it can still be something for you
    keep = "(review IN ('New','Approved') OR (review='Rejected' AND reject_reason='moved to news'))"
    by_call = {(r["link"] or "", r["title"] or ""): (rules.of(dict(r)), r["key"])
               for r in con.execute(f"SELECT * FROM calls WHERE {keep}")}
    opps = [o for o in _opps(con, today) if (o["link"], o["titel"]) in by_call and o["status"] != "Verlopen"
            and not (o["status"] == "Afgewezen" and by_call[(o["link"], o["titel"])][0]["residence"] == "?")
            and not (o["d"] and o["d"] < today)]
    opps.sort(key=lambda o: (o["d"] is None, o["d"] or date.max, o["inst"].lower()))
    for i, o in enumerate(opps):
        row = mij_row(o, *by_call[(o["link"], o["titel"])])
        for c, f in mij_formulas(i + 2).items():
            row[c] = f
        for c, v in enumerate(row):
            t.put(i + 1, c, v, fmt="dd-mm-yyyy" if c == 1 and o["d"] else None)
    return t


# ---------------------------------------------------------------- the whole plan
def plan(con, today: date | None = None) -> dict:
    today = today or date.today()
    tabs = [tab_overzicht(con, today), tab_instellingen(con, today), tab_lijsten(), tab_mij_data(con, today)]
    body = {"tabs": [t.plan() for t in tabs]}
    stamp = __import__("hashlib").sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return {"version": 1, "stamp": stamp, **body}


def write_json(con, path, today: date | None = None) -> bool:
    """Write sheet.json; only when something changed (so a sync without
    changes makes no commit). Returns whether it was written."""
    from pathlib import Path
    text = json.dumps(plan(con, today), ensure_ascii=False, separators=(",", ":"), default=str)
    path = Path(path)
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.write_text(text, encoding="utf-8")
    return True


# ---------------------------------------------------------------- painter 1: .xlsx (first upload)
def to_xlsx(p: dict, path) -> None:
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    wb = Workbook()
    wb.remove(wb.active)
    hexa = lambda h: "FF" + h.lstrip("#").upper()
    for tp in p["tabs"]:
        ws = wb.create_sheet(tp["name"])
        ws.sheet_view.showGridLines = False
        for i, w in enumerate(tp["widths"]):
            ws.column_dimensions[get_column_letter(i + 1)].width = round(w / 7.0, 1)
        sides: dict[tuple[int, int], dict] = {}
        for b in tp["borders"]:
            for r in range(b["r"], b["r"] + b["nr"]):
                for c in range(b["c"], b["c"] + b["nc"]):
                    s = sides.setdefault((r, c), {})
                    if b["top"] and r == b["r"]: s["top"] = b["color"]
                    if b["bottom"] and r == b["r"] + b["nr"] - 1: s["bottom"] = b["color"]
                    if b["left"] and c == b["c"]: s["left"] = b["color"]
                    if b["right"] and c == b["c"] + b["nc"] - 1: s["right"] = b["color"]
                    if b["vertical"]:
                        if c > b["c"]: s["left"] = b["color"]
                        if c < b["c"] + b["nc"] - 1: s["right"] = b["color"]
                    if b["horizontal"]:
                        if r > b["r"]: s["top"] = b["color"]
                        if r < b["r"] + b["nr"] - 1: s["bottom"] = b["color"]
        for r, row in enumerate(tp["values"]):
            for c, v in enumerate(row):
                cell = ws.cell(row=r + 1, column=c + 1)
                fmt = tp["fmt"][r][c]
                if isinstance(v, str) and v.startswith("=DATE("):
                    y, m, d = (int(x) for x in v[6:-1].split(","))
                    cell.value = datetime(y, m, d)
                    cell.number_format = "DD-MM-YYYY"
                elif v != "":
                    cell.value = v
                if tp["notes"][r][c]:
                    cell.comment = Comment(tp["notes"][r][c], "Open Calls", width=320, height=180)
                bg = tp["bg"][r][c]
                if bg and bg.upper() != "#FFFFFF":
                    cell.fill = PatternFill("solid", fgColor=hexa(bg))
                cell.font = Font(name="Arial", size=tp["size"][r][c], bold=tp["bold"][r][c],
                                 italic=tp["italic"][r][c], color=hexa(tp["fg"][r][c] or INK))
                cell.alignment = Alignment(horizontal=tp["align"][r][c], vertical="center")
                s = sides.get((r, c))
                if s:
                    cell.border = Border(**{k: Side(style="thin", color=hexa(v)) for k, v in s.items()})
        for r, h in tp["heights"].items():
            ws.row_dimensions[int(r) + 1].height = h * 0.75
        for m in tp["merges"]:
            ws.merge_cells(start_row=m[0] + 1, start_column=m[1] + 1, end_row=m[0] + m[2], end_column=m[1] + m[3])
        for g in tp["groups"]:
            ws.row_dimensions.group(g["r"] + 1, g["r"] + g["n"], outline_level=1, hidden=g["collapsed"])
        ws.sheet_properties.outlinePr.summaryBelow = False
        f = tp.get("filter")
        if f:
            first = get_column_letter(f["c"] + 1)
            last = get_column_letter(f["c"] + f["nc"])
            ws.auto_filter.ref = f"{first}{f['r'] + 1}:{last}{f['r'] + f['nr']}"
            for col, hidden in (f.get("hide") or {}).items():
                ci = int(col)
                shown = sorted({str(tp["values"][r][ci]) for r in range(f["r"] + 1, f["r"] + f["nr"])} - set(hidden))
                ws.auto_filter.add_filter_column(ci - f["c"], shown)
                for r in range(f["r"] + 1, f["r"] + f["nr"]):
                    if tp["values"][r][ci] in hidden:
                        ws.row_dimensions[r + 1].hidden = True
    wb.save(path)


# ---------------------------------------------------------------- "Wat is het": one line per organisation
ABOUT_SCHEMA = {"type": "object", "properties": {"about": {"type": "string"}}, "required": ["about"]}
ABOUT_PROMPT = """Schrijf in het Nederlands één korte zin (max 14 woorden) over wat deze organisatie is,
voor een kunstenaar die een overzicht leest. Alleen wat uit de tekst blijkt; geen reclametaal.
Organisatie: {name} ({place}) · {url}
Tekst:
{text}"""


def describe_orgs(con, limit: int = 25, log=print) -> int:
    """Fill in 'Wat is het' for organisations that have none yet, with
    Claude Haiku, from a page we already read (no extra visits). A few a day."""
    from . import ai, budget, newsletters
    if config.provider()[0] != "anthropic" or budget.reached(con):
        return 0
    con.execute("CREATE TABLE IF NOT EXISTS org_about (host TEXT PRIMARY KEY, about TEXT, at TEXT)")
    have = {r[0] for r in con.execute("SELECT host FROM org_about")}
    todo = []
    for s in con.execute("SELECT name, url, place FROM sources"):
        h = host(s["url"])
        if h in have or any(t[0] == h for t in todo):
            continue
        p = con.execute("SELECT page_text FROM pages WHERE source=? AND length(coalesce(page_text,'')) > 200 "
                        "ORDER BY length(page_text) LIMIT 1", (s["name"],)).fetchone()
        if p:
            todo.append((h, s["name"], s["place"] or "", s["url"], p[0][:2500]))
    for n in newsletters.listing(con):
        if n["id"] not in have and not any(t[0] == n["id"] for t in todo) and n.get("note"):
            todo.append((n["id"], n["organisation"] or n["name"], n["region"] or "", n["site"], n["note"]))
    started, done = db.now(), 0
    for h, name, place, url, text in todo[:limit]:
        try:
            about = (ai.chat(ABOUT_PROMPT.format(name=name, place=place, url=url, text=text), ABOUT_SCHEMA)
                     .get("about") or "").strip()
        except ai.AIError as e:
            log(f"Descriptions: {e}")
            break
        if about:
            con.execute("INSERT OR REPLACE INTO org_about VALUES (?,?,?)", (h, about[:160], db.now()))
            done += 1
    u = ai.take_usage()
    if u["calls"]:
        con.execute("INSERT INTO runs (source,started,finished,found,judged,opened,new,updated,error,"
                    "tokens_in,tokens_out,cost_usd,items_new) VALUES ('Sheet: descriptions',?,?,?,0,0,?,0,'',?,?,?,0)",
                    (started, db.now(), len(todo), done, u["tokens_in"], u["tokens_out"],
                     config.cost_usd(u["tokens_in"], u["tokens_out"])))
    con.commit()
    if done:
        log(f"Sheet: described {done} organisation(s)")
    return done
