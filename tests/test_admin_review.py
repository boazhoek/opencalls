"""The admin overhaul: reject reasons, bulk decisions, who-it-fits fields,
earlier rounds, other finds, and accepted share and cost per source.
Run: python3 tests/test_admin_review.py"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from admin import server  # noqa: E402
from pipeline import db  # noqa: E402


def call(key, title, link, deadline="2027-03-01", series=""):
    return {"key": key, "title": title, "organizer": "CODA", "type": "open call",
            "deadline": deadline, "status": "Open", "link": link, "found_via": "coda.example",
            "evidence": "x", "series": series or key, "notes": ""}


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        path = str(Path(d) / "t.sqlite")
        con = db.connect(path)
        con.execute("INSERT INTO sources (name,url,active) VALUES ('CODA','https://coda.example',1)")
        for url in ("https://coda.example/agenda", "https://coda.example/paper"):
            db.save_page(con, url, source="CODA", page_text="Workshop. Open call Paper Art.")
        db.save_call(con, call("a", "Workshop papier", "https://coda.example/agenda"))
        db.save_call(con, call("b", "Maakmiddag", "https://coda.example/agenda"))
        db.save_call(con, call("c", "Kinderfeestje", "https://coda.example/agenda"))
        db.save_call(con, call("p27", "CODA Paper Art 2027", "https://coda.example/paper", series="paper art coda"))
        db.save_call(con, call("p25", "CODA Paper Art 2025", "https://coda.example/paper", "2025-06-30", series="paper art coda"))
        db.save_item(con, {"key": "exhibition: x", "kind": "exhibition", "title": "Zout en tijd",
                           "starts": "2026-11-28", "ends": "2027-01-18", "link": "https://coda.example/agenda",
                           "found_via": "coda.example"})
        con.execute("INSERT INTO runs (source,started,finished,tokens_in,tokens_out,cost_usd) "
                    "VALUES ('CODA', datetime('now'), datetime('now'), 100000, 10000, 0.015)")
        con.commit(); con.close()
        server.configure(db_path=path, sources_csv="")
        client = TestClient(server.app, headers={"X-Admin-Request": "1"})

        # a reject needs a reason; approve clears it
        r = client.patch("/api/calls/a", json={"review": "Rejected", "reason": "event or workshop"}).json()
        assert r["review"] == "Rejected" and r["reject_reason"] == "event or workshop", r
        r = client.patch("/api/calls/a", json={"review": "Approved"}).json()
        assert r["reject_reason"] is None
        client.patch("/api/calls/a", json={"review": "Rejected", "reason": "event or workshop"})
        print("ok  reject with a reason")

        # bulk: every NEW call from one page; decided ones stay as they are
        r = client.post("/api/calls/bulk", json={"review": "Rejected", "reason": "event or workshop",
                                                  "link": "https://coda.example/agenda"}).json()
        assert r["changed"] == 2, r
        assert client.post("/api/calls/bulk", json={"review": "Rejected"}).status_code == 400
        q = client.get("/api/calls?review=New").json()
        assert {c["key"] for c in q} == {"p27", "p25"} and q[0]["source"] == "CODA", q
        print("ok  bulk reject by page")

        # who it fits: numbers, students, toggles; bad numbers refused
        r = client.patch("/api/calls/p27", json={"fields": {"applicant": "individual", "years_max": "5",
                                                            "students_ok": "0", "fields": "visual arts",
                                                            "offers": "money, exhibition"}}).json()
        assert r["years_max"] == 5 and r["students_ok"] == 0 and r["offers"] == "money, exhibition", r
        assert client.patch("/api/calls/p27", json={"fields": {"max_age": "old"}}).status_code == 400
        r = client.patch("/api/calls/p27", json={"fields": {"years_max": ""}}).json()
        assert r["years_max"] is None
        print("ok  who-it-fits fields")

        # earlier rounds of the same call
        r = client.get("/api/calls/p27").json()
        assert [x["key"] for x in r["rounds"]] == ["p25"] and "duplicate" in r["reasons"], r
        print("ok  earlier rounds")

        # other finds: list per kind, reject and restore
        f = client.get("/api/items?kind=exhibition").json()
        assert f["counts"]["exhibition"] == 1 and f["items"][0]["source"] == "CODA", f
        assert client.patch("/api/items/exhibition: x", json={"review": "Rejected"}).json()["review"] == "Rejected"
        assert client.get("/api/items").json()["counts"] == {}
        assert client.patch("/api/items/exhibition: x", json={"review": "Maybe"}).status_code == 400
        client.patch("/api/items/exhibition: x", json={"review": "Auto"})
        print("ok  other finds: list, reject, restore")

        # per source: share kept and AI cost; summary and runs carry cost
        s = client.get("/api/sources").json()[0]
        assert s["rejected"] == 3 and s["approved"] == 0 and s["accepted_share"] == 0.0, s
        assert s["cost_usd"] == 0.015 and s["items"] == 1, s
        summ = client.get("/api/summary").json()
        assert summ["cost"]["week"]["usd"] == 0.015 and summ["items_auto"] == 1, summ
        runs = client.get("/api/runs").json()
        assert runs["cost"]["today"]["tokens_in"] == 100000, runs["cost"]
        print("ok  accepted share and cost per source, cost summary")

        # the page itself in the panel: only known addresses, no scripts, quote marked
        from pipeline.fetch import Result

        class FakeFetcher:
            hits = 0

            def get(self, url, *a):
                FakeFetcher.hits += 1
                if url.endswith("/paper"):
                    return Result(b"<html><head><title>x</title></head><body><script>alert(1)</script>"
                                  b"<p>Stuur je voorstel\n uiterlijk 1 maart 2027 in.</p>"
                                  b"<a href='/regels'>Regels</a> <a href='https://other.example/x'>Elders</a>"
                                  b"<a href='mailto:a@b.nl'>Mail</a></body></html>",
                                  url, "text/html; charset=utf-8")
                raise PermissionError("robots")
        server._fetcher = FakeFetcher()
        server._page_cache.clear()
        r = client.get("/api/page", params={"url": "https://coda.example/paper",
                                            "mark": "Stuur je voorstel uiterlijk 1 maart 2027 in."})
        assert r.status_code == 200 and "sandbox" in r.headers["content-security-policy"]
        assert '<base href="https://coda.example/paper"' in r.text and "<script" not in r.text
        assert '<mark id="oc-mark">Stuur je voorstel' in r.text, r.text
        client.get("/api/page", params={"url": "https://coda.example/paper"})
        assert FakeFetcher.hits == 1, "fetched once, then from the cache"
        assert client.get("/api/page", params={"url": "https://elsewhere.example/"}).status_code == 404
        assert client.get("/api/page", params={"url": "file:///etc/passwd"}).status_code == 400
        r = client.get("/api/page", params={"url": "https://coda.example/agenda"})
        assert "asks programs not to open" in r.text
        # links on the same site stay in the panel, others open a new tab
        r = client.get("/api/page", params={"url": "https://coda.example/paper"})
        assert "'http://testserver/api/page?url=https%3A%2F%2Fcoda.example%2Fregels' target=\"_self\"" in r.text, r.text
        assert "https://other.example/x' target=\"_blank\"" in r.text and "mailto:a@b.nl" in r.text
        # other pages on a site the program reads may be browsed
        assert client.get("/api/page", params={"url": "https://coda.example/regels"}).status_code == 200
        # a change without the admin's header is refused (a page in the panel cannot send it)
        bare = TestClient(server.app)
        assert bare.patch("/api/calls/p27", json={"review": "Approved"}).status_code == 403
        assert bare.get("/api/summary").status_code == 200
        print("ok  the page in the panel: sites the program reads, no scripts, quote marked, links stay inside")
        # the same call found twice: flagged in the list, merged from the detail
        con = db.connect(path)
        db.save_call(con, dict(call("dupA", "Artist in residence Zutphen", "https://coda.example/air"),
                               organizer="Huis Zutphen", found_via="site-one"))
        db.save_call(con, dict(call("dupB", "Open call: Artist-in-Residence Zutphen", "https://other.example/air"),
                               organizer="Huis Zutphen", found_via="site-two"))
        con.commit(); con.close()
        flags = {c["key"]: c["dup"] for c in client.get("/api/calls?review=All").json()}
        assert flags["dupA"] and flags["dupB"] and not flags["p27"], flags
        d = client.get("/api/calls/dupB").json()
        assert [x["key"] for x in d["duplicates"]] == ["dupA"], d["duplicates"]
        kept = client.post("/api/calls/dupB/merge", json={"into": "dupA"}).json()
        assert kept["found_via"] == "site-one, site-two", kept["found_via"]
        assert client.get("/api/calls/dupB").json()["reject_reason"] == "duplicate"
        assert client.post("/api/calls/dupB/merge", json={"into": "nope"}).status_code == 404
        print("ok  possible duplicates flagged and merged")
        # coverage: what the program decided not to read, and pointing it at a page
        con = db.connect(path)
        db.save_page(con, "https://coda.example/over/oproep-2027", source="CODA", relevant=0,
                     title_hint="Over ons", etag="abc")
        con.commit(); con.close()
        cov = client.get("/api/sources/CODA/coverage").json()
        assert any(p["url"].endswith("oproep-2027") for p in cov["no_pages"]) and "missed" in cov
        assert client.get("/api/sources/CODA/coverage", params={"q": "nothing-like-this"}).json()["no_pages"] == []
        r = client.post("/api/pages/pin", json={"url": "https://coda.example/over/oproep-2027", "read": True}).json()
        assert r["relevant"] == 1 and r["pinned"] == 1 and r["etag"] is None and r["content_hash"] is None
        cov = client.get("/api/sources/CODA/coverage").json()
        assert cov["pinned_pages"][0]["pinned"] == 1 and "/over/" not in cov["sections"], "one page is no section"
        assert not any(p["url"].endswith("oproep-2027") for p in cov["no_pages"])
        client.post("/api/pages/pin", json={"url": "https://coda.example/over/oproep-2027", "read": None})
        assert client.get("/api/sources/CODA/coverage").json()["pinned_pages"] == []
        assert client.post("/api/pages/pin", json={"url": "https://nope.example/x", "read": True}).status_code == 404
        assert "missed" in client.get("/api/sources").json()[0]
        print("ok  coverage view: pages not read, point the program at one, undo")
    print("\nall admin review tests passed")


if __name__ == "__main__":
    main()
