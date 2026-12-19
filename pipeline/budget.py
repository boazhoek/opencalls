"""The monthly limit on what reading costs. Runs store their cost in US
dollars; the limit is in euros and counted as if one dollar were one euro,
which keeps a margin of a few percent. When the month's total reaches the
limit, the program stops asking the AI until the 1st of the next month."""
from __future__ import annotations

from datetime import date

from . import config


def month_start(today: date | None = None) -> str:
    return (today or date.today()).replace(day=1).isoformat()


def spent(con, today: date | None = None) -> float:
    """Dollars spent on the AI this calendar month (all runs, every computer)."""
    return con.execute("SELECT coalesce(sum(cost_usd), 0) FROM runs WHERE started >= ?",
                       (month_start(today),)).fetchone()[0]


def limit() -> float:
    return float(config.MONTHLY_BUDGET_EUR)


def left(con, today: date | None = None) -> float:
    return limit() - spent(con, today)


def reached(con, today: date | None = None) -> bool:
    return config.provider()[0] != "ollama" and limit() > 0 and left(con, today) <= 0


def status(con, today: date | None = None) -> dict:
    s = spent(con, today)
    return {"spent": round(s, 2), "limit": limit(), "share": round(s / limit(), 3) if limit() else 0,
            "reached": reached(con, today)}
