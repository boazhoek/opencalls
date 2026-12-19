"""Tests for the date check and the evaluation. Run from the project folder:

    python3 tests/test_dates_eval.py
"""
import csv
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from pipeline import checks, config, dates  # noqa: E402

D = date(2027, 7, 1)


def test_dates_found_in_many_notations():
    exact = [
        "Stuur je voorstel uiterlijk 1 juli 2027 in.",
        "Deadline: 1 July 2027, 23:59",
        "Apply before July 1st, 2027.",
        "Inzenden kan tot 01-07-2027.",
        "Inzenden kan tot 1/7/2027.",
        "deadline 2027-07-01",
        "uiterlijk donderdag 1 jul. 2027",
        "op 1e juli 2027",
    ]
    for t in exact:
        assert dates.on_page(D, t) == "exact", t
    assert dates.on_page(D, "Sluit op 1 juli, dus wees op tijd.") == "no_year"
    assert dates.on_page(D, "Deadline 2 juli 2027.") == "missing"
    assert dates.on_page(D, "") == "missing"
    assert dates.on_page(date(2027, 3, 15), "vóór 15 mrt 2027 indienen") == "exact"
    assert dates.on_page(date(2023, 12, 18), "vóór maandag 18 december 2023") == "exact"
    # names that look like months must not count
    full, partial = dates.find("De Jan van Eyck Academie in Maastricht")
    assert not full and not partial


def test_check_uses_page_text():
    src = {"name": "CODA", "place": "Apeldoorn"}
    today = date(2026, 11, 23)
    ok = checks.check({"title": "Paper Art", "deadline": "2027-07-01",
                       "evidence": "Stuur je voorstel voor 1 juli 2027 in."}, src, "u",
                      today, page_text="Stuur je voorstel voor 1 juli 2027 in.")
    assert ok["status"] == "Open" and ok["notes"] == ""
    invented = checks.check({"title": "Paper Art", "deadline": "2027-09-09",
                             "evidence": "Stuur je voorstel voor 1 juli 2027 in."}, src, "u",
                            today, page_text="Stuur je voorstel voor 1 juli 2027 in.")
    assert invented["status"] == "Check" and "not on the page" in invented["notes"]
    noyear = checks.check({"title": "Paper Art", "deadline": "2027-07-01",
                           "evidence": "Insturen kan tot 1 juli."}, src, "u",
                          today, page_text="Insturen kan tot 1 juli.")
    assert noyear["status"] == "Open" and "without a year" in noyear["notes"]


def test_score_page():
    from pipeline.evaluate import score_page
    row = {"title": "CODA Paper Art 2027", "deadline": "2026-06-30", "notes": ""}
    g = {"expect": "call", "title_contains": "paper art", "deadline": "2026-06-30"}
    assert score_page(g, [row], True) == {"judge_ok": True, "found_ok": True,
                                          "match": row, "deadline_ok": True}
    g2 = dict(g, deadline="2026-07-01")
    assert score_page(g2, [row], True)["deadline_ok"] is False
    assert score_page(dict(g, deadline="?"), [row], True)["deadline_ok"] is None
    assert score_page(g, [], False)["found_ok"] is False
    none = {"expect": "none", "title_contains": "", "deadline": ""}
    assert score_page(none, [], False)["found_ok"] is True
    assert score_page(none, [row], True)["found_ok"] is False      # false alarm
    assert score_page(none, [row], True)["judge_ok"] is None        # keeping a news page is fine
    assert score_page(g, [row], False)["judge_ok"] is False           # dropping a call page is not


def test_evaluate_against_fake_site():
    import test_pipeline as t
    from pipeline import evaluate
    site, base = t.serve(t.Site)
    llm, llm_base = t.serve(t.FakeOllama)
    t.build_site(base)
    config.OLLAMA_URL = llm_base + "/api/chat"
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            d = Path(d)
            golden = d / "golden.csv"
            golden.write_text(
                "url,expect,title_contains,deadline,checked,notes\n"
                f"{base}/nieuws/41/open-call-paper-art-2027,call,Paper Art,2027-07-01,yes,\n"
                f"{base}/nieuws/43/doe-mee,call,Stadskunstenaar,2025-01-11,yes,deliberately wrong\n"
                f"{base}/docs/regeling-makers.pdf,call,Makersregeling,2027-03-01,yes,\n"
                f"{base}/nieuws/42/tentoonstelling-zomer,none,,,yes,\n")
            engines = ["builtin"]
            try:
                import crawl4ai  # noqa: F401
                engines.append("crawl4ai")
            except ImportError:
                pass
            t.Site.hits.clear()
            summary = evaluate.evaluate(str(golden), engines, ["fake-model"],
                                        out_path=str(d / "res.csv"),
                                        cache=str(d / "cache"), delay=0)
            for s in summary:
                assert s["calls_found"] == 3 and s["calls_total"] == 3, s
                assert s["deadline_right"] == 2 and s["deadline_total"] == 3, s  # one wrong on purpose
                assert s["false_alarms"] == 0 and s["none_total"] == 1, s
                assert s["judged_right"] == 3 and s["judged_total"] == 3, s   # the 3 call pages kept
            rows = list(csv.DictReader(open(d / "res.csv")))
            assert len(rows) == 4 * len(engines)
            # pages were downloaded once, not once per engine
            page_hits = [h for h in t.Site.hits if not h.startswith("/robots")]
            assert len(page_hits) == 4, page_hits
            assert config.OLLAMA_MODEL != "fake-model"     # restored afterwards
    finally:
        site.shutdown(); llm.shutdown()


def test_copied_example_words_and_date_in_evidence():
    # seen on a real page with llama3.1: the date only in the evidence sentence
    # (in markdown bold) and deadline_text copied from the prompt's examples
    page = "Wil je meedoen? Dien je voorstel uiterlijk 30 juni 2026 in."
    call = {"title": "Open call: CODA Paper Art 2027", "deadline": "", "confidence": 1,
            "deadline_text": "eind maart",
            "evidence": "Wil je meedoen? Dien je voorstel uiterlijk **30 juni 2026** in."}
    r = checks.check(call, {"name": "CODA"}, "https://x", today=date(2026, 11, 24), page_text=page)
    assert r["deadline"] == "2026-06-30" and r["status"] == "Closed", r
    assert r["deadline_text"] == "" and "**" not in r["evidence"], r
    assert "not on the page" in r["notes"], r



def test_old_edition_without_full_date():
    # seen on studiumgenerale.artez.nl: "In spring 2023", no full date
    call = {"title": "Residency open call", "deadline": "2023-03", "confidence": 0.8,
            "deadline_text": "In spring 2023", "evidence": "Apply for the residency in spring 2023."}
    r = checks.check(call, {"name": "ArtEZ"}, "https://x", today=date(2026, 11, 24))
    assert r["status"] == "Closed" and "old: only mentions 2023" in r["notes"], r
    call = {"title": "Open call 2027", "deadline": None, "confidence": 0.8,
            "deadline_text": "spring 2027", "evidence": "The open call opens in spring 2027."}
    r = checks.check(call, {"name": "X"}, "https://x", today=date(2026, 11, 24))
    assert r["status"] == "Check", r


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok ", name)


def test_events_and_unbacked_suggestions_are_dropped():
    # seen in the first real run: 93 of 100 suggestions had no quote,
    # the rest were workshops, open days and knowledge sessions
    src, today = {"name": "Cultuur Oost"}, date(2026, 11, 24)
    page = "Workshop dans. Meld je aan voor de workshop. Open call: stuur je voorstel in voor 1 maart 2027."
    drop = [
        {"title": "Workshop dans", "evidence": "Meld je aan voor de workshop."},
        {"title": "Leernetwerk cultuurverbinders", "evidence": "Datum: di 1 september 2026"},
        {"title": "CODA Daktuin", "evidence": ""},
        {"title": "Open call", "evidence": "This sentence is not on the page at all."},
    ]
    for c in drop:
        assert checks.check(c, src, "u", today, page_text=page) is None, c
    keep = {"title": "Open call", "deadline": "2027-03-01",
            "evidence": "Open call: stuur je voorstel in voor 1 maart 2027."}
    assert checks.check(keep, src, "u", today, page_text=page)["status"] == "Open"
    assert not checks.page_may_have_calls("Rondleiding door de tuin, elke zondag.")
    assert checks.page_may_have_calls("Subsidie voor makers aanvragen")
