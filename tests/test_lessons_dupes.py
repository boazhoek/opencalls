"""Lessons from corrections, and near-duplicate merging."""
import sqlite3, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from pipeline import db, lessons, dupes, ai


def fresh():
    return db.connect(":memory:")


def call(con, key, title, org, link, deadline="", review="New", reason=None, via="Site A"):
    cols = {r[1] for r in con.execute("PRAGMA table_info(calls)")}
    row = {"key": key, "title": title, "organizer": org, "link": link, "deadline": deadline,
           "review": review, "reject_reason": reason, "found_via": via, "status": "Open",
           "first_seen": "2026-11-01", "updated": "2026-11-01", "notes": ""}
    row = {k: v for k, v in row.items() if k in cols}
    con.execute(f"INSERT INTO calls ({','.join(row)}) VALUES ({','.join('?'*len(row))})", list(row.values()))


def page(con, url, source):
    cols = {r[1] for r in con.execute("PRAGMA table_info(pages)")}
    row = {k: v for k, v in {"url": url, "source": source, "checked": "2026-11-01", "text": ""}.items() if k in cols}
    con.execute(f"INSERT INTO pages ({','.join(row)}) VALUES ({','.join('?'*len(row))})", list(row.values()))


def test_lessons():
    con = fresh()
    page(con, "https://a.nl/1", "Site A"); page(con, "https://a.nl/2", "Site A")
    page(con, "https://a.nl/3", "Site A"); page(con, "https://b.nl/1", "Site B")
    call(con, "k1", "Drawing workshop Saturday", "A", "https://a.nl/1", review="Rejected", reason="event or workshop")
    call(con, "k2", "Same thing twice", "A", "https://a.nl/2", review="Rejected", reason="duplicate")
    call(con, "k3", "Open call summer show", "A", "https://a.nl/3", review="Approved")
    call(con, "k4", "Workshop elsewhere", "B", "https://b.nl/1", review="Rejected", reason="event or workshop")
    text = lessons.for_source(con, "Site A")
    assert "Drawing workshop Saturday" in text and "event or workshop" in text, text
    assert "Same thing twice" not in text, "a duplicate is no lesson about the kind"
    assert "Open call summer show" in text, "approved examples are shown"
    assert "Workshop elsewhere" not in text, "lessons stay per source"
    assert lessons.for_source(con, "Nobody") == ""
    con.execute("INSERT INTO sources (name,url,active,notes) VALUES ('Site C','https://c.nl',1,'Calls are under Projecten')")
    assert lessons.for_source(con, "Site C").startswith("About this website: Calls are under Projecten")

    seen = {}
    def fake_chat(prompt, *a, **k):
        seen["prompt"] = prompt
        return {"items": []}
    old = ai.chat; ai.chat = fake_chat
    try:
        ai.read_page("https://a.nl/x", "t", "Open call for artists. Apply before 1 March.", lessons=text)
    except Exception:
        pass
    finally:
        ai.chat = old
    assert "Drawing workshop Saturday" in seen.get("prompt", ""), "lessons reach the prompt"


def test_dupes_and_merge():
    con = fresh()
    call(con, "x1", "Open call: Artist in Residence Arnhem 2027", "Stichting Kunst Arnhem",
         "https://a.nl/air", deadline="2027-03-01", via="Site A")
    call(con, "x2", "Artist in residence Arnhem", "Kunst Arnhem", "https://b.nl/air",
         deadline="2027-03-01", via="Site B")
    call(con, "x3", "Artist in residence Arnhem", "Kunst Arnhem", "https://b.nl/old",
         deadline="2026-03-01", via="Site B")  # last year's round: not a duplicate
    call(con, "x4", "Photography prize Zwolle", "Foto Zwolle", "https://c.nl/p", deadline="2027-03-01")
    found = dupes.candidates(con)
    assert found.get("x2") == ["x1"], found
    assert "x4" not in found
    dupes.merge(con, "x2", "x1", "2026-11-24")
    kept = con.execute("SELECT * FROM calls WHERE key='x1'").fetchone()
    gone = con.execute("SELECT * FROM calls WHERE key='x2'").fetchone()
    assert kept["found_via"] == "Site A, Site B", kept["found_via"]
    assert "merged with" in kept["notes"]
    assert gone["review"] == "Rejected" and gone["reject_reason"] == "duplicate"
    assert "x2" not in dupes.candidates(con)


if __name__ == "__main__":
    test_lessons(); test_dupes_and_merge(); print("lessons and duplicate tests passed")
