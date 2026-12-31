"""Who can apply, as plain rules a sheet can compare: where you must live or
work, organisations only, years of practice, age, alumni of one school.

Read by Claude Haiku in the same visit as the call's details (pipeline/details.py)
and kept in calls.rules, for the private "Voor mij" tab of the Google Sheet only;
the public site does not use them. rules_seed.json holds the rules of the first
calls, made on 31 Dec 2026 from the "who can apply" texts."""
from __future__ import annotations

import json
from pathlib import Path

SEED = Path(__file__).with_name("rules_seed.json")
SCHEMA = {
    "type": "object",
    "properties": {
        "residence": {"type": "string", "description":
                      "Dutch names of every town or province where applicants MUST live or work, comma separated. "
                      "'Nederland' when only the country counts. Empty when anyone may apply from anywhere. "
                      "'?' when the page is unclear. A preference is not a must: put that in note."},
        "orgs_only": {"type": "boolean", "description": "only foundations, associations or institutions"},
        "years_min": {"type": ["integer", "null"], "description": "years of professional practice, at least"},
        "years_max": {"type": ["integer", "null"], "description": "years since starting or graduating, at most"},
        "max_age": {"type": ["integer", "null"]},
        "alumni_of": {"type": "string", "description": "only for alumni of these schools, else empty"},
        "only_for": {"type": "string", "description": "Dutch, 2 to 6 words: filled only when the page is NOT open to individual "
                     "visual artists, saying who it is for instead (zakelijk leiders, natuurprojecten). Else empty."},
        "note": {"type": "string", "description": "one other condition that rules people out, in Dutch, at most 12 words"},
    },
    "required": ["residence", "orgs_only", "years_min", "years_max", "max_age", "alumni_of", "only_for", "note"],
}


def _int(v, top: int):
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 < v <= top else None


def tidy(raw) -> dict:
    if not isinstance(raw, dict):
        return {}
    s = lambda k, n: " ".join(str(raw.get(k) or "").split())[:n]
    home = s("residence", 250)
    if home.lower() in ("netherlands", "the netherlands", "nl", "heel nederland", "landelijk"):
        home = "Nederland"
    return {"residence": home, "orgs_only": raw.get("orgs_only") is True,
            "years_min": _int(raw.get("years_min"), 60), "years_max": _int(raw.get("years_max"), 60),
            "max_age": _int(raw.get("max_age"), 99), "alumni_of": s("alumni_of", 80), "note": s("note", 120), "only_for": s("only_for", 60)}


_seed: dict | None = None


def of(r: dict) -> dict:
    """The rules of one call: read from its page, else the first list, else
    what the older fields say. Unknown stays unknown ('?'), never a guess."""
    global _seed
    try:
        got = json.loads(r.get("rules") or "null")
    except ValueError:
        got = None
    if got:
        return tidy(got)
    if _seed is None:
        _seed = json.loads(SEED.read_text(encoding="utf-8")) if SEED.exists() else {}
    if r.get("link") in _seed:
        return tidy(_seed[r["link"]])
    return tidy({"residence": r.get("residence") or "?", "orgs_only": r.get("applicant") == "organisation",
                 "years_min": r.get("years_min"), "years_max": r.get("years_max"), "max_age": r.get("max_age")})
