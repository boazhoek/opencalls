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
