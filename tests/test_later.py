"""'Not sure yet': a call put away for later leaves To review and comes back on its day.
Run: python3 tests/test_later.py"""
from __future__ import annotations

import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from admin import server  # noqa: E402
from pipeline import db  # noqa: E402


def call(key, deadline):
    return {"key": key, "title": f"Open call {key}", "organizer": "CODA", "type": "open call",
            "deadline": deadline, "status": "Open", "link": f"https://coda.example/{key}",
            "found_via": "coda.example", "evidence": "x", "series": key, "notes": ""}


def main():
    today = date.today()
    far = (today + timedelta(days=60)).isoformat()
    near = (today + timedelta(days=3)).isoformat()

    # the date picker on its own
    t = date(2027, 1, 1)
    assert server.later_date("1w", None, t) == "2027-01-08"
    assert server.later_date("1m", None, t) == "2027-01-31"
    assert server.later_date("before", "2027-03-01", t) == "2027-02-22"
    assert server.later_date("", "2027-03-01", t) is None
    for bad in (("before", None), ("before", "2027-01-05"), ("soon", None)):
        try:
            server.later_date(bad[0], bad[1], t)
            raise AssertionError(bad)
        except server.HTTPException:
            pass
    print("ok  later dates")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        path = str(Path(d) / "t.sqlite")
        con = db.connect(path)
        for k, dl in (("a", far), ("b", far), ("c", near)):
            db.save_call(con, call(k, dl))
        con.commit(); con.close()
        server.configure(db_path=path, sources_csv="")
        client = TestClient(server.app, headers={"X-Admin-Request": "1"})

        r = client.patch("/api/calls/a", json={"later": "2w"}).json()
        assert r["later_until"] == (today + timedelta(days=14)).isoformat() and r["review"] == "New", r
        new = {c["key"] for c in client.get("/api/calls?review=New").json()}
        later = client.get("/api/calls?review=Later").json()
        assert new == {"b", "c"} and [c["key"] for c in later] == ["a"], (new, later)
        s = client.get("/api/summary").json()
        assert s["new"] == 2 and s["later"] == 1, s
        print("ok  put away for later leaves the queue")

        # a week before the deadline: refused when that is already past
        assert client.patch("/api/calls/c", json={"later": "before"}).status_code == 400
        r = client.patch("/api/calls/b", json={"later": "before"}).json()
        assert r["later_until"] == (today + timedelta(days=53)).isoformat(), r
        print("ok  a week before the deadline")

        # the day comes: back in the queue, still marked
        import sqlite3
        con = sqlite3.connect(path)
        con.execute("UPDATE calls SET later_until=? WHERE key='a'", (today.isoformat(),))
        con.commit(); con.close()
        q = client.get("/api/calls?review=New").json()
        assert {c["key"] for c in q} == {"a", "c"} and any(c["later_until"] for c in q), q
        print("ok  comes back on its day")

        # back now, and deciding clears it
        r = client.patch("/api/calls/b", json={"later": ""}).json()
        assert r["later_until"] is None
        client.patch("/api/calls/b", json={"later": "1w"})
        r = client.patch("/api/calls/b", json={"review": "Approved"}).json()
        assert r["later_until"] is None and r["review"] == "Approved", r
        assert client.patch("/api/calls/b", json={"later": "1w"}).status_code == 400
        print("ok  back now / deciding clears it")

        # the site title is editable, with a length limit
        r = client.patch("/api/calls/c", json={"fields": {"listing_title": "Open Call: CODA Paper Art 2027"}}).json()
        assert r["listing_title"] == "Open Call: CODA Paper Art 2027"
        assert client.patch("/api/calls/c", json={"fields": {"listing_title": "x" * 95}}).status_code == 400
        print("ok  site title")
    print("all later tests passed")


if __name__ == "__main__":
    main()
