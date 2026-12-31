"""Short titles for the site, named the way ArtConnect names its listings.

The title the program reads off a page is often long or generic ("Oproep
kunstenaars", "Subsidie aanvragen voor regioprojecten in Gelderland"). For
the site and the sheet, Claude Haiku writes a listing title instead:
programme name, then year, then kind; English Title Case, at most 60
characters. Examples from ArtConnect: "West Bay View Foundation Fellowship
2027", "CICA Contemporary Art Solo Show Series Spring 2027", "Open Call for
Photographers — Visual Poetry Journal".

The title waits in `title_new` until you approve it in the admin; only then
is it on the site. A title you type in the admin ("Title on the site") is never overwritten.
A few dozen a day, after the daily run, within the monthly budget."""
from __future__ import annotations

import json

from . import config, db

SCHEMA = {
    "type": "object",
    "properties": {"titles": {"type": "array", "items": {
        "type": "object",
        "properties": {"key": {"type": "string"}, "title": {"type": "string"}},
        "required": ["key", "title"]}}},
    "required": ["titles"],
}

PROMPT = """You write listing titles for a website of open calls, grants and residencies for artists,
in the style of ArtConnect. Rules:
- Lead with the name of the programme, prize or fund; add the year when known, then the kind
  (Open Call, Grant, Residency, Award, Fellowship, Commission). Examples:
  "West Bay View Foundation Fellowship 2027", "Mick Bateman Memorial Award",
  "Buinho FabLab Artist Residency 2027", "Open Call: Lichtkunstfestival 2027 – Nieuwe Horizon".
- When the programme has no name of its own, use the organiser and the kind:
  "Stroom Den Haag PRO Grant", "Gemeente Utrecht Culture Impulse Grant".
- English, Title Case. Keep Dutch proper names as they are (festival, fund, place names).
- At most 60 characters. No quotes, no emoji, no "deadline", no dates other than the year.
- Never generic: not "Open Call for Artists", not "Oproep kunstenaars".
- Use only what the information below says; do not invent a year or a name.

Return one title per key.

{items}"""


def _todo(con, limit: int) -> list[dict]:
    rows = con.execute(
        "SELECT key, title, organizer, type, deadline, place, summary FROM calls "
        "WHERE coalesce(listing_title,'')='' AND coalesce(title_new,'')='' AND review!='Rejected' "
        "ORDER BY CASE review WHEN 'Approved' THEN 0 ELSE 1 END, first_seen DESC LIMIT ?",
        (limit,)).fetchall()
    return [dict(r) for r in rows]


def clean(title: str) -> str:
    t = " ".join((title or "").replace('"', "").replace("“", "").replace("”", "").split())
    if len(t) > 60:
        t = t[:60].rsplit(" ", 1)[0].rstrip(" –-—:,")
    return t


def fill(con, limit: int = 40, batch: int = 10, log=print) -> int:
    """Write listing titles for calls that have none. Returns how many."""
    from . import ai, budget
    if config.provider()[0] != "anthropic" or budget.reached(con):
        return 0
    todo = _todo(con, limit)
    if not todo:
        return 0
    started, done = db.now(), 0
    for i in range(0, len(todo), batch):
        part = todo[i:i + batch]
        items = json.dumps([{k: v for k, v in r.items() if v} for r in part], ensure_ascii=False, indent=0)
        try:
            got = ai.chat(PROMPT.format(items=items), SCHEMA).get("titles") or []
        except ai.AIError as e:
            log(f"Listing titles: {e}")
            break
        keys = {r["key"] for r in part}
        for g in got:
            t = clean(g.get("title", ""))
            if g.get("key") in keys and len(t) >= 4:
                # only where still empty: a title typed in the admin wins
                n = con.execute("UPDATE calls SET title_new=?, updated=? WHERE key=? AND coalesce(listing_title,'')=''",
                                (t, db.now(), g["key"])).rowcount
                done += n
    u = ai.take_usage()
    if u["calls"]:
        con.execute("INSERT INTO runs (source,started,finished,found,judged,opened,new,updated,error,"
                    "tokens_in,tokens_out,cost_usd,items_new) VALUES ('Listing titles',?,?,?,0,0,?,0,'',?,?,?,0)",
                    (started, db.now(), len(todo), done, u["tokens_in"], u["tokens_out"],
                     config.cost_usd(u["tokens_in"], u["tokens_out"])))
    con.commit()
    if done:
        log(f"Listing titles: wrote {done}")
    return done
