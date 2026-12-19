"""Newsletters to subscribe: spotting sign-ups, the researched list, status, sync, admin API."""
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import db, inbox, newsletters as nl, sync  # noqa: E402


def test_find_signup():
    page = "https://www.kunstpand.nl/agenda"
    assert nl.find_signup(b'<a href="https://kunstpand.us5.list-manage.com/subscribe?u=1">Meld je aan</a>', page) \
        .startswith("https://kunstpand.us5.list-manage.com/subscribe")
    assert nl.find_signup('<nav><a href="/over">Over</a><a href="/nieuwsbrief">Nieuwsbrief</a></nav>', page) \
        == "https://www.kunstpand.nl/nieuwsbrief"
    assert nl.find_signup('<footer><a href="/aanmelden">Schrijf je in voor onze nieuwsbrief</a></footer>', page) \
        == "https://www.kunstpand.nl/aanmelden"
    form = '<form action="/subscribe" method="post"><p>Blijf op de hoogte</p><input type="email" name="e"></form>'
    assert nl.find_signup(form, page) == page
    form2 = '<form action="https://x.us1.list-manage.com/subscribe/post?u=1"><input type="email"> Nieuwsbrief</form>'
    assert nl.find_signup(form2, page).startswith("https://x.us1.list-manage.com/")
    # not a newsletter: an unsubscribe link, a contact form, a mailto, a script
    assert nl.find_signup('<a href="https://x.list-manage.com/unsubscribe?u=1">Uitschrijven</a>', page) == ""
    assert nl.find_signup('<form><input type="email"><textarea>Bericht</textarea>Contact</form>', page) == ""
    assert nl.find_signup('<a href="mailto:info@x.nl">nieuwsbrief</a>', page) == ""
    assert nl.find_signup('<script>var u="https://eepurl.com/abc"</script><p>hi</p>', page) == ""


def main():
    test_find_signup()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        seed = Path(d) / "seed.json"
        seed.write_text(json.dumps([
            {"name": "CBK Nieuws", "organisation": "CBK", "region": "Gelderland", "site": "https://www.cbk.nl/",
             "signup_url": "https://cbk.nl/nieuwsbrief", "how": "form", "carries": ["open calls"],
             "frequency": "monthly", "language": "nl", "note": "own calls"},
            {"name": "Fonds", "site": "https://fonds.nl", "how": "email:info@fonds.nl", "carries": ["grants"]},
            {"name": "broken"}]), encoding="utf-8")
        path = str(Path(d) / "t.sqlite")
        con = db.connect(path)
        assert nl.seed(con, "2026-12-19 10:00:00", seed) == 2
        assert nl.set_status(con, "cbk.nl", "subscribed", "2026-12-19 11:00:00")
        assert nl.seed(con, "2026-12-20 10:00:00", seed) == 0                  # again: nothing new
        assert con.execute("SELECT status FROM newsletters WHERE id='cbk.nl'").fetchone()[0] == "subscribed"
        try:
            nl.set_status(con, "cbk.nl", "maybe", "x"); raise AssertionError
        except ValueError:
            pass
        # spotted while reading, once per organisation; a known one is left alone
        body = b'<footer><a href="/nieuwsbrief">Nieuwsbrief</a></footer>'
        assert nl.spot(con, body, "https://www.galerie-x.nl/agenda", "Galerie X", "Arnhem", "2026-12-19 12:00:00")
        assert not nl.spot(con, body, "https://galerie-x.nl/other", "Galerie X", "Arnhem", "2026-12-19 12:00:00")
        assert not nl.spot(con, body, "https://cbk.nl/agenda", "CBK", "", "2026-12-19 12:00:00")
        assert not nl.spot(con, b"<p>no sign-up</p>", "https://plain.nl/", "Plain", "", "2026-12-19 12:00:00")
        # mails from them arriving
        inbox._table(con)
        con.execute("INSERT INTO inbox (msgid, sender, sender_name) VALUES ('1','nieuws@mail.cbk.nl','CBK')")
        con.execute("INSERT INTO inbox (msgid, sender, sender_name) VALUES ('2','info@galerie-x.nl','X')")
        con.commit()
        items = {n["id"]: n for n in nl.listing(con)}
        assert items["cbk.nl"]["arriving"] == 1 and items["galerie-x.nl"]["arriving"] == 1
        assert items["fonds.nl"]["arriving"] == 0 and items["fonds.nl"]["carries"] == ["grants"]
        assert [n["status"] for n in nl.listing(con)][-1] == "subscribed"          # to do comes first
        assert items["galerie-x.nl"]["origin"] == "spotted" and items["galerie-x.nl"]["region"] == "Arnhem"

        # sync: the run's findings and your ticks travel; a newer tick wins
        con.close()
        ch = sync.collect(Path(path), "2026-12-19 00:00:00", "human")
        assert {r["id"] for r in ch["newsletters"]} == {"cbk.nl", "fonds.nl", "galerie-x.nl"}
        other = Path(d) / "o.sqlite"
        db.connect(str(other)).close()
        sync.apply(other, ch, "machine", "2026-12-19 00:00:00")
        o = db.connect(str(other))
        assert o.execute("SELECT status FROM newsletters WHERE id='cbk.nl'").fetchone()[0] == "subscribed"
        o.execute("UPDATE newsletters SET status='skip', status_at='2026-12-21 00:00:00' WHERE id='fonds.nl'")
        o.commit(); o.close()
        sync.apply(Path(path), sync.collect(other, "2026-12-20 00:00:00", "human"), "human", "2026-12-20 00:00:00")
        con = db.connect(path)
        assert con.execute("SELECT status FROM newsletters WHERE id='fonds.nl'").fetchone()[0] == "skip"
        con.close()

        # admin API
        from fastapi.testclient import TestClient
        from admin import server
        from pipeline import config
        server.configure(db_path=path, sources_csv="")
        old = config.IMAP_USER
        config.IMAP_USER = "opencalls@gmail.com"
        try:
            c = TestClient(server.app, headers={"X-Admin-Request": "1"})
            r = c.get("/api/newsletters").json()
            assert r["address"] == "opencalls@gmail.com" and len(r["items"]) >= 3
            assert c.post("/api/newsletters/status", json={"id": "galerie-x.nl", "status": "skip"}).json()["ok"]
            assert c.post("/api/newsletters/status", json={"id": "nope.nl", "status": "skip"}).status_code == 404
            assert c.post("/api/newsletters/status", json={"id": "cbk.nl", "status": "x"}).status_code == 400
        finally:
            config.IMAP_USER = old
    print("all newsletter tests passed")


if __name__ == "__main__":
    main()
