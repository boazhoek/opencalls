"""Who can apply, as rules for the "Voor mij" tab."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import rules, sheet  # noqa: E402


def main():
    seed = json.loads(rules.SEED.read_text(encoding="utf-8"))
    link = next(k for k, v in seed.items() if v["residence"].startswith("Amsterdam, "))
    assert "Haarlemmermeer" in rules.of({"link": link})["residence"]
    read = json.dumps({"residence": "Haarlem", "orgs_only": True, "years_min": 0, "max_age": "35", "note": " x  y "})
    got = rules.of({"link": link, "rules": read})
    assert got["residence"] == "Haarlem" and got["orgs_only"] and got["years_min"] is None and got["max_age"] is None
    assert got["note"] == "x y", "the page wins over the first list"
    assert rules.of({"link": "https://new.nl"})["residence"] == "?", "unknown stays unknown"
    assert rules.of({"link": "https://new.nl", "residence": "Ede", "max_age": 30})["max_age"] == 30
    nl = sheet.mij_formulas(5, ";")
    assert '"|";TRUE' in nl[20] and "(^|, )" in nl[20], "commas inside quotes stay"
    assert nl[0] == '=IF(U5<>"";"Nee";IF(V5<>"";"Uitzoeken";"Ja"))'
    print("all rules tests passed")


if __name__ == "__main__":
    main()
