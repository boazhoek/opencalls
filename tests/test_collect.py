"""Offline tests. Sentences are taken from real Gelderland publications;
the XML follows the structure in KOOP's SRU 2.0 manual."""
import pathlib
import sys
from datetime import date

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import collect_overheid as c

SAMPLE_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<sru:searchRetrieveResponse xmlns:sru="http://docs.oasis-open.org/ns/search-ws/sruResponse"
  xmlns:gzd="http://standaarden.overheid.nl/sru"
  xmlns:dcterms="http://purl.org/dc/terms/"
  xmlns:overheidwetgeving="http://standaarden.overheid.nl/wetgeving/">
 <sru:numberOfRecords>1</sru:numberOfRecords>
 <sru:records><sru:record><sru:recordData><gzd:gzd>
  <gzd:originalData><overheidwetgeving:meta><overheidwetgeving:owmskern>
   <dcterms:identifier>gmb-2026-18660</dcterms:identifier>
   <dcterms:title>Subsidieregeling Impulsregeling Cultuur Arnhem 2026 t/m 2028</dcterms:title>
   <dcterms:type>Gemeenteblad</dcterms:type>
   <dcterms:creator>Arnhem</dcterms:creator>
   <dcterms:available>2026-01-16</dcterms:available>
  </overheidwetgeving:owmskern></overheidwetgeving:meta></gzd:originalData>
  <gzd:enrichedData>
   <gzd:prefferedUrl>https://zoek.officielebekendmakingen.nl/gmb-2026-18660.html</gzd:prefferedUrl>
   <gzd:itemUrl manifestation="pdf">https://repository.overheid.nl/frbr/gmb-2026-18660.pdf</gzd:itemUrl>
   <gzd:itemUrl manifestation="html">https://repository.overheid.nl/frbr/gmb-2026-18660.html</gzd:itemUrl>
  </gzd:enrichedData>
 </gzd:gzd></sru:recordData></sru:record></sru:records>
</sru:searchRetrieveResponse>"""


def test_parse():
    recs, total = c.parse_sru(SAMPLE_XML)
    assert total == 1
    r = recs[0]
    assert r["identifier"] == "gmb-2026-18660"
    assert r["creator"] == "Arnhem"
    assert r["url"].endswith("gmb-2026-18660.html")
    assert r["html_url"].startswith("https://repository.overheid.nl")


def test_closing_date_voor():
    t = ("De aanvraag gaat vergezeld van een plan. 2. Uitsluitend volledige en "
         "vóór 15 maart 2026 ingediende aanvragen worden in behandeling genomen. "
         "3. De aanvraag betreft een subsidie voor drie jaar.")
    w = c.extract_window(t)
    assert w["closes"] == date(2026, 3, 15), w


def test_window_with_dash():
    t = ("Deelregeling Openstelling aanvraag Verwijzing Mogelijk maken "
         "1 maart 2026 – 15 december 2027 Hoofdstuk 2.")
    w = c.extract_window(t)
    assert w["opens"] == date(2026, 3, 1), w
    assert w["closes"] == date(2027, 12, 15), w


def test_van_tot_en_met():
    t = ("III. Dat aanvragen kunnen worden ingediend van 18 februari 2026, "
         "9:00 uur tot en met 18 december 2026, 17:00 uur.")
    w = c.extract_window(t)
    assert w["opens"] == date(2026, 2, 18), w
    assert w["closes"] == date(2026, 12, 18), w


def test_opens_only():
    t = ("Aanvragen om subsidie op grond van paragraaf 4.15 kunnen vanaf "
         "5 januari 2026 worden ingediend.")
    w = c.extract_window(t)
    assert w["opens"] == date(2026, 1, 5) and w["closes"] is None, w


def test_no_apply_sentence():
    w = c.extract_window("Dit besluit treedt in werking op 1 januari 2026.")
    assert w["opens"] is None and w["closes"] is None


def test_row_status():
    rec = {"title": "X", "creator": "Arnhem", "url": "u"}
    past = c.to_row(rec, {"opens": None, "closes": date(2026, 3, 15),
                          "evidence": "e"}, date(2026, 11, 23))
    assert past["Status"] == "Closed" and past["Days left"] == -253
    future = c.to_row(rec, {"opens": None, "closes": date(2027, 1, 1),
                            "evidence": "e"}, date(2026, 11, 23))
    assert future["Status"] == "Review"


def test_query():
    q = c.build_query("Arnhem", date(2026, 1, 1))
    assert 'dt.creator="Arnhem"' in q and "dt.available>=2026-01-01" in q


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok ", name)
