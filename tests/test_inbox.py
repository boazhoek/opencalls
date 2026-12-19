"""The newsletter inbox, with a fake mailbox and a fake AI."""
import sys, tempfile
from datetime import date
from email.message import EmailMessage
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import ai, config, db, inbox  # noqa: E402

TODAY = date(2026, 12, 19)


def newsletter(msgid="<n1@kunstpand.example>"):
    m = EmailMessage()
    m["From"] = "Kunstpand Deventer <nieuws@kunstpand.example>"
    m["To"] = "opencalls@example.nl"
    m["Subject"] = "Nieuwsbrief december: open call Zomerexpo"
    m["Date"] = "Fri, 18 Dec 2026 10:00:00 +0100"
    m["Message-ID"] = msgid
    m.set_content("plain version")
    m.add_alternative("""<html><body><h1>Nieuws</h1>
      <p>Open call: Zomerexpo 2027. Stuur je voorstel uiterlijk 1 maart 2027 in.</p>
      <p><a href="https://kunstpand.list-manage.example/track/click?u=1&id=2">Lees meer over de Zomerexpo open call</a></p>
      <p>Opening Zout en tijd op 5 januari 2027.</p>
      <p><a href="https://kunstpand.example/agenda/zout">Zout en tijd</a></p>
      <p><a href="https://kunstpand.list-manage.example/unsubscribe?u=1">Uitschrijven</a>
         <a href="https://instagram.com/kunstpand">Instagram</a></p></body></html>""", subtype="html")
    return bytes(m)


class FakeBox:
    def __init__(self, raws): self.raws, self.searched = raws, []
    def search(self, charset, *crit): self.searched.append(crit); return "OK", [b" ".join(str(i + 1).encode() for i in range(len(self.raws)))]
    def fetch(self, i, what):
        assert "PEEK" in what, "must not mark mail as read"
        return "OK", [(b"1 (BODY[] {n}", self.raws[int(i) - 1]), b")"]
    def logout(self): pass


def fake_read(url, title, text, today=None, lessons=""):
    assert url.startswith("newsletter from Kunstpand Deventer") and "Links in this email" in text
    assert "Uitschrijven" not in text.split("Links in this email")[1], "no unsubscribe links"
    return [{"kind": "opportunity", "title": "Open call: Zomerexpo 2027", "organizer": "Kunstpand Deventer",
             "type": "open call", "deadline": "2027-03-01", "confidence": 0.9,
             "evidence": "Stuur je voorstel uiterlijk 1 maart 2027 in."},
            {"kind": "event", "title": "Opening Zout en tijd", "starts": "2027-01-05", "ends": "2027-01-05",
             "link": "https://kunstpand.example/agenda/zout", "confidence": 0.9,
             "evidence": "Opening Zout en tijd op 5 januari 2027."}]


def main():
    with tempfile.TemporaryDirectory() as d:
        con = db.connect(str(Path(d) / "t.sqlite"))
        old = ai.read_page; ai.read_page = fake_read
        resolved = []
        real = inbox.real_address
        inbox.real_address = lambda u: (resolved.append(u), "https://kunstpand.example/open-call-zomerexpo?x=1")[1]
        try:
            box = FakeBox([newsletter(), newsletter()])      # the same email twice: read once
            r = inbox.run(con, TODAY, log=lambda *_: None, connect=lambda: box)
            assert r == {"messages": 1, "calls": 1, "items": 1}, r
            call = con.execute("SELECT * FROM calls").fetchone()
            assert call["link"] == "https://kunstpand.example/open-call-zomerexpo?x=1"
            assert call["found_via"] == "newsletter: Kunstpand Deventer" and call["deadline"] == "2027-03-01"
            assert call["review"] == "New"
            assert "https://kunstpand.list-manage.example/track/click?u=1&id=2" in resolved, \
                "the click-counter link of the call is followed to its real address"
            item = con.execute("SELECT * FROM items").fetchone()
            assert item["kind"] == "event"
            row = con.execute("SELECT * FROM inbox").fetchone()
            assert row["subject"].startswith("Nieuwsbrief") and row["calls"] == 1
            assert "kunstpand.example" in row["hosts"]
            again = inbox.run(con, TODAY, log=lambda *_: None, connect=lambda: FakeBox([newsletter()]))
            assert again["messages"] == 0, "an email is read only once"
            assert inbox.pick_link({"title": "Zomerexpo open call"},
                                   [("Lees meer over de Zomerexpo open call", "https://a"), ("Zout", "https://b")]) == "https://a"
            # not set up: nothing happens
            config.IMAP_USER = config.IMAP_PASSWORD = ""
            assert inbox.run(con, TODAY, log=lambda *_: None) == {"messages": 0}
        finally:
            ai.read_page = old
            inbox.real_address = real
    print("all inbox tests passed")


if __name__ == "__main__":
    main()
