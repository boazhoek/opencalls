"""The longer text on a call's page: read, checked against the page, kept when
you changed it, and carried by the sync. Run: python3 tests/test_details.py"""
from __future__ import annotations

import json
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from admin import server  # noqa: E402
from pipeline import ai, budget, config, db, details, export, sync  # noqa: E402
from pipeline.fetch import Result  # noqa: E402

TODAY = date(2026, 12, 31)
PAGE = ("<html><body><main><h1>Open call AIR</h1><p>" + "Wij zoeken twee schilders of tekenaars voor een residentie. " * 8
        + "Je krijgt kosteloos verblijf en 1.000 euro. De residentie duurt van 19 maart 2027 tot en met 23 mei 2027. "
        "Aanmelden t/m 15 januari 2027. Eigen bijdrage € 1.875.</p></main></body></html>")
both = lambda s, e=None: {"nl": s, "en": e or s}
ANSWER = {"found": True, "intro": both("Residentie voor twee schilders."), "get": [both("€1.000", "€1,000"), both("€9.999", "€9,999")],
          "expected": [], "costs": [both("€1.875 bijdrage", "€1,875 fee")], "who": [both("Schilders", "Painters")], "send": [],
          "how": None, "selection": None, "place": None,
          "dates": [{"start": "2027-05-23", "end": None, **both("Einde", "End")}, {"start": "2027-03-19", "end": None, **both("Start")},
                    {"start": "2027-04-01", "end": None, **both("Verzonnen", "Invented")}],
          "unstated": ["travel", "nonsense"]}


class Pages:
    def __init__(self): self.html, self.pdf, self.opened = PAGE, None, []

    def get(self, url, *a):
        self.opened.append(url)
        if "gone" in url:
            raise OSError("404")
        if url.endswith(".pdf"):
            return Result(self.pdf, url, "application/pdf")
        return Result(self.html.encode(), url, "text/html")


def call(key, deadline="2027-01-15", **kw):
    return {"key": key, "title": f"Call {key}", "organizer": "AIR", "type": "residency", "deadline": deadline,
            "status": "Open", "link": f"https://air.example/{key}", "found_via": "zoektocht", "evidence": "", "series": key, "notes": "", **kw}


def main():
    # figures and dates that are not on the page go
    got = details.tidy(ANSWER, details.clean.to_text(PAGE.encode(), "text/html", "x")[1])
    assert [x["en"] for x in got["get"]] == ["€1,000"] and got["costs"], got
    assert [x["start"] for x in got["dates"]] == ["2027-03-19", "2027-05-23"] and got["unstated"] == ["travel"], got
    assert details.tidy({}, "x") == {}
    print("ok  only what is on the page")

    p = Pages()
    p.html = '<html><body><main><p>Open call 2027</p><a href="/up/Vonk-2027-OC-01.pdf">Download</a><a href="https://else.example/oproep.pdf">x</a></main></body></html>'
    p.pdf = b"%PDF"
    real, details.clean.pdf_to_text = details.clean.pdf_to_text, lambda raw: "Je krijgt 1.000 euro."
    assert "1.000 euro" in details.read_text(p, "https://vonk.example/oc") and p.opened[-1].startswith("https://vonk.example/up/")
    details.clean.pdf_to_text = real
    print("ok  reads the PDF behind a thin page")

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        path = str(Path(d) / "t.sqlite")
        con = db.connect(path)
        for c in (call("a"), call("gone"), call("old", "2026-12-01"), call("rej")):
            db.save_call(con, c)
        con.execute("UPDATE calls SET review='Approved', updated='2026-01-01' WHERE key IN ('a','gone')")
        con.execute("UPDATE calls SET review='Rejected' WHERE key='rej'")
        con.commit()
        asked = []
        orig = (ai.chat, config.provider, budget.reached)
        ai.chat = lambda prompt, schema: asked.append(prompt) or ANSWER
        config.provider = lambda model=None: ("anthropic", "claude-haiku-5-5")
        budget.reached = lambda con, today=None: False
        pages, quiet = Pages(), (lambda *_: None)
        try:
            n = details.fill(con, TODAY, pages, log=quiet)
            assert n["read"] == 1 and n["failed"] == 1 and len(asked) == 1, n
            assert not any("old" in u or "rej" in u for u in pages.opened)
            row = con.execute("SELECT * FROM calls WHERE key='a'").fetchone()
            assert row["updated"] > "2026-02" and row["deadline_seen"] == 1       # so the sync carries it
            # waits for you: not on the site yet
            assert row["details_new"] and not row["details"]
            export.export_json(con, str(Path(d) / "w.json"))
            assert all(c["details"] == {} for c in json.loads((Path(d) / "w.json").read_text()))
            again = lambda: con.execute("UPDATE calls SET details_at='2026-12-01'")
            assert details.fill(con, date.today() , pages, log=quiet)["read"] == 0       # not due yet
            again(); n = details.fill(con, TODAY, pages, log=quiet)
            assert n["same"] == 1 and len(asked) == 1, n                          # unchanged: no AI
            print("ok  reads once, checks weekly, unchanged pages cost nothing")

            pages.html = PAGE.replace("15 januari 2027", "1 februari 2027")
            again(); n = details.fill(con, TODAY, pages, log=quiet)
            row = con.execute("SELECT * FROM calls WHERE key='a'").fetchone()
            assert n["back"] == 1 and row["review"] == "New" and "no longer on the page" in row["notes"], dict(row)
            print("ok  deadline gone from the page: back to review")
        finally:
            ai.chat, config.provider, budget.reached = orig
        con.execute("UPDATE calls SET review='Approved' WHERE key='a'"); con.commit()

        # the admin: change it, and it is yours
        server.configure(db_path=path, sources_csv="")
        web = TestClient(server.app, headers={"X-Admin-Request": "1"})
        r = web.get("/api/calls/a").json()
        assert r["details"]["who"][0]["en"] == "Painters" and not r["details_hand"] and r["text_waits"]
        con.execute("UPDATE calls SET title_new='AIR 2027' WHERE key='a'"); con.commit()
        assert [c["key"] for c in web.get("/api/calls?review=Texts").json()] == ["a"] and web.get("/api/summary").json()["texts"] == 1
        same = web.patch("/api/calls/a", json={"review": "Approved"}).json()      # approved without the texts in view
        assert same["text_waits"]
        same = web.patch("/api/calls/a", json={"review": "Approved", "texts_read": True, "details": r["details"]}).json()
        assert not same["details_hand"] and not same["text_waits"] and same["listing_title"] == "AIR 2027" and same["text_live"]
        assert web.get("/api/summary").json()["texts"] == 0
        print("ok  AI text goes on the site only when you approve it")
        r["details"]["intro"] = both("Zelf geschreven", "Written by hand")
        r = web.patch("/api/calls/a", json={"details": r["details"], "fields": {"summary": "Kort"}}).json()
        assert r["details_hand"] == 1 and r["details"]["intro"]["en"] == "Written by hand" and r["summary"] == "Kort"
        out = Path(d) / "calls.json"
        export.export_json(con, str(out))
        site = {c["link"][-1]: c for c in json.loads(out.read_text())}
        assert site["a"]["details"]["intro"]["nl"] == "Zelf geschreven" and site["e"]["details"] == {}
        print("ok  admin edit and export")

        # sync: your version wins from the machine's, both ways
        mine = sync.collect(Path(path), "2026-02", "human")
        other = str(Path(d) / "o.sqlite")
        o = db.connect(other); db.save_call(o, call("a")); o.execute("UPDATE calls SET details='{\"who\":[]}'"); o.commit(); o.close()
        sync.apply(Path(other), mine, "human", "2026-02")
        o = db.connect(other); assert "Zelf geschreven" in o.execute("SELECT details FROM calls WHERE key='a'").fetchone()[0]; o.close()
        machine = {**mine, "calls": [{**mine["calls"][0], "key": "a", "details": "{}", "details_hand": None, "text_ok": None, "updated": db.now()}]}
        sync.apply(Path(other), machine, "machine", "2026-02")
        o = db.connect(other); assert "Zelf geschreven" in o.execute("SELECT details FROM calls WHERE key='a'").fetchone()[0]; o.close()
        # a newer reading by the machine still waits for approval after the sync
        late = {**machine, "calls": [{**machine["calls"][0], "details_new": '{"how":1}', "details_at": "2099-01-01"}]}
        sync.apply(Path(other), late, "machine", "2026-02")
        o = db.connect(other); x = o.execute("SELECT * FROM calls WHERE key='a'").fetchone(); o.close()
        assert "Zelf geschreven" in x["details"] and "how" in x["details_new"]
        print("ok  sync keeps your version")
        con.close()
    print("all details tests passed")


if __name__ == "__main__":
    main()
