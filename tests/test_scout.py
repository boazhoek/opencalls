"""Suggested new sources."""
import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import db, inbox, scout  # noqa: E402


def main():
    with tempfile.TemporaryDirectory() as d:
        con = db.connect(str(Path(d) / "t.sqlite"))
        con.execute("INSERT INTO sources (name,url,active) VALUES ('Known','https://www.known.nl/nieuws',1)")
        for k, title, link, review, reason in [
                ("a", "Open call Zomerexpo", "https://www.kunstpand.nl/open-call", "New", None),
                ("b", "Residentie 2027", "https://kunstpand.nl/residentie", "Approved", None),
                ("c", "Workshop", "https://workshops.nl/x", "Rejected", "event or workshop"),
                ("d", "Known call", "https://known.nl/call", "Approved", None),
                ("e", "Form", "https://docs.google.com/forms/x", "New", None)]:
            con.execute("INSERT INTO calls (key,title,link,review,reject_reason,found_via) VALUES (?,?,?,?,?,?)",
                        (k, title, link, review, reason, "newsletter: CBK"))
        inbox._table(con)
        con.execute("INSERT INTO inbox (msgid,sender_name,subject,hosts) VALUES ('m','CBK','Nieuws',?)",
                    (json.dumps(["galerie-x.nl", "instagram.com", "kunstpand.nl"]),))
        s = scout.suggestions(con)
        hosts = [x["host"] for x in s]
        assert hosts[0] == "kunstpand.nl" and s[0]["count"] == 3, s
        assert "galerie-x.nl" in hosts
        assert not {"known.nl", "workshops.nl", "docs.google.com", "instagram.com"} & set(hosts), hosts
        scout.dismiss(con, "galerie-x.nl", "2026-12-19")
        assert "galerie-x.nl" not in [x["host"] for x in scout.suggestions(con)]
    print("all scout tests passed")


if __name__ == "__main__":
    main()
