"""Adding a call (or an exhibition, event ...) by hand in the admin."""
import sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient  # noqa: E402
from admin import server  # noqa: E402
from pipeline import ai, db  # noqa: E402
from pipeline.fetch import Result  # noqa: E402

PAGE = ("<html><head><title>Open call Zomerexpo</title></head><body><main><h1>Open call: Zomerexpo 2027</h1>"
        "<p>Kunstpand Deventer zoekt beeldend kunstenaars voor de zomerexpositie. Stuur je voorstel "
        "uiterlijk 1 maart 2027 in. Ook: opening van Zout en tijd op 5 december 2026.</p>"
        "<p>We betalen een honorarium van 500 euro.</p></main></body></html>")


class FakeFetcher:
    def get(self, url, *a):
        if "blocked" in url:
            raise PermissionError("robots.txt")
        return Result(body=PAGE.encode(), url=url, content_type="text/html; charset=utf-8")


def fake_read(url, title, text, today=None, lessons=""):
    return [{"kind": "opportunity", "title": "Open call: Zomerexpo 2027", "organizer": "Kunstpand Deventer",
             "type": "open call", "deadline": "2027-03-01", "place": "Deventer", "pays_artist": "€500 fee",
             "evidence": "Stuur je voorstel uiterlijk 1 maart 2027 in.", "timing": "deadline"},
            {"kind": "exhibition", "title": "Zout en tijd", "organizer": "Kunstpand Deventer",
             "starts": "2026-12-05", "evidence": "opening van Zout en tijd op 5 december 2026"}]


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        path = str(Path(d) / "t.sqlite")
        db.connect(path).close()
        server.configure(db_path=path, sources_csv="")
        server._fetcher = FakeFetcher()
        old = ai.read_page; ai.read_page = fake_read
        try:
            client = TestClient(server.app, headers={"X-Admin-Request": "1"})
            r = client.post("/api/add/read", json={"url": "https://kunstpand.example/zomerexpo"}).json()
            assert [f["kind"] for f in r["found"]] == ["opportunity", "exhibition"], r
            assert r["found"][0]["deadline"] == "2027-03-01" and "Zomerexpo" in r["text"]
            assert client.post("/api/add/read", json={"url": "https://blocked.example/x"}).status_code == 403
            assert client.post("/api/add/read", json={}).status_code == 400
            # pasted text works without opening anything
            r2 = client.post("/api/add/read", json={"text": "Open call Zomerexpo, deadline 1 maart 2027"}).json()
            assert r2["found"] and r2["url"] == ""
            print("ok  read a link or pasted text: suggestions, nothing saved yet")

            f = dict(r["found"][0], link=r["url"], notes="seen on Instagram")
            s = client.post("/api/add", json={"kind": "opportunity", "fields": f, "review": "Approved",
                                              "watch": True, "text": r["text"]}).json()
            call = client.get("/api/calls/" + s["key"]).json()
            assert call["review"] == "Approved" and call["status"] == "Open" and call["found_via"] == "kunstpand.example"
            assert "added by you" in call["notes"] and "seen on Instagram" in call["notes"]
            assert call["page_text"] and "Zomerexpo" in call["page_text"], "page text kept for the panel"
            assert s["watching"] and client.get("/api/sources").json()[0]["kind"] == "page"
            again = client.post("/api/add", json={"kind": "opportunity", "fields": f})
            assert again.status_code == 409, "already there"
            # an event-looking call is still added: you decided
            w = client.post("/api/add", json={"kind": "opportunity", "review": "New",
                                              "fields": {"title": "Workshop open call papier", "organizer": "CODA"}}).json()
            assert client.get("/api/calls/" + w["key"]).json()["review"] == "New"
            ex = client.post("/api/add", json={"kind": "exhibition", "fields": dict(r["found"][1], link=r["url"])}).json()
            items = client.get("/api/items").json()
            assert any(i["key"] == ex["key"] and i["review"] == "Approved" for i in (items if isinstance(items, list) else items["items"]))
            assert client.post("/api/add", json={"kind": "opportunity", "fields": {"title": "Hi"}}).status_code == 400
            assert client.post("/api/add", json={"kind": "poem", "fields": {"title": "Long enough", "organizer": "x"}}).status_code == 400
            # the page panel may show the new site now
            assert client.get("/api/page", params={"url": r["url"]}).status_code == 200
            print("ok  add: approved or to review, notes, page text, watch for next round, no doubles, other kinds")
        finally:
            ai.read_page = old
            server._fetcher = None
    print("\nall add-by-hand tests passed")


if __name__ == "__main__":
    main()
