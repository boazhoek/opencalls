"""Items besides calls: the labelled read, item checks, routing, cost per
run, the agenda export and sync of items. Run: python3 tests/test_items.py"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline import ai, checks, config, db, export, runner, sync  # noqa: E402

TODAY = date(2026, 11, 24)
SRC = {"name": "Omstand", "place": "Arnhem", "url": "https://omstand.example", "js": 0,
       "kind": "listing", "scope": ""}
PAGE = ("Tentoonstelling: Zout en tijd. Van 28 november 2026 tot en met 18 januari 2027. "
        "Opening zaterdag 28 november 2026 om 17:00. "
        "Open call: stuur je voorstel uiterlijk 15 januari 2027 in. Voor kunstenaars uit Arnhem. "
        "Atelier beschikbaar per 1 januari 2027 in het Spijkerkwartier. "
        "Workshop zeefdruk op 3 december 2026, meld je aan.")


def fake_chat(answer):
    def chat(prompt, schema):
        ai._count(1000, 200)
        return answer
    return chat


def test_read_page_shapes():
    old = ai.chat
    try:
        ai.chat = fake_chat({"items": [
            {"kind": "exhibition", "title": "Zout en tijd", "evidence": "x", "confidence": 0.9},
            {"kind": "party", "title": "Not a kind", "evidence": "x", "confidence": 0.9},
            {"kind": "event", "title": "", "evidence": "x", "confidence": 0.9}]})
        got = ai.read_page("u", "t", PAGE, TODAY)
        assert [i["title"] for i in got] == ["Zout en tijd"], got
        ai.chat = fake_chat({"calls": [{"title": "Old shape call", "deadline": None, "confidence": 1}]})
        got = ai.read_page("u", "t", PAGE, TODAY)
        assert got[0]["kind"] == "opportunity", got
        assert ai.take_usage()["calls"] == 2 and ai.take_usage()["calls"] == 0
    finally:
        ai.chat = old


def test_check_item():
    ok = checks.check_item({"kind": "exhibition", "title": "Zout en tijd", "starts": "2026-11-28",
                            "ends": "2027-01-18", "venue": "Omstand",
                            "evidence": "Van 28 november 2026 tot en met 18 januari 2027."},
                           SRC, "https://omstand.example/zout", TODAY, PAGE)
    assert ok and ok["place"] == "Arnhem" and ok["ends"] == "2027-01-18" and not ok["notes"], ok
    assert ok["key"].startswith("exhibition: ")
    one_day = checks.check_item({"kind": "event", "title": "Opening Zout en tijd", "starts": "2026-11-28",
                                 "evidence": "Opening zaterdag 28 november 2026 om 17:00."},
                                SRC, "u", TODAY, PAGE)
    assert one_day["ends"] == "2026-11-28", one_day
    over = {"kind": "exhibition", "title": "Last year", "starts": "2025-01-01", "ends": "2025-02-01",
            "evidence": "Opening zaterdag 28 november 2026 om 17:00."}
    assert checks.check_item(over, SRC, "u", TODAY, PAGE) is None
    no_quote = {"kind": "studio_space", "title": "Atelier Spijkerkwartier", "evidence": ""}
    assert checks.check_item(no_quote, SRC, "u", TODAY, PAGE) is None
    made_up = {"kind": "studio_space", "title": "Atelier Spijkerkwartier",
               "evidence": "This sentence is nowhere on the page."}
    assert checks.check_item(made_up, SRC, "u", TODAY, PAGE) is None
    when_less = {"kind": "event", "title": "Some talk", "evidence": "Workshop zeefdruk op 3 december 2026, meld je aan."}
    assert checks.check_item(when_less, SRC, "u", TODAY, PAGE) is None, "something to visit needs a date"
    studio = checks.check_item({"kind": "studio_space", "title": "Atelier Spijkerkwartier",
                                "evidence": "Atelier beschikbaar per 1 januari 2027 in het Spijkerkwartier."},
                               SRC, "u", TODAY, PAGE)
    assert studio and studio["kind"] == "studio_space"
    assert checks.check_item({"kind": "opportunity", "title": "x" * 10, "evidence": "x"}, SRC, "u", TODAY) is None


def test_fit_fields_and_series():
    row = checks.check({"title": "CODA Paper Art 2027", "organizer": "CODA", "deadline": "2027-01-15",
                        "evidence": "Open call: stuur je voorstel uiterlijk 15 januari 2027 in.",
                        "applicant": "individual", "years_max": 5, "students_ok": False,
                        "residence": "Arnhem", "fields": ["visual arts", "nonsense"],
                        "offers": ["money", "exhibition"]}, SRC, "u", TODAY, PAGE)
    assert row["applicant"] == "individual" and row["years_max"] == 5 and row["students_ok"] == 0
    assert row["fields"] == "visual arts" and row["offers"] == "money, exhibition"
    assert row["series"] == checks.series_key("CODA Paper Art 2029", "CODA")
    assert row["series"] != row["key"]


def test_runner_routes_items_and_logs_cost():
    class Res:
        def __init__(self, url):
            self.url, self.body, self.content_type = url, f"<html><body><main><p>{PAGE}</p></main></body></html>".encode(), "text/html"
            self.etag = self.last_modified = ""

    class Fetcher:
        def get(self, url, etag="", lm=""):
            return Res(url)

    items = [
        {"kind": "opportunity", "title": "Open call Omstand", "deadline": "2027-01-15", "confidence": 0.9,
         "evidence": "Open call: stuur je voorstel uiterlijk 15 januari 2027 in."},
        {"kind": "exhibition", "title": "Zout en tijd", "starts": "2026-11-28", "ends": "2027-01-18",
         "evidence": "Van 28 november 2026 tot en met 18 januari 2027.", "confidence": 0.9},
        {"kind": "studio_space", "title": "Atelier Spijkerkwartier", "confidence": 0.8,
         "evidence": "Atelier beschikbaar per 1 januari 2027 in het Spijkerkwartier."},
    ]
    saved = (runner.read_items, runner.discover.discover, runner.Fetcher, config.OLLAMA_MODEL)
    try:
        def read_items(res, title, text, today, engine, lessons=""):
            ai._count(5000, 600)
            return items
        runner.read_items = read_items
        runner.discover.discover = lambda *a, **k: (_ for _ in ()).throw(AssertionError("page sources skip discovery"))
        runner.Fetcher = lambda delay=0: Fetcher()
        config.OLLAMA_MODEL = "anthropic:claude-haiku-5-5"
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            dbp, csvp = Path(tmp) / "t.sqlite", Path(tmp) / "s.csv"
            csvp.write_text("name,url,place,active,js,url_checked,scope,notes,kind\n"
                            "Omstand,https://omstand.example/agenda,Arnhem,yes,no,yes,,,page\n", encoding="utf-8")
            res = runner.run_all(str(dbp), str(csvp), log=lambda *_: None)
            assert res[0]["new"] == 1 and res[0]["items_new"] == 2, res
            con = db.connect(str(dbp))
            run = con.execute("SELECT * FROM runs").fetchone()
            assert run["tokens_in"] == 5000 and run["tokens_out"] == 600, dict(run)
            assert abs(run["cost_usd"] - (5000 * 0.10 + 600 * 0.50) / 1e6) < 1e-9
            assert {r["kind"] for r in con.execute("SELECT kind FROM items")} == {"exhibition", "studio_space"}
            # agenda.json: the exhibition only; a rejected one disappears
            out = Path(tmp) / "agenda.json"
            assert export.export_agenda(con, str(out), TODAY) == 1
            assert json.loads(out.read_text())[0]["title"] == "Zout en tijd"
            con.execute("UPDATE items SET review='Rejected' WHERE kind='exhibition'")
            assert export.export_agenda(con, str(out), TODAY) == 0
            # and after its end date it is gone too
            con.execute("UPDATE items SET review='Auto'")
            assert export.export_agenda(con, str(out), date(2027, 1, 19)) == 0
            calls = Path(tmp) / "calls.json"
            export.export_json(con, str(calls), include_new=True)
            c = json.loads(calls.read_text())[0]
            assert "applicant" in c and "series" in c and isinstance(c["fields"], list), c
            con.close()
    finally:
        runner.read_items, runner.discover.discover, runner.Fetcher, config.OLLAMA_MODEL = saved


def test_sync_items():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        a, b = Path(tmp) / "a.sqlite", Path(tmp) / "b.sqlite"
        con = db.connect(str(a))
        db.save_item(con, {"key": "event: x", "kind": "event", "title": "X", "starts": "2026-12-01",
                           "link": "u", "found_via": "omstand.example"})
        con.commit(); con.close()
        changes = sync.collect(a, "", "machine")
        assert len(changes["items"]) == 1
        con = db.connect(str(b)); con.close()
        assert sync.apply(b, changes, "machine", "")["items"] == 1
        # a person rejects it; the next machine run keeps that decision
        con = db.connect(str(b))
        con.execute("UPDATE items SET review='Rejected'"); con.commit(); con.close()
        changes["items"][0]["title"] = "X, updated"
        sync.apply(b, changes, "machine", "")
        con = db.connect(str(b))
        r = con.execute("SELECT review, title FROM items").fetchone()
        assert r["review"] == "Rejected" and r["title"] == "X, updated", dict(r)
        con.close()


def test_cost():
    assert config.cost_usd(1_000_000, 1_000_000, "anthropic:claude-haiku-5-5") == 0.6
    assert config.cost_usd(10, 10, "gemma3:4b") == 0.0
    assert config.cost_usd(10, 10, "mistral:unknown") is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok ", name)
    print("\nall item tests passed")
