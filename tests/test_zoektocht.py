"""Search round: when it is due, asking Claude with web search, saving the finds."""
import json, sys, tempfile
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import ai, config, db, zoektocht as zt  # noqa: E402

FIND = {"title": "Open call Zomerexpo 2027", "organizer": "Kunstpand Arnhem", "summary": "Groepsexpositie in de zomer met honorarium.",
        "type": "open call", "deadline": "2027-02-01", "deadline_text": "1 februari 2027", "place": "Arnhem",
        "who_can_apply": "kunstenaars uit Gelderland", "pays_artist": "€ 250", "entry_fee": None,
        "link": "https://kunstpand.nl/open-call", "evidence": "Insturen kan tot 1 februari 2027", "confidence": 0.9}
GRANT = {"title": "Werkbijdrage starters", "organizer": "Fonds X", "type": "grant", "deadline": None,
         "link": "https://fondsx.nl/start", "summary": "Doorlopend aan te vragen.", "evidence": "Aanvragen kan doorlopend", "confidence": 0.8}
OLD = dict(FIND, title="Open call 2024", deadline="2024-03-01", link="https://old.nl/x")


def reply(text, stop="end_turn", searches=2):
    return {"content": [{"type": "server_tool_use", "name": "web_search"}, {"type": "text", "text": text}],
            "stop_reason": stop, "usage": {"input_tokens": 50000, "output_tokens": 1000,
                                           "server_tool_use": {"web_search_requests": searches}}}


def main():
    old_provider = config.provider
    config.provider = lambda model=None: ("anthropic", "claude-haiku-5-5")
    try:
        # when: Mondays, two weeks apart
        with tempfile.TemporaryDirectory() as d:
            con = db.connect(str(Path(d) / "t.sqlite"))
            mon = date(2026, 12, 21)
            assert zt.is_due(con, mon) and not zt.is_due(con, date(2026, 12, 22))
            con.execute("INSERT INTO runs (source, started) VALUES (?, '2026-12-21T06:40:00+00:00')", (zt.SOURCE_NAME,))
            assert not zt.is_due(con, date(2026, 12, 28)) and zt.is_due(con, date(2027, 1, 4))
            assert zt.next_round(con, date(2026, 12, 23)) == date(2027, 1, 4)

        # parsing and pause_turn
        assert zt.parse_finds("bla <finds>[" + json.dumps(FIND) + "]</finds>")[0]["title"] == FIND["title"]
        assert zt.parse_finds("no list here") == [] and zt.parse_finds("<finds>[broken</finds>") == []
        calls = []

        def post(body):
            calls.append(body)
            if len(calls) == 1:
                return reply("Ik zoek verder...", stop="pause_turn")
            return reply("<finds>" + json.dumps([FIND, GRANT, OLD]) + "</finds>")
        finds, use = zt.ask("q", "claude-haiku-5-5", post=post)
        assert len(finds) == 3 and use == {"tokens_in": 100000, "tokens_out": 2000, "searches": 4}, use
        assert calls[1]["messages"][-1]["role"] == "assistant"            # carried on after the pause
        assert calls[0]["tools"][0]["type"] == "web_search_20260318"

        # an account without the newest tool versions: falls back once
        seen = []

        def post_old(body):
            seen.append(body["tools"][0]["type"])
            if body["tools"][0]["type"] == "web_search_20260318":
                raise ai.AIError("api.anthropic.com answered 400: tools.0: unknown tool type")
            return reply("<finds>[]</finds>")
        assert zt.ask("q", "m", post=post_old)[0] == [] and seen == ["web_search_20260318", "web_search_20250305"]

        # a whole round: saved for review, page checked, cost recorded, cap respected
        with tempfile.TemporaryDirectory() as d:
            con = db.connect(str(Path(d) / "t.sqlite"))
            n = {"q": 0}

            def post2(body):
                n["q"] += 1
                return reply("<finds>" + json.dumps([FIND, GRANT, OLD]) + "</finds>", searches=3)
            pages = {FIND["link"]: ("text/html", b"<main><h1>Open call</h1><p>Insturen kan tot 1 februari 2027.</p></main>")}
            r = zt.run(con, date(2026, 12, 21), post=post2, fetch=lambda u: pages.get(u), log=lambda m: None)
            assert n["q"] == 6 and r["new"] == 2 and r["searches"] == 18, r
            rows = {x["title"]: dict(x) for x in con.execute("SELECT * FROM calls")}
            assert set(rows) == {FIND["title"], GRANT["title"]}                     # the old edition is left out
            a, g = rows[FIND["title"]], rows[GRANT["title"]]
            assert a["review"] == "New" and a["found_via"] == "zoektocht" and a["status"] == "Open"
            assert a["summary"].startswith("Groepsexpositie") and "not checked" not in (a["notes"] or "")
            assert "not checked" in g["notes"] and g["timing"] == "rolling" and g["deadline"] == ""
            run = con.execute("SELECT * FROM runs WHERE source=?", (zt.SOURCE_NAME,)).fetchone()
            assert run["cost_usd"] == round(6 * (50000 * 0.10 + 1000 * 0.50) / 1e6 + 0.18, 4), run["cost_usd"]
            assert zt.run(con, date(2026, 12, 22), post=post2, log=lambda m: None) == {"skipped": "not due"}
            # again two weeks later: nothing new, already known
            # the round is stamped with the real clock; pin it to the test's Monday
            con.execute("UPDATE runs SET started='2026-12-21T05:20:00' WHERE source=?", (zt.SOURCE_NAME,))
            r2 = zt.run(con, date(2027, 1, 4), post=post2, fetch=lambda u: pages.get(u), log=lambda m: None)
            assert r2["new"] == 0
            # a tight cap stops after the first question
            old_cap = config.ZOEKTOCHT_MAX_USD
            config.ZOEKTOCHT_MAX_USD = 0.01
            n["q"] = 0
            try:
                zt.run(con, date(2027, 1, 18), force=True, post=post2, fetch=lambda u: None, log=lambda m: None)
            finally:
                config.ZOEKTOCHT_MAX_USD = old_cap
            assert n["q"] == 1

        # a call named in another platform's newsletter: only a signpost, any day
        with tempfile.TemporaryDirectory() as d:
            con = db.connect(str(Path(d) / "t.sqlite"))
            con.execute("INSERT INTO runs (source, started) VALUES (?, '2026-12-21T06:40:00+00:00')", (zt.SOURCE_NAME,))
            zt.add_lead(con, "Open call Zomerexpo", "Kunstpand Arnhem", "Arnhem", "newsletter: BOK")
            zt.add_lead(con, "Open call Zomerexpo", "Kunstpand Arnhem", "", "newsletter: BOK")
            asked = []
            copy = dict(FIND, title="Copy", link="https://boknet.nl/nl/prikbord/x")
            post3 = lambda body: asked.append(json.dumps(body)) or reply("<finds>" + json.dumps([FIND, copy]) + "</finds>")
            r = zt.run(con, date(2026, 12, 23), post=post3, fetch=lambda u: None, log=lambda m: None)
            assert len(asked) == 1 and "Kunstpand Arnhem, Arnhem" in asked[0], asked
            assert r["new"] == 1 and [x[0] for x in con.execute("SELECT link FROM calls")] == [FIND["link"]]
            assert zt.last_round(con).startswith("2026-12-21"), "following leads is not a search round"
            assert zt.run(con, date(2026, 12, 24), post=post3, log=lambda m: None) == {"skipped": "not due"}

        # finds from a round done by hand: imported once
        with tempfile.TemporaryDirectory() as d:
            con = db.connect(str(Path(d) / "t.sqlite"))
            folder = Path(d) / "finds"; folder.mkdir()
            (folder / "2026-12-20.json").write_text(json.dumps([FIND, GRANT]), encoding="utf-8")
            assert zt.import_pending(con, date(2026, 12, 20), folder, log=lambda m: None) == 2
            assert zt.import_pending(con, date(2026, 12, 20), folder, log=lambda m: None) == 0
            assert "search agent" in con.execute("SELECT notes FROM calls LIMIT 1").fetchone()[0]

        # only with Claude
        config.provider = lambda model=None: ("ollama", "gemma3:4b")
        with tempfile.TemporaryDirectory() as d:
            con = db.connect(str(Path(d) / "t.sqlite"))
            assert zt.run(con, date(2026, 12, 21), log=lambda m: None) == {"skipped": "model"}
    finally:
        config.provider = old_provider
    assert zt.from_platform("https://www.artconnect.com/x") and not zt.from_platform("https://stroom.nl/x")
    print("all search round tests passed")


if __name__ == "__main__":
    main()
