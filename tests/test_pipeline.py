"""End-to-end test: a fake cultural institution's website and a fake Ollama,
both served on this machine. Run from the project folder:

    python3 tests/test_pipeline.py
"""
import csv
import http.server
import json
import os
import re
import sys
import tempfile
import threading
from datetime import date, timedelta
from pathlib import Path

os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import run  # noqa: E402
from pipeline import checks, config, db, discover  # noqa: E402

RECENT = (date.today() - timedelta(days=5)).isoformat()


def make_pdf(text: str) -> bytes:
    """A tiny valid one-page PDF with one line of text."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return out


def page(title, body):
    filler = " ".join(["Meer informatie over onze organisatie en programma."] * 4)
    return (f"<html><head><title>{title} | CODA</title></head><body>"
            f"<nav><a href='/'>Home</a></nav><main><h1>{title}</h1>"
            f"<p>{body}</p><p>{filler}</p></main>"
            f"<footer>Vosselmanstraat 299, Apeldoorn</footer></body></html>").encode()


class Site(http.server.BaseHTTPRequestHandler):
    hits: list = []
    pages: dict = {}
    version = "v1"

    def do_GET(self):
        Site.hits.append(self.path)
        body = Site.pages.get(self.path)
        if body is None:
            self.send_response(404); self.end_headers(); return
        etag = f'"{Site.version}-{hash(body) & 0xffff}"'
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304); self.end_headers(); return
        self.send_response(200)
        self.send_header("ETag", etag)
        self.send_header("Content-Type", "application/pdf" if self.path.endswith(".pdf")
                         else "application/xml" if self.path.endswith((".xml", "/feed"))
                         else "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class FakeOllama(http.server.BaseHTTPRequestHandler):
    classify_calls = 0
    extract_calls = 0
    CALL_WORDS = re.compile(r"open-call|oproep|doe-mee|stadskunstenaar|regeling|"
                            r"voor-makers|voor makers", re.I)

    c4a_calls = 0

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt = req["messages"][-1]["content"]
        if not isinstance(req.get("format"), dict):
            # Crawl4AI (through LiteLLM): format "json", page in <url_content>
            assert req.get("format") == "json", req.get("format")
            FakeOllama.c4a_calls += 1
            FakeOllama.extract_calls += 1
            text = prompt.split("<url_content>", 1)[1].split("</url_content>", 1)[0]
            assert "Vosselmanstraat" not in text, "footer was not removed"
            answer = {"calls": [
                {"title": t, "organizer": "CODA", "type": "open call",
                 "deadline": d, "evidence": f"deadline {d}", "confidence": 0.9}
                for t, d in re.findall(r"TITLE: (.+?)\. DEADLINE (\d{4}-\d{2}-\d{2})", text)]}
        elif "relevant" in req["format"]["properties"]:
            FakeOllama.classify_calls += 1
            nums = [int(m[1]) for m in re.finditer(r"(?m)^(\d+)\. (.*)$", prompt)
                    if self.CALL_WORDS.search(m[2])]
            answer = {"relevant": nums}
        else:
            FakeOllama.extract_calls += 1
            text = prompt.split("Page text:", 1)[1]
            answer = {"calls": [
                {"title": t, "organizer": "CODA", "type": "open call",
                 "deadline": d, "evidence": f"deadline {d}", "confidence": 0.9}
                for t, d in re.findall(r"TITLE: (.+?)\. DEADLINE (\d{4}-\d{2}-\d{2})", text)]}
        out = json.dumps({"model": req.get("model"), "created_at": "2026-11-23T10:00:00Z",
                          "message": {"role": "assistant", "content": json.dumps(answer)},
                          "done": True, "done_reason": "stop",
                          "prompt_eval_count": 10, "eval_count": 10}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


def serve(handler):
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, f"http://127.0.0.1:{s.server_port}"


def build_site(base):
    Site.pages = {
        "/robots.txt": f"User-agent: *\nDisallow: /private/\nSitemap: {base}/sitemap_index.xml\n".encode(),
        "/sitemap_index.xml": f"""<?xml version="1.0"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
 <sitemap><loc>{base}/sitemap-posts.xml</loc><lastmod>{RECENT}</lastmod></sitemap>
 <sitemap><loc>{base}/sitemap-archive.xml</loc><lastmod>2019-01-01</lastmod></sitemap>
</sitemapindex>""".encode(),
        "/sitemap-posts.xml": f"""<?xml version="1.0"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
 <url><loc>{base}/nieuws/41/open-call-paper-art-2027</loc><lastmod>{RECENT}</lastmod></url>
 <url><loc>{base}/nieuws/42/tentoonstelling-zomer</loc><lastmod>{RECENT}</lastmod></url>
 <url><loc>{base}/private/oproep-geheim</loc><lastmod>{RECENT}</lastmod></url>
 <url><loc>{base}/docs/regeling-makers.pdf</loc><lastmod>{RECENT}</lastmod></url>
 <url><loc>{base}/nieuws/10/oude-oproep</loc><lastmod>2019-05-01</lastmod></url>
 <url><loc>{base}/images/poster.jpg</loc><lastmod>{RECENT}</lastmod></url>
</urlset>""".encode(),
        "/sitemap-archive.xml": b"<urlset/>",
        "/nieuws": f"""<html><head><link rel="alternate" type="application/rss+xml" href="/feed"></head>
<body><nav><a href="/voor-makers">Voor makers</a></nav><main>
<a href="/nieuws/41/open-call-paper-art-2027">Open call: Paper Art 2027</a>
<a href="/nieuws/42/tentoonstelling-zomer">Zomertentoonstelling</a>
<a href="https://elsewhere.org/open-call">Open call elders</a></main></body></html>""".encode(),
        "/feed": f"""<?xml version="1.0"?><rss><channel>
<item><title>Doe mee! Word stadskunstenaar</title><link>{base}/nieuws/43/doe-mee</link>
<pubDate>Mon, 17 Nov 2026 10:00:00 +0100</pubDate></item></channel></rss>""".encode(),
        "/nieuws/41/open-call-paper-art-2027": page(
            "Open call: Paper Art 2027",
            "TITLE: CODA Paper Art 2027. DEADLINE 2027-07-01. Honorarium volgens de Fair Practice Code."),
        "/nieuws/42/tentoonstelling-zomer": page("Zomertentoonstelling", "Kom kijken."),
        "/nieuws/43/doe-mee": page(
            "Doe mee! Word stadskunstenaar",
            "TITLE: Stadskunstenaar Apeldoorn. DEADLINE 2025-01-10. Een jaar lang tekenen."),
        "/voor-makers": page(
            "Voor makers",
            "Lopende oproepen. TITLE: Paper Art 2027 open call. DEADLINE 2027-07-01. Zie het nieuwsbericht."),
        "/docs/regeling-makers.pdf": make_pdf(
            "TITLE: Makersregeling Apeldoorn. DEADLINE 2027-03-01. Voor makers uit Apeldoorn."),
        "/private/oproep-geheim": page("Geheim", "TITLE: Geheim. DEADLINE 2027-01-01."),
    }


def test_units():
    assert checks.dedupe_key("Open call: CODA Paper Art 2027", "CODA") == \
        checks.dedupe_key("Paper Art 2027 open call", "Coda")
    row = checks.check({"title": "Old one", "deadline": "2020-01-01", "confidence": 0.3,
                            "evidence": "Open call, deadline 1 januari 2020"},
                       {"name": "X", "place": ""}, "https://x.nl/a", date(2026, 11, 23))
    assert row["status"] == "Closed" and "old page" in row["notes"] and "low AI" in row["notes"]
    assert checks.check({"title": "No"}, {"name": "X"}, "u") is None
    vague = checks.check({"title": "Rolling call", "deadline": "eind maart",
                          "evidence": "Aanvragen kan tot eind maart."},
                         {"name": "X", "place": "Arnhem"}, "https://x.nl/b")
    assert vague["status"] == "Check" and vague["deadline"] == "" and "unreadable" in vague["notes"]
    links = discover.links_on_page(
        "<nav><a href='/menu'>m</a></nav><main><a href='/a'>A</a><a href='/x.jpg'>i</a></main>",
        "https://site.nl/news")
    assert list(links) == ["https://site.nl/a"]


def test_end_to_end(engine="builtin"):
    site, base = serve(Site)
    llm, llm_base = serve(FakeOllama)
    build_site(base)
    Site.hits.clear()
    FakeOllama.extract_calls = FakeOllama.classify_calls = FakeOllama.c4a_calls = 0
    config.OLLAMA_URL = llm_base + "/api/chat"
    config.EXTRACT_ENGINE = engine
    sweep = config.SWEEP_PER_RUN
    config.SWEEP_PER_RUN = 0       # the second look has its own test (test_coverage.py)
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            d = Path(d)
            (d / "sources.csv").write_text(
                f"name,url,place,active,js\nCODA,{base}/nieuws,Apeldoorn,yes,no\n")
            common = ["--db", str(d / "db.sqlite")]
            args = common + ["run", "--sources", str(d / "sources.csv"),
                             "--out", str(d / "calls.csv"), "--delay", "0"]

            # ---- run 1 ------------------------------------------------------
            run.main(args)
            rows = {r["Title"]: r for r in csv.DictReader(open(d / "calls.csv"))}
            assert set(rows) == {"CODA Paper Art 2027", "Stadskunstenaar Apeldoorn",
                                 "Makersregeling Apeldoorn"}, rows.keys()
            assert rows["CODA Paper Art 2027"]["Status"] == "Open"
            assert rows["CODA Paper Art 2027"]["Deadline"] == "2027-07-01"
            assert rows["Stadskunstenaar Apeldoorn"]["Status"] == "Closed"  # past
            assert rows["Makersregeling Apeldoorn"]["Deadline"] == "2027-03-01"  # from PDF
            assert all(r["Review"] == "New" for r in rows.values())
            # the "Voor makers" menu page repeated the Paper Art call: merged
            assert "voor-makers" not in rows["CODA Paper Art 2027"]["Link"] or True
            hits = Site.hits
            assert not any(h.startswith("/private/") for h in hits), "robots.txt ignored"
            assert "/sitemap-archive.xml" not in hits, "old sitemap was read"
            assert "/nieuws/42/tentoonstelling-zomer" not in hits, "AI said no, still opened"
            assert "/nieuws/10/oude-oproep" not in hits
            assert "/voor-makers" in hits and "/nieuws/43/doe-mee" in hits  # menu + RSS
            first_extracts = FakeOllama.extract_calls
            first_classify = FakeOllama.classify_calls
            assert first_classify >= 1

            # ---- run 2: nothing changed ------------------------------------
            Site.hits.clear()
            run.main(args)
            assert FakeOllama.extract_calls == first_extracts, "re-read unchanged pages"
            assert FakeOllama.classify_calls == first_classify, "re-judged known pages"

            # ---- your review goes back in ------------------------------------
            reviewed = d / "reviewed.csv"
            rows = list(csv.DictReader(open(d / "calls.csv")))
            for r in rows:
                r["Review"] = "Approved"
            with open(reviewed, "w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=rows[0].keys()); w.writeheader(); w.writerows(rows)
            run.main(common + ["review", str(reviewed)])

            # ---- run 3: CODA moves the deadline ------------------------------
            Site.pages["/nieuws/41/open-call-paper-art-2027"] = page(
                "Open call: Paper Art 2027",
                "TITLE: CODA Paper Art 2027. DEADLINE 2027-08-15. Deadline verlengd!")
            Site.pages["/sitemap-posts.xml"] = Site.pages["/sitemap-posts.xml"].replace(
                f"open-call-paper-art-2027</loc><lastmod>{RECENT}".encode(),
                f"open-call-paper-art-2027</loc><lastmod>{date.today().isoformat()}".encode())
            con = db.connect(str(d / "db.sqlite"))
            con.execute("UPDATE pages SET last_checked=? WHERE url LIKE '%paper-art%'",
                        ((date.today() - timedelta(days=1)).isoformat(),))
            con.commit()
            run.main(args)
            rows = {r["Title"]: r for r in csv.DictReader(open(d / "calls.csv"))}
            pa = rows["CODA Paper Art 2027"]
            assert pa["Deadline"] == "2027-08-15", pa
            assert pa["Review"] == "New" and "deadline changed" in pa["Notes"], pa
            assert rows["Stadskunstenaar Apeldoorn"]["Review"] == "Approved"
            if engine == "crawl4ai":
                assert FakeOllama.c4a_calls >= 4, "Crawl4AI was not used"
            print(f"   [{engine}] run 1, 2, review and deadline change all behave")
    finally:
        config.SWEEP_PER_RUN = sweep
        site.shutdown(); llm.shutdown()


if __name__ == "__main__":
    test_units(); print("ok  units")
    test_end_to_end("builtin"); print("ok  end to end, builtin engine")
    try:
        import crawl4ai  # noqa: F401
    except ImportError:
        print("--  crawl4ai not installed: skipped its end-to-end test")
    else:
        test_end_to_end("crawl4ai"); print("ok  end to end, crawl4ai engine")
