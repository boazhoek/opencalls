"""The Google Sheet: layout plan, .xlsx, descriptions, and the Apps Script painter."""
import json, shutil, subprocess, sys, tempfile
from datetime import date
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pipeline import ai, config, db, sheet  # noqa: E402

TODAY = date(2026, 12, 20)


def fill(con):
    con.execute("INSERT INTO sources (name,url,place,active) VALUES ('Plaatsmaken','https://plaatsmaken.nl/nieuws','Arnhem',1)")
    con.execute("INSERT INTO sources (name,url,place,active) VALUES ('AFK','https://www.afk.nl/regelingen','Amsterdam',0)")
    rows = [("a", "Open call Zomerexpo", "Plaatsmaken", "open call", "2026-12-28", "New", "https://plaatsmaken.nl/oc", "Arnhem", ""),
            ("b", "Werkbijdrage", "Mondriaan Fonds", "grant", "", "Approved", "https://mondriaanfonds.nl/x", "Nederland", "rolling"),
            ("c", "Residentie", "Rijksakademie", "residency", "2027-02-01", "New", "https://rijksakademie.nl/r", "Amsterdam", ""),
            ("d", "Oude call", "X", "open call", "2024-01-01", "Rejected", "https://x.nl/o", "Haarlem", ""),
            ("e", "Expo 2026", "Plaatsmaken", "open call", "2026-12-01", "Approved", "https://plaatsmaken.nl/e", "Arnhem", "")]
    for k, t, o, ty, d, rv, l, p, tm in rows:
        con.execute("INSERT INTO calls (key,title,organizer,type,deadline,review,link,place,timing,status,summary,found_via,reject_reason) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (k, t, o, ty, d, rv, l, p, tm, "Open", f"Over {t}.", "x", "old edition" if rv == "Rejected" else None))
    con.execute("INSERT INTO items (key,kind,title,organizer,place,starts,ends,summary,review,link) VALUES "
                "('i','exhibition','Winterexpo','Dat Bolwerck','Zutphen','2026-12-06','2027-01-17','Groepsexpo.','New','https://datbolwerck.nl/w')")
    con.execute("INSERT INTO pages (url, source, page_text) VALUES ('https://plaatsmaken.nl/nieuws','Plaatsmaken',?)",
                ("Plaatsmaken is een platform voor kunstenaars in Arnhem met werkplaatsen en exposities. " * 5,))
    con.commit()


def main():
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "t.sqlite"
        con = db.connect(str(path))
        fill(con)
        p = sheet.plan(con, TODAY)
        ov, inst, lists, mij = p["tabs"]
        assert [t["name"] for t in p["tabs"]] == ["Overzicht", "Instellingen", "Uitleg", "Voor mij data"]
        assert mij["values"][0] == sheet.MIJ and mij["values"][1][0].startswith("=IF(W2") and mij["values"][1][4]
        assert all(r[9] for r in mij["values"][1:]) and len({r[9] for r in mij["values"][1:]}) == len(mij["values"]) - 1
        assert all(f.count("(") == f.count(")") for f in sheet.mij_formulas(2).values())
        H = ov["values"][ov["filter"]["r"]]
        col = {h: i for i, h in enumerate(H) if h}
        rows = ov["values"][ov["filter"]["r"] + 1:]
        # one flat list, to-review first, rejected last and filtered away by default
        sts = [row[col["Status"]] for row in rows]
        assert sts[0] == "Te beoordelen" and sts[-1] == "Afgewezen" and "Andere vondst" in sts and "Verlopen" in sts
        assert ov["filter"]["hide"] == {str(col["Status"]): ["Afgewezen"]}
        # deadline in 8 days: a real date, red; nothing else coloured
        i = next(k for k, row in enumerate(rows) if row[col["Wat"]] == "Open call Zomerexpo" or row[col["Wat"]] == "Zomerexpo")
        R = ov["filter"]["r"] + 1 + i
        assert ov["values"][R][col["Deadline"]] == "=DATE(2026,12,28)" and ov["fmt"][R][col["Deadline"]] == "dd-mm-yyyy"
        assert ov["bg"][R][col["Deadline"]] == sheet.SOON[0] and ov["values"][R][col["Wanneer"]] == "binnen 2 weken"
        assert ov["bg"][R][col["Soort"]] in ("#FFFFFF", sheet.BAND)
        assert "Over Open call Zomerexpo." in ov["notes"][R][col["Wat"]]
        i = next(k for k, row in enumerate(rows) if row[col["Wat"]] == "Werkbijdrage")
        R = ov["filter"]["r"] + 1 + i
        assert ov["values"][R][col["Deadline"]] == "doorlopend" and ov["values"][R][col["Soort"]] == "Subsidie"
        assert ov["values"][R][col["Link"]].startswith('=HYPERLINK("https://mondriaanfonds.nl/x"')
        assert any(b["color"] == sheet.YELLOW and b["vertical"] for b in ov["borders"])
        # short texts
        assert sheet.short_money("Kunstprojecten tot €10.000 per aanvraag; onderzoek tot €5.000") == "tot € 10.000"
        assert sheet.short_money("jaarlijks stipendium (bedrag niet genoemd)") == "stipendium"
        assert sheet.short_fee("geen kosten") == "" and sheet.short_fee("€ 25 inschrijfgeld") == "€ 25"
        assert sheet.short_who({"who_can_apply": "stichting of vereniging (geen individuele aanvragers)"}) == "alleen instellingen"
        assert sheet.short_who({"who_can_apply": "Haagse kunstenaars, collectieven en organisaties"}) == "iedereen · uit Den Haag"
        assert sheet.short_who({"who_can_apply": "beginnende kunstenaars tot 35 jaar uit Drenthe"}) == "starters · tot 35 jaar · uit Drenthe"
        assert sheet.short_title("Open Call VONK Lichtkunstfestival 2027 – Nieuwe Horizon", "VONK") == "Lichtkunstfestival 2027 – Nieuwe Horizon"
        assert len(sheet.short("woord " * 40, 52)) <= 52
        # organisations: source + newsletter merged, Gelderland first
        names = [row[1] for row in inst["values"]]
        assert names.index("Plaatsmaken") < names.index("AFK")
        # every grid is the same size
        for t in p["tabs"]:
            R, C = len(t["values"]), len(t["widths"])
            for k in ("bg", "fg", "bold", "italic", "align", "size"):
                assert len(t[k]) == R and all(len(row) == C for row in t[k]), (t["name"], k)
        # same data, same file: no new commit
        out = Path(d) / "sheet.json"
        assert sheet.write_json(con, out, TODAY) and not sheet.write_json(con, out, TODAY)

        # .xlsx: no gridlines, yellow lines, folded group
        xl = Path(d) / "s.xlsx"
        sheet.to_xlsx(p, xl)
        import openpyxl
        wb = openpyxl.load_workbook(xl)
        ws = wb["Overzicht"]
        assert ws.sheet_view.showGridLines is False
        colours = {c.border.right.color.rgb for row in ws.iter_rows() for c in row if c.border.right and c.border.right.color}
        assert "FFE8C96A" in colours and "FF9AA0A6" in colours
        assert any(ws.row_dimensions[i].hidden for i in range(1, ws.max_row + 1))       # rejected, filtered away
        assert ws.auto_filter.ref and any(c.comment for row in ws.iter_rows() for c in row)

        # descriptions: once per organisation, with the AI
        old_p, old_chat = config.provider, ai.chat
        config.provider = lambda model=None: ("anthropic", "claude-haiku-5-5")
        asked = []
        ai.chat = lambda prompt, schema: (asked.append(prompt), {"about": "Kunstenaarsplatform in Arnhem."})[1]
        try:
            n = sheet.describe_orgs(con, log=lambda m: None)
            assert n >= 1 and "Plaatsmaken" in asked[0]
            assert sheet.describe_orgs(con, log=lambda m: None) == 0 or len(asked) > n   # nothing twice
            p2 = sheet.plan(con, TODAY)
            assert any(row[2] == "Kunstenaarsplatform in Arnhem." for row in p2["tabs"][1]["values"])
        finally:
            config.provider, ai.chat = old_p, old_chat

        # the Apps Script, against a fake Google Sheet (when Node is here)
        if shutil.which("node"):
            sheet.write_json(con, out, TODAY)
            mock = (ROOT / "tests" / "apps_script_mock.js").read_text()
            r = subprocess.run(["node", "-e", mock, str(out), str(ROOT / "apps_script" / "OpenCallsSheet.gs")],
                               capture_output=True, text=True)
            assert r.returncode == 0 and r.stdout.startswith("ok"), r.stdout + r.stderr
    print("all sheet tests passed")


if __name__ == "__main__":
    main()
