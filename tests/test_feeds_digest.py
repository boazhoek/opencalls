"""feed.xml, deadlines.ics and the weekly email."""
import sys, tempfile, xml.dom.minidom
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import config, db, digest, export, feeds  # noqa: E402

TODAY = date(2026, 11, 24)


def add(con, key, title, deadline, review="Approved", timing=""):
    db.save_call(con, {"key": key, "title": title, "organizer": "Huis, Arnhem", "type": "residency",
                       "deadline": deadline, "status": "Open", "link": f"https://x.nl/{key}",
                       "found_via": "x.nl", "evidence": "Open call", "series": key, "notes": ""})
    con.execute("UPDATE calls SET review=?, timing=? WHERE key=?", (review, timing, key))


def main():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        con = db.connect(str(d / "t.sqlite"))
        add(con, "a", "Residentie; Arnhem, 2027", "2027-03-01")
        add(con, "b", "Fonds altijd open", "", timing="rolling")
        add(con, "c", "Te laat", "2026-01-01")
        add(con, "n", "Nog niet bekeken", "2027-04-01", review="New")
        con.commit()
        export.export_json(con, str(d / "calls.json"))
        rss = (d / "feed.xml").read_text()
        xml.dom.minidom.parseString(rss)             # well formed
        assert "Residentie; Arnhem, 2027" in rss and "Fonds altijd open" in rss
        assert "Nog niet bekeken" not in rss and "Te laat" not in rss
        ics = (d / "deadlines.ics").read_bytes().decode()
        assert ics.count("BEGIN:VEVENT") == 1 and "DTSTART;VALUE=DATE:20270301" in ics
        assert "Residentie" + chr(92) + "; Arnhem" + chr(92) + ", 2027" in ics and "TRIGGER:-P7D" in ics
        assert all(len(l.encode()) <= 75 for l in ics.split("\r\n")), "lines folded"
        assert feeds.slug({"title": "Résidence 2027!", "organizer": "Huis"}) == "residence-2027-huis"
        print("ok  feed.xml and deadlines.ics")

        # the weekly email
        config.LOG_DIR = d / "logs"
        (d / "subs.txt").write_text("a@b.nl\n# a comment\nA@b.nl\nc@d.nl\n")
        digest.SUBSCRIBERS = d / "subs.txt"
        old = digest.subscribers.__defaults__
        digest.subscribers.__defaults__ = (d / "subs.txt",)
        assert digest.subscribers() == ["a@b.nl", "c@d.nl"]
        r = digest.run(con, preview=True, today=TODAY, log=lambda *_: None)
        assert r["sent"] == 0 and r["calls"] == 2 and Path(r["preview"]).exists()
        page = Path(r["preview"]).read_text()
        assert "Residentie" in page and "Te laat" not in page and "Nog niet bekeken" not in page
        config.SMTP_HOST, config.SMTP_USER = "smtp.example", "calls@example.nl"
        outbox = []
        r = digest.run(con, today=TODAY, send=outbox.append, log=lambda *_: None)
        assert r["sent"] == 2 and [m["To"] for m in outbox] == ["a@b.nl", "c@d.nl"]
        assert "stop" in outbox[0].get_body(("plain",)).get_content()
        assert outbox[0]["List-Unsubscribe"] == "<mailto:calls@example.nl?subject=stop>"
        r = digest.run(con, today=TODAY, send=outbox.append, log=lambda *_: None)
        assert r["sent"] == 0, "a call is emailed only once"
        add(con, "s", "Sluit snel", "2026-12-01"); con.commit()
        digest.run(con, today=TODAY, send=outbox.append, log=lambda *_: None)
        later = digest.contents(con, date(2026, 11, 25))
        assert [c["key"] for c in later["soon"]] == ["s"] and not later["new"]
        digest.subscribers.__defaults__ = old
        config.SMTP_HOST = config.SMTP_USER = ""
        print("ok  weekly email: preview, one per person, never twice, closing soon")
    print("\nall feed and email tests passed")


if __name__ == "__main__":
    main()
