"""Timing (deadline / always open / comes back) and moving between
categories. Run: python3 tests/test_timing.py"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from admin import server  # noqa: E402
from pipeline import checks, db, export  # noqa: E402

TODAY = date(2026, 11, 24)


def test_timing_of():
    d = date(2027, 3, 1)
    assert checks.timing_of(None, d, "", "Deadline 1 maart 2027", "Open call") == "deadline"
    assert checks.timing_of(None, None, "Doorlopend aan te vragen", "", "Kunstenaar Start") == "rolling"
    assert checks.timing_of("rolling", None, "", "", "x") == "rolling"
    assert checks.timing_of(None, None, "Jaarlijkse open call, volgende ronde in het voorjaar", "", "x") == "recurring"
    assert checks.timing_of("recurring", d, "", "", "x") == "deadline", "a recurring call with an open round is a deadline"
    assert checks.timing_of(None, None, "", "", "x") == ""
    row = checks.check({"title": "Werkbijdrage", "organizer": "Fonds", "evidence": "U kunt doorlopend aanvragen.",
                        "deadline_text": "doorlopend", "confidence": 0.9}, {"name": "Fonds"}, "u", TODAY,
                       "U kunt doorlopend aanvragen.")
    assert row["timing"] == "rolling", row
    print("ok  timing from the page's words")


def test_export_timing_and_rounds():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        con = db.connect(str(Path(d) / "t.sqlite"))
        base = {"organizer": "CODA", "type": "open call", "link": "u", "found_via": "x", "evidence": "",
                "status": "Open", "deadline_text": "", "review": "Approved"}
        rows = [
            {**base, "key": "a", "title": "Paper Art 2025", "deadline": "2025-06-30", "series": "paper", "status": "Closed"},
            {**base, "key": "b", "title": "Biennale call", "deadline": "2026-06-30", "series": "bien",
             "deadline_text": "Tweejaarlijks", "status": "Closed"},
            {**base, "key": "c", "title": "Werkbijdrage", "deadline": "", "series": "wb", "timing": "rolling"},
            {**base, "key": "d", "title": "Gone", "deadline": "2026-01-10", "series": "gone", "status": "Closed"},
            {**base, "key": "e", "title": "Paper Art 2027", "deadline": "2027-06-30", "series": "paper"},
        ]
        for r in rows:
            db.save_call(con, {k: v for k, v in r.items() if k != "review"})
        con.execute("UPDATE calls SET review='Approved'")
        out = Path(d) / "calls.json"
        export.export_json(con, str(out))
        got = {c["title"]: c for c in json.loads(out.read_text())}
        assert "Paper Art 2025" not in got, "the old round is left out once a new round is known"
        assert got["Paper Art 2027"]["timing"] == "deadline"
        assert got["Biennale call"]["timing"] == "recurring" and got["Biennale call"]["expected"] == "2028-06", got["Biennale call"]
        assert got["Werkbijdrage"]["timing"] == "rolling" and got["Werkbijdrage"]["expected"] == ""
        assert got["Gone"]["timing"] == "deadline" and got["Gone"]["expected"] == "", "a one-off closed call does not come back"
        con.close()
    print("ok  export: timing, expected next round, old rounds left out")


def test_move_between_categories():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        path = str(Path(d) / "t.sqlite")
        con = db.connect(path)
        db.save_call(con, {"key": "workshop zeefdruk", "title": "Workshop zeefdruk", "organizer": "Omstand",
                           "deadline": "2026-12-03", "link": "https://omstand.example/a", "found_via": "omstand.example",
                           "evidence": "Workshop op 3 december", "status": "Open"})
        db.save_item(con, {"key": "news: residency open call omstand", "kind": "news", "title": "Residency open call",
                           "organizer": "Omstand", "link": "https://omstand.example/b", "found_via": "omstand.example",
                           "evidence": "Apply before 1 March"})
        con.commit(); con.close()
        server.configure(db_path=path, sources_csv="")
        client = TestClient(server.app, headers={"X-Admin-Request": "1"})

        # a call that is really an event
        r = client.post("/api/calls/workshop zeefdruk/move", json={"kind": "event"}).json()
        assert r["moved_to"] == "event"
        call = client.get("/api/calls/workshop zeefdruk").json()
        assert call["review"] == "Rejected" and call["reject_reason"] == "moved to event"
        ev = client.get("/api/items?kind=event").json()["items"][0]
        assert ev["review"] == "Approved" and ev["starts"] == "2026-12-03", ev
        assert client.post("/api/calls/workshop zeefdruk/move", json={"kind": "opportunity"}).status_code == 400

        # an item that is really an open call: into the review queue
        r = client.post("/api/items/news: residency open call omstand/move", json={"kind": "opportunity"}).json()
        new = client.get("/api/calls?review=New").json()
        assert [c["title"] for c in new] == ["Residency open call"], new
        assert "fill in the deadline" in client.get("/api/calls/" + r["key"]).json()["notes"]
        items = client.get("/api/items?kind=news").json()["items"]
        assert items[0]["review"] == "Rejected" and items[0]["notes"] == "moved to opportunity"

        # an item of the wrong kind gets the right kind
        r = client.post("/api/items/" + ev["key"] + "/move", json={"kind": "exhibition"}).json()
        assert client.get("/api/items?kind=exhibition").json()["items"][0]["title"] == "Workshop zeefdruk"

        # the next run finds the old workshop again: it stays where you put it
        con = db.connect(path)
        db.save_call(con, {"key": "workshop zeefdruk", "title": "Workshop zeefdruk", "organizer": "Omstand",
                           "deadline": "2026-12-10", "link": "https://omstand.example/a", "found_via": "omstand.example",
                           "evidence": "Workshop op 10 december", "status": "Open"})
        assert con.execute("SELECT review FROM calls WHERE key='workshop zeefdruk'").fetchone()[0] == "Rejected"
        con.close()
    print("ok  moving between calls and other finds sticks")


if __name__ == "__main__":
    test_timing_of()
    test_export_timing_and_rounds()
    test_move_between_categories()
    print("\nall timing and move tests passed")
