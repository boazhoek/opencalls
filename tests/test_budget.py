"""The monthly limit: reading stops when this month's AI cost reaches it."""
import sys, tempfile
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import budget, config, db, runner  # noqa: E402


def main():
    old_model, old_limit = config.OLLAMA_MODEL, config.MONTHLY_BUDGET_EUR
    config.OLLAMA_MODEL, config.MONTHLY_BUDGET_EUR = "anthropic:claude-haiku-5-5", 10.0
    try:
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / "t.sqlite")
            con = db.connect(path)
            today = date(2026, 12, 19)
            con.execute("INSERT INTO runs (source, started, cost_usd) VALUES ('old', '2026-11-30T10:00:00', 50)")
            con.execute("INSERT INTO runs (source, started, cost_usd) VALUES ('a', '2026-12-02T10:00:00', 6.5)")
            con.commit()
            assert budget.spent(con, today) == 6.5, "only this month counts"
            assert not budget.reached(con, today)
            con.execute("INSERT INTO runs (source, started, cost_usd) VALUES ('b', '2026-12-18T10:00:00', 3.6)")
            con.commit()
            assert budget.reached(con, today) and budget.status(con, today)["share"] > 1
            # the run stops before the first source
            con.execute("INSERT INTO sources (name,url,active) VALUES ('Site','https://example.org',1)")
            con.commit(); con.close()
            lines = []
            orig = runner.date
            class D(date):
                @classmethod
                def today(cls): return today
            runner.date = D
            try:
                out = runner.run_all(path, None, log=lines.append)
            finally:
                runner.date = orig
            assert out == [] and any("Monthly limit reached" in l for l in lines), lines
            # a local model costs nothing: no limit
            config.OLLAMA_MODEL = "gemma3:4b"
            con = db.connect(path)
            assert not budget.reached(con, today)
            config.MONTHLY_BUDGET_EUR = 0
            config.OLLAMA_MODEL = "anthropic:claude-haiku-5-5"
            assert not budget.reached(con, today), "0 means no limit"
    finally:
        config.OLLAMA_MODEL, config.MONTHLY_BUDGET_EUR = old_model, old_limit
    print("all budget tests passed")


if __name__ == "__main__":
    main()


def test_settings_api():
    import tempfile
    from fastapi.testclient import TestClient
    from admin import server
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        path = str(Path(d) / "t.sqlite")
        con = db.connect(path)
        con.execute("INSERT INTO runs (source, started, cost_usd) VALUES ('CODA', datetime('now'), 0.42)")
        con.commit(); con.close()
        server.configure(db_path=path, sources_csv="")
        old_dir, old_limit = config.DATA_DIR, config.MONTHLY_BUDGET_EUR
        config.DATA_DIR = Path(d)
        try:
            c = TestClient(server.app, headers={"X-Admin-Request": "1"})
            s = c.get("/api/settings").json()
            assert s["budget"]["spent"] == 0.42 and s["by_source"][0]["source"] == "CODA" and s["by_day"]
            r = c.post("/api/settings", json={"monthly_budget_eur": 15}).json()
            assert r["monthly_budget_eur"] == 15 and r["github"] is None, r     # not online: nothing to pass on
            assert "MONTHLY_BUDGET_EUR=15" in (Path(d) / "settings.env").read_text()
            assert c.get("/api/settings").json()["budget"]["limit"] == 15
            assert c.post("/api/settings", json={"monthly_budget_eur": -1}).status_code == 400
            assert c.get("/admin").headers["cache-control"] == "no-cache"
        finally:
            config.DATA_DIR, config.MONTHLY_BUDGET_EUR = old_dir, old_limit
    print("ok  settings page: meter, limit saved")


if __name__ == "__main__":
    test_settings_api()
