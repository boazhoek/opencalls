"""The list of websites for the Google Sheet."""
import csv, io, sys, tempfile, urllib.error
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import db, websites  # noqa: E402


class Web:
    def __init__(self): self.seen = []
    def get(self, url):
        self.seen.append(url)
        if "slak" in url: raise PermissionError("robots")
        if "nyma" in url: raise OSError("no such host")
        if "acec" in url: raise urllib.error.HTTPError(url, 404, "gone", {}, None)


def main():
    with tempfile.TemporaryDirectory() as d:
        con = db.connect(str(Path(d) / "t.sqlite"))
        for n, u, p, a, note in [("ArtEZ agenda", "https://www.artez.nl/en/agenda", "Arnhem / Zwolle / Enschede", 1, ""),
                                 ("ArtEZ funds overview", "https://www.artez.nl/en/art-design", "Gelderland", 0, ""),
                                 ("POST", "https://platformpost.nl", "Arnhem", 1, ""),
                                 ("TENT", "http://www.tentrotterdam.nl", "Rotterdam", 0, ""),
                                 ("Go Short", "https://www.goshort.nl/en/industry", "Nijmegen", 0, "Paused: site refuses programs"),
                                 ("SLAK nieuws", "https://www.slak.nl/nieuws", "Arnhem", 1, "")]:
            con.execute("INSERT INTO sources (name,url,place,active,notes) VALUES (?,?,?,?,?)", (n, u, p, a, note))
        con.execute("INSERT INTO runs (source,started,finished,found,error) VALUES ('POST','2027-01-02T05:00','2027-01-02T05:01',0,'timeout')")
        con.execute("INSERT INTO calls (key,title,link,review,organizer,place,found_via) VALUES "
                    "('a','Open call','https://nieuweplek.nl/x','New','=Nieuwe Plek','Ede','zoektocht')")
        rows = websites.build(con)
        by = {r["Website"]: r for r in rows}
        one = lambda part: [r for r in rows if part in r["Website"]]
        assert len(one("artez.nl")) == 1 and one("artez.nl")[0]["Status"] == "In gebruik"
        assert one("platformpost")[0]["Status"] == "Kapot" and one("platformpost")[0]["Plaats"] == "Nijmegen"
        assert one("tentrotterdam")[0]["Status"] == "Staat klaar" and one("goshort")[0]["Status"] == "Niet gebruiken"
        assert len(one("slak.nl")) == 1 and one("slak.nl")[0]["Status"] == "In gebruik", "a known site that became a source"
        assert one("nieuweplek")[0]["Provincie"] == "Gelderland" and one("nieuweplek")[0]["Status"] == "Nog toevoegen"
        assert len([r for r in rows if r["Organisatie"].startswith("Gemeente ") and r["Provincie"] == "Gelderland"]) >= 50
        assert rows[0]["Organisatie"] == "BOK Prikbord" and rows[0]["Status"] == "Zelf bekijken"
        first = next(r for r in rows if r["Provincie"] != websites.BOARDS)
        assert first["Provincie"] == "Gelderland" and first["Status"] in ("In gebruik", "Kapot")
        hosts = [(websites.host(r["Website"]), r["Provincie"]) for r in rows]
        assert len(hosts) == len(set(hosts))
        assert {r["Provincie"] for r in rows} <= set(websites.REGIONS)
        web = Web()
        n = websites.check(rows, date(2027, 1, 2), 400, web, log=lambda *_: None)
        assert n == len(web.seen) and not any("platformpost" in u or "boknet" in u or "e-flux" in u for u in web.seen)
        assert one("nyma")[0]["Adres"] == "werkt niet" and one("acec")[0]["Adres"] == "werkt niet"
        assert one("krollermuller")[0]["Adres"] == "klopt"
        out = Path(d) / "websites.csv"; out.write_text(websites.text(rows), encoding="utf-8")
        assert "=Nieuwe Plek" not in out.read_text(encoding="utf-8")
        again = websites.build(con, previous=websites.read(out))
        assert websites.text(again) == websites.text(rows), "same input, same file"
        assert websites.check(again, date(2027, 1, 3), 400, web, log=lambda *_: None) == 0
        assert websites.check(again, date(2027, 1, 10), 400, web, log=lambda *_: None) >= 2, "failed ones again after a week"
        assert next(csv.reader(io.StringIO(websites.text(rows)))) == websites.HEAD
    print("all websites tests passed")


if __name__ == "__main__":
    main()
