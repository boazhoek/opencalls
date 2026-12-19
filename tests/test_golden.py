"""The test set grows from your reviews."""
import csv, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import clean, db, golden  # noqa: E402

TEXT = "Open call Zomerexpo 2027\nKunstpand zoekt kunstenaars. Stuur je voorstel uiterlijk 1 maart 2027 in. " * 4


def main():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        con = db.connect(str(d / "t.sqlite"))
        for url, title, review, reason, deadline in [
                ("https://a.nl/call", "Open call: Zomerexpo Deventer 2027", "Approved", None, "2027-03-01"),
                ("https://a.nl/workshop", "Workshop papier scheppen", "Rejected", "event or workshop", ""),
                ("https://a.nl/dup", "Zomerexpo twice", "Rejected", "duplicate", ""),
                ("https://a.nl/nodate", "Atelier regeling", "Approved", None, "")]:
            db.save_page(con, url, source="A", relevant=1, page_text=TEXT)
            con.execute("INSERT INTO calls (key,title,link,review,reject_reason,deadline,updated) VALUES (?,?,?,?,?,?,?)",
                        (url, title, url, review, reason, deadline, "2026-12-19"))
        con.commit()
        g = d / "golden.csv"
        g.write_text("url,expect,title_contains,deadline,checked,notes\nhttps://old.nl/x,call,Paper,2026-06-30,claude,\n")
        r = golden.from_reviews(con, g, d / "cache")
        assert r == {"call": 1, "none": 1, "total": 3}, r
        rows = list(csv.DictReader(open(g, encoding="utf-8")))
        assert rows[0]["url"] == "https://old.nl/x", "your own rows stay"
        call = next(x for x in rows if x["url"] == "https://a.nl/call")
        assert call["expect"] == "call" and call["deadline"] == "2027-03-01" and call["title_contains"] == "zomerexpo"
        assert next(x for x in rows if x["url"] == "https://a.nl/workshop")["expect"] == "none"
        assert golden.from_reviews(con, g, d / "cache") == {"call": 0, "none": 0, "total": 3}, "no doubles"
        body = next((d / "cache").glob("*.body")).read_bytes()
        title, text = clean.to_text(body, "text/plain; charset=utf-8", "https://a.nl/call")
        assert title.startswith("Open call Zomerexpo") and "1 maart 2027" in text
    print("all test-set tests passed")


if __name__ == "__main__":
    main()
