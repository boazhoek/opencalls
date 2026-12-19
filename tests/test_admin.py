"""Admin server tests, against a fake site and a fake Ollama.

    python3 tests/test_admin.py
"""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_pipeline as t  # noqa: E402  (sets no_proxy, fake servers)
from fastapi.testclient import TestClient  # noqa: E402

from admin import server  # noqa: E402
from pipeline import config, db, runner  # noqa: E402


def main():
    site, base = t.serve(t.Site)
    llm, llm_base = t.serve(t.FakeOllama)
    t.build_site(base)
    config.OLLAMA_URL = llm_base + "/api/chat"
    config.EXTRACT_ENGINE = "builtin"
    config.DELAY_SECONDS = 0
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        d = Path(d)
        dbp, srcs = str(d / "db.sqlite"), d / "sources.csv"
        srcs.write_text(f"name,url,place,active,js\nCODA,{base}/nieuws,Apeldoorn,yes,no\n")
        server.configure(db_path=dbp, sources_csv=str(srcs), delay=0)
        client = TestClient(server.app, headers={"X-Admin-Request": "1"})

        # ---- the Run button -------------------------------------------------
        r = client.post("/api/run", json={})
        assert r.status_code == 200, r.text
        assert client.post("/api/run", json={}).status_code in (409, 200)  # second one refused while running
        for _ in range(100):
            st = client.get("/api/run").json()
            if not st["running"]:
                break
            time.sleep(0.2)
        assert not st["running"] and st["result"].startswith("Done"), st
        assert any("pages found" in line for line in st["lines"]), st["lines"]
        hist = client.get("/api/runs").json()
        runs = hist["runs"]
        assert runs and runs[0]["source"] == "CODA" and runs[0]["found"] > 0
        assert "week" in hist["cost"] and "usd" in hist["cost"]["all"], hist["cost"]
        print("ok  run button, live log and run history")

        # ---- summary and queue ---------------------------------------------
        s = client.get("/api/summary").json()
        assert s["new"] == 3 and s["approved"] == 0, s
        queue = client.get("/api/calls?review=New").json()
        assert [c["title"] for c in queue][:1] == ["Makersregeling Apeldoorn"], queue  # soonest first
        paper = next(c for c in queue if "Paper Art" in c["title"])
        detail = client.get("/api/calls/" + paper["key"]).json()
        assert "DEADLINE 2027-07-01" in detail["page_text"], "page text not stored"
        assert detail["source"] == "CODA"
        print("ok  review queue, sorted, with the page text")

        # ---- editing and approving -----------------------------------------
        bad = client.patch("/api/calls/" + paper["key"], json={"fields": {"deadline": "1 juli"}})
        assert bad.status_code == 400 and "date" in bad.json()["error"]
        bad = client.patch("/api/calls/" + paper["key"], json={"fields": {"colour": "red"}})
        assert bad.status_code == 400
        ok = client.patch("/api/calls/" + paper["key"], json={
            "fields": {"pays_artist": "Fee following the Fair Practice Code", "deadline": "2020-01-01"},
            "review": "Approved"}).json()
        assert ok["review"] == "Approved" and ok["status"] == "Closed", ok   # status follows the date
        ok = client.patch("/api/calls/" + paper["key"], json={"fields": {"deadline": "2027-07-01"}}).json()
        assert ok["status"] == "Open" and ok["pays_artist"].startswith("Fee"), ok
        stadsk = next(c for c in queue if "Stadskunstenaar" in c["title"])
        assert client.patch("/api/calls/" + stadsk["key"], json={"review": "Rejected"}).json()["review"] == "Rejected"
        s = client.get("/api/summary").json()
        assert (s["new"], s["approved"], s["rejected"]) == (1, 1, 1), s
        assert client.get("/api/calls/does-not-exist").status_code == 404
        print("ok  edit with checks, approve, reject")

        # ---- the public site only sees approved calls -----------------------
        pub = client.get("/calls.json").json()
        assert [c["title"] for c in pub] == ["CODA Paper Art 2027"], pub
        assert client.get("/").status_code == 200 and "Open Calls Gelderland" in client.get("/").text
        assert "Review" in client.get("/admin").text
        exp = client.post("/api/export").json()
        assert exp["written"] == 1
        print("ok  public site and calls.json show approved calls only")

        # ---- sources ---------------------------------------------------------
        srcs_list = client.get("/api/sources").json()
        coda = next(x for x in srcs_list if x["name"] == "CODA")
        assert coda["health"] == "ok" and coda["calls"] == 3 and coda["pages_relevant"] >= 3, coda
        assert client.post("/api/sources", json={"name": "X", "url": "museum.nl"}).status_code == 400
        added = client.post("/api/sources", json={"name": "Museum Arnhem", "url": "https://www.museumarnhem.nl/nieuws", "place": "Arnhem"})
        assert added.status_code == 200 and added.json()["health"] == "new"
        assert client.post("/api/sources", json={"name": "Museum Arnhem", "url": "https://x.nl"}).status_code == 409
        paused = client.patch("/api/sources/CODA", json={"active": False}).json()
        assert paused["health"] == "paused" and paused["managed"] == "admin"
        # sources.csv says active=yes, but the admin's choice wins
        c0 = db.connect(dbp)
        runner.sync_sources(c0, str(srcs))
        c0.close()
        assert next(x for x in client.get("/api/sources").json() if x["name"] == "CODA")["active"] == 0
        print("ok  sources: health, add with checks, pause; admin edits survive sources.csv")

        # ---- broken source health ------------------------------------------
        con = db.connect(dbp)
        for _ in range(3):
            con.execute("INSERT INTO runs (source,started,finished,found,judged,opened,new,updated,error) "
                        "VALUES ('Museum Arnhem',?,?,0,0,0,0,0,NULL)", (db.now(), db.now()))
        con.commit()
        h = next(x for x in client.get("/api/sources").json() if x["name"] == "Museum Arnhem")
        assert h["health"] == "broken" and "3 runs" in h["health_reason"], h
        assert client.get("/api/summary").json()["sources_broken"] == 1
        print("ok  a source that finds nothing three times is marked broken")

        # ---- password --------------------------------------------------------
        os.environ["ADMIN_PASSWORD"] = "geheim"
        try:
            assert client.get("/api/summary").status_code == 401
            assert client.get("/admin").status_code == 401
            assert client.get("/api/summary", auth=("boaz", "geheim")).status_code == 200
            assert client.get("/calls.json").status_code == 200     # public stays public
        finally:
            del os.environ["ADMIN_PASSWORD"]
        print("ok  optional password protects the admin, not the public site")
    site.shutdown(); llm.shutdown()


if __name__ == "__main__":
    main()
