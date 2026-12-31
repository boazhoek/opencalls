"""Listing titles: Haiku writes short ArtConnect-style titles; typed ones win.
Run: python3 tests/test_titles.py"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pipeline import ai, budget, config, db, export, titles  # noqa: E402


def call(key, title, review="New"):
    return {"key": key, "title": title, "organizer": "Stroom Den Haag", "type": "grant",
            "deadline": "2027-03-01", "status": "Open", "link": f"https://stroom.example/{key}",
            "found_via": "stroom.example", "evidence": "x", "series": key, "notes": ""}


def main():
    assert titles.clean('"Open Call:  Lichtkunst  2027"') == "Open Call: Lichtkunst 2027"
    long = "Stroom Den Haag PRO Grant for Art Projects, Research and Presentation 2027 Edition"
    assert len(titles.clean(long)) <= 60 and not titles.clean(long).endswith(",")
    print("ok  clean")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        path = str(Path(d) / "t.sqlite")
        con = db.connect(path)
        db.save_call(con, call("a", "PRO-subsidies (Kunstprojecten, Onderzoek, Presentatie)"))
        db.save_call(con, call("b", "Oproep kunstenaars"))
        db.save_call(con, call("c", "Iets afgewezen"))
        db.save_call(con, call("d", "Al een titel"))
        con.execute("UPDATE calls SET review='Rejected' WHERE key='c'")
        con.execute("UPDATE calls SET listing_title='My Own Title 2027' WHERE key='d'")
        con.commit()

        asked = []

        def fake_chat(prompt, schema):
            asked.append(prompt)
            # the AI also answers for d, which must be ignored
            return {"titles": [{"key": "a", "title": "Stroom Den Haag PRO Grant 2027"},
                               {"key": "b", "title": "Stroom Open Call for Artists"},
                               {"key": "d", "title": "Overwritten"}]}

        orig = (ai.chat, ai.take_usage, config.provider, budget.reached)
        ai.chat = fake_chat
        ai.take_usage = lambda: {"calls": 1, "tokens_in": 1000, "tokens_out": 100}
        config.provider = lambda model=None: ("anthropic", "claude-haiku-5-5")
        budget.reached = lambda con, today=None: False
        try:
            n = titles.fill(con, log=lambda *_: None)
        finally:
            ai.chat, ai.take_usage, config.provider, budget.reached = orig
        got = dict(con.execute("SELECT key, coalesce(title_new, listing_title) FROM calls").fetchall())
        assert n == 2, n
        assert got["a"] == "Stroom Den Haag PRO Grant 2027" and got["d"] == "My Own Title 2027", got
        assert not got["c"], got
        assert "Iets afgewezen" not in asked[0] and "Al een titel" not in asked[0]
        assert con.execute("SELECT count(*) FROM runs WHERE source='Listing titles'").fetchone()[0] == 1
        print("ok  fill: rejected skipped, typed title kept")

        # not anthropic: does nothing
        assert titles.fill(con, log=lambda *_: None) == 0

        # the site shows the listing title, and keeps the page's own title
        con.execute("UPDATE calls SET review='Approved'")
        con.commit()
        import json
        export.export_json(con, str(Path(d) / "w.json"))
        assert any(r["title"].startswith("PRO-subsidies") for r in json.loads((Path(d) / "w.json").read_text()))   # not approved yet
        con.execute("UPDATE calls SET listing_title=title_new, title_new=NULL WHERE key='a'")
        con.commit()
        out = Path(d) / "calls.json"
        export.export_json(con, str(out))
        import json
        rows = {r["link"].rsplit("/", 1)[1]: r for r in json.loads(out.read_text())}
        assert rows["a"]["title"] == "Stroom Den Haag PRO Grant 2027", rows["a"]
        assert rows["a"]["page_title"].startswith("PRO-subsidies")
        print("ok  export uses the listing title")
    print("all title tests passed")


if __name__ == "__main__":
    main()
