"""The safety nets against missed calls: call words on a link, learned
sections, links inside read pages, the second look, and missed calls."""
import sys, tempfile
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import ai, config, coverage, db, discover, runner  # noqa: E402
from pipeline.fetch import Result  # noqa: E402

TODAY = date(2026, 11, 24)
B = "https://kunsthuis.example"


class FakeFetcher:
    def __init__(self, pages): self.pages, self.hits = pages, []
    def get(self, url, etag="", last_modified=""):
        self.hits.append(url)
        body = self.pages.get(url)
        if body is None:
            raise OSError("404")
        return Result(body=body.encode(), url=url, content_type="text/html", etag="e1")
    render = get


def html(main): return f"<html><body><nav><a href='/menu'>Menu</a></nav><main>{main}</main></body></html>"


def test_words_and_sections():
    assert coverage.link_says_call(B + "/projecten/open-call-zomer-2027", None)
    assert coverage.link_says_call(B + "/nieuws/123", "Oproep: kunstenaars gezocht")
    assert coverage.link_says_call(B + "/en/artist-in-residence", "")
    assert not coverage.link_says_call(B + "/agenda/rondleiding-zondag", "Rondleiding")
    assert not coverage.link_says_call(B + "/agenda/workshop-aanmelden", "Workshop: aanmelden")
    assert coverage.link_says_call(B + "/aanmelden-expositie-2027", "")
    assert coverage.prefix(B + "/open-calls/zomer-2027") == "/open-calls/"
    assert coverage.prefix(B + "/en/open-calls/zomer") == "/en/open-calls/"
    assert coverage.prefix(B + "/contact") == ""
    assert coverage.GENERIC.match("/agenda/") and coverage.GENERIC.match("/en/news/") and not coverage.GENERIC.match("/open-calls/")
    print("ok  call words on links, sections")


def test_run_source_nets():
    with tempfile.TemporaryDirectory() as d:
        con = db.connect(str(Path(d) / "t.sqlite"))
        con.execute("INSERT INTO sources (name,url,active) VALUES ('Kunsthuis',?,1)", (B + "/nieuws",))
        src = dict(con.execute("SELECT * FROM sources").fetchone())
        # an earlier approved call lives under /projecten/
        db.save_page(con, B + "/projecten/oud", source="Kunsthuis", relevant=1, content_hash="x")
        con.execute("INSERT INTO calls (key,title,organizer,link,review,status) VALUES "
                    "('old','Oude call','Kunsthuis',?, 'Approved','Closed')", (B + "/projecten/oud",))
        # a page judged 'no' earlier, in that section
        db.save_page(con, B + "/projecten/nieuwe-ronde", source="Kunsthuis", relevant=0, etag="old")
        # a page judged 'no' earlier, elsewhere, whose text does mention a call
        db.save_page(con, B + "/over-ons/team", source="Kunsthuis", relevant=0)
        db.save_page(con, B + "/over-ons/huur", source="Kunsthuis", relevant=0)
        con.commit()

        found = {B + "/nieuws": {"title": "(the source page itself)", "lastmod": None, "via": "source"},
                 B + "/nieuws/7": {"title": "Oproep: makers gezocht", "lastmod": None, "via": "page"},
                 B + "/nieuws/8": {"title": "Concert in de tuin", "lastmod": None, "via": "page"}}
        pages = {B + "/nieuws": html("<a href='/nieuws/7'>Oproep</a>"),
                 B + "/nieuws/7": html("Open call for artists. Apply before 1 March 2027. "
                                       "<a href='/oproepen/2027/details'>Read the rules</a>"),
                 B + "/projecten/nieuwe-ronde": html("Nieuwe ronde: open call, deadline: 1 april 2027"),
                 B + "/over-ons/team": html("Open call voor makers: meld je aan vóór 1 februari 2027."),
                 B + "/over-ons/huur": html("Huur onze zaal voor je feest.")}
        old = (discover.discover, ai.classify_tiers, runner.read_items, config.SWEEP_PER_RUN)
        discover.discover = lambda *a, **k: found
        ai.classify_tiers = lambda pairs: {B + "/nieuws": 1}   # the AI only trusts the source page
        runner.read_items = lambda *a, **k: []
        config.SWEEP_PER_RUN = 10
        try:
            f = FakeFetcher(pages)
            stats = runner.run_source(con, f, src, TODAY, log=lambda *_: None)
        finally:
            discover.discover, ai.classify_tiers, runner.read_items, config.SWEEP_PER_RUN = old
        rel = {r["url"]: r["relevant"] for r in con.execute("SELECT url, relevant FROM pages")}
        assert rel[B + "/nieuws/7"] == 1, "call words on the link beat the AI's no"
        assert rel[B + "/nieuws/8"] == 0
        assert B + "/nieuws/7" in f.hits
        assert rel[B + "/projecten/nieuwe-ronde"] == 1, "learned section reopened"
        assert B + "/projecten/nieuwe-ronde" in f.hits, "and read (its old etag forgotten)"
        assert rel.get(B + "/oproepen/2027/details") is None, "link inside a read page: new candidate"
        assert stats["followed"] >= 1
        assert rel[B + "/over-ons/team"] == 1, "second look found call words in the text"
        assert rel[B + "/over-ons/huur"] == 0
        row = con.execute("SELECT * FROM pages WHERE url=?", (B + "/over-ons/team",)).fetchone()
        assert row["content_hash"] is None and row["etag"] is None and row["swept"]
        assert stats["swept"] == 2 and stats["rescued"] >= 2, stats
        assert not coverage.sweep_list(con, "Kunsthuis", TODAY, 10, "2000-01-01"), "not due again for a month"
        print("ok  run: link words, learned sections, followed links, second look")


def test_missed():
    with tempfile.TemporaryDirectory() as d:
        con = db.connect(str(Path(d) / "t.sqlite"))
        con.execute("INSERT INTO sources (name,url,active) VALUES ('Kunsthuis',?,1)", (B + "/nieuws",))
        con.execute("INSERT INTO sources (name,url,active) VALUES ('Directory','https://dir.example',1)")
        db.save_page(con, B + "/oproep-x", source="Directory")
        db.save_page(con, B + "/oproep-y", source="Kunsthuis")
        con.execute("INSERT INTO calls (key,title,link,review) VALUES ('x','Oproep X',?,'New')", (B + "/oproep-x",))
        con.execute("INSERT INTO calls (key,title,link,review) VALUES ('y','Oproep Y',?,'New')", (B + "/oproep-y",))
        m = coverage.missed(con)
        assert [c["key"] for c in m["Kunsthuis"]] == ["x"], m
        r = coverage.report(con, "Kunsthuis")
        assert r["pages"] == 1 and len(r["missed"]) == 1
        # sections: approved there, not outweighed by rejections, never news or agenda
        for k, link, rev in [("a1", "/regelingen/a", "Approved"), ("a2", "/agenda/oproep", "Approved"),
                             ("a3", "/projecten/x", "Approved"), ("r1", "/projecten/y", "Rejected"),
                             ("r2", "/projecten/z", "Rejected")]:
            con.execute("INSERT INTO calls (key,title,link,review) VALUES (?,?,?,?)", (k, k, B + link, rev))
        assert coverage.learned_prefixes(con, "Kunsthuis") == {"/regelingen/"}
        print("ok  missed calls: found elsewhere, on a watched site; sections learned carefully")


if __name__ == "__main__":
    test_words_and_sections(); test_run_source_nets(); test_missed()
    print("\nall coverage tests passed")
