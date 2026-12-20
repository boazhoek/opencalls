"""Step 6: check what the AI said before anything is stored."""
from __future__ import annotations

import re
import urllib.parse
from datetime import date

from . import config, dates


def safe_date(value) -> date | None:
    try:
        d = date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None
    return d if 2000 <= d.year <= 2100 else None


def dedupe_key(title: str, organizer: str) -> str:
    """Same call found twice (other wording order, case, punctuation,
    'open call:' prefix) gets the same key."""
    words = re.sub(r"[^a-z0-9]+", " ", f"{title} {organizer}".lower()).split()
    stop = {"open", "call", "oproep", "de", "het", "een", "the", "a", "for", "voor"}
    return " ".join(sorted(set(w for w in words if w not in stop)))


ROLLING = re.compile(r"doorlopend|altijd (aan te vragen|open)|op elk moment|het hele jaar|"
                     r"gehele jaar|year[- ]round|rolling|ongoing|any ?time|geen deadline|no deadline|"
                     r"continu", re.I)
RECURRING = re.compile(r"jaarlijks|elk jaar|ieder jaar|tweejaarlijks|twee keer per jaar|"
                       r"\bronde[sn]?\b|aanvraagronde|annual|yearly|every (year|two years)|"
                       r"biennial|next (round|edition)|volgende (ronde|editie)|"
                       r"\b\w+ (rounds|rondes) (a|per) (year|jaar)", re.I)


def timing_of(ai_value, deadline, deadline_text: str, evidence: str, title: str) -> str:
    """deadline (a round that closes on a date), rolling (apply any time),
    recurring (comes back in rounds) or '' (not clear: check)."""
    words = " ".join([deadline_text or "", evidence or "", title or ""])
    if ROLLING.search(words):
        return "rolling"
    if RECURRING.search(words) or ai_value == "recurring":
        return "recurring" if not deadline else "deadline"
    if deadline:
        return "deadline"
    if ai_value == "rolling":
        return "rolling"
    return ""


def series_key(title: str, organizer: str) -> str:
    """The same call in other years (CODA Paper Art 2025, 2027): its rounds."""
    t = re.sub(r"\b(19|20)\d\d(\s*[-/–]\s*(19|20)?\d\d)?\b", " ", title or "")
    t = re.sub(r"\b(editie|edition|ronde|round)\s*\d+\b", " ", t, flags=re.I)
    return dedupe_key(t, organizer)


def _int(v):
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if 0 <= n <= 120 else None


def _list(v, allowed) -> str:
    vals = v if isinstance(v, list) else [v] if isinstance(v, str) else []
    return ", ".join(x for x in dict.fromkeys(vals) if x in allowed)


def domain(url: str) -> str:
    return urllib.parse.urlsplit(url).netloc.removeprefix("www.")


def _squash(text: str) -> str:
    return re.sub(r"\W+", " ", text.replace("**", "")).lower().strip()


# What an opportunity says, and what an event says. Dutch and English.
VISIT = re.compile(r"tentoonstelling|expositie|exhibition|opening|vernissage|finissage|"
                   r"agenda|lezing|talk|festival|voorstelling|performance|screening|"
                   r"open atelier|open studio|vacature|vacancy|atelier|werkruimte", re.I)
STRONG = re.compile(r"open ?call|oproep|subsidie|regeling|bijdrage|beurs\b|fonds|residen(tie|cy|ce)|"
                    r"honorarium|vergoeding|budget|prijsvraag|award|prize|competitie|wedstrijd|"
                    r"inzend|insturen|indienen|aanvra|apply|application|submit|proposal|voorstel|"
                    r"commission|opdracht|selectie|selected|jury|pitch|talentontwikkeling|stipendium|"
                    r"werkbijdrage|financier|tentoonstellingsruimte|exhibition opportunity", re.I)
WEAK = re.compile(r"aanmeld|meld je aan|inschrij|schrijf je in|deadline|sluitingsdatum|uiterlijk|"
                  r"register|sign up|voorronde", re.I)
EVENT = re.compile(r"workshop|lezing|lecture|rondleiding|tour\b|cursus|course|kinderfeest|open dag|"
                   r"open day|voorlichting|kennissessie|leernetwerk|netwerk|contactdag|excursie|"
                   r"speurtocht|maakmiddag|nieuwsbrief|newsletter|concert|voorstelling|bezoek|"
                   r"demonstratie|schenking|studiekeuze|leesgroep|reading group|meet ?up|borrel|"
                   r"opening\b|festival programma|activiteit|educatie|zomervakantie|huisregels|"
                   r"privacy|cookies|ticket", re.I)


def page_may_have_calls(text: str) -> bool:
    """Cheap test before the AI reads a page: no call words, no AI."""
    return bool(STRONG.search(text) or re.search(r"deadline|sluitingsdatum|voorronde", text, re.I))


def page_worth_reading(text: str) -> bool:
    """Calls, or something to visit, work or a studio: then the AI reads it."""
    return page_may_have_calls(text) or bool(VISIT.search(text))


def not_an_opportunity(call: dict, page_text: str | None) -> str:
    """Why this suggestion is an event or a guess rather than something
    an artist can apply to. Empty string when it looks real."""
    title = str(call.get("title") or "")
    evidence = str(call.get("evidence") or "").replace("**", "")
    if not evidence.strip():
        return "no sentence from the page backs it up"
    if page_text and _squash(evidence)[:80] not in _squash(page_text):
        return "the AI's quote is not on the page"
    said = " ".join([title, evidence, str(call.get("who_can_apply") or ""),
                     str(call.get("pays_artist") or ""), str(call.get("deadline_text") or "")])
    strong = STRONG.search(said)
    if EVENT.search(title + " " + evidence) and not strong:
        return "an event, workshop or visit, not a call"
    if not strong and not WEAK.search(said):
        return "nothing to apply to"
    return ""


def check(call: dict, source: dict, url: str, today: date | None = None,
          page_text: str | None = None, trust: bool = False) -> dict | None:
    """A clean row for the database, or None when it is not usable.
    With page_text, the deadline is checked against the page itself.
    trust: you added it yourself, so the event filter does not apply."""
    today = today or date.today()
    title = (call.get("title") or "").strip()
    if len(title) < 4:
        return None
    if not trust and not_an_opportunity(call, page_text):
        return None
    organizer = (call.get("organizer") or source["name"]).strip()
    deadline = safe_date(call.get("deadline"))
    try:
        conf = max(0.0, min(1.0, float(call.get("confidence"))))
    except (TypeError, ValueError):
        conf = None

    def s(k):
        v = call.get(k)
        v = str(v).strip() if v not in (None, "null") else ""
        return v.replace("**", "").replace("__", "")        # markdown bold from Crawl4AI

    notes = []
    evidence, deadline_text = s("evidence"), s("deadline_text")
    if page_text and deadline_text and _squash(deadline_text) not in _squash(page_text):
        # small models sometimes copy example words instead of the page's own
        notes.append(f"AI's deadline words ({deadline_text[:40]}) are not on the page")
        deadline_text = ""
    if deadline is None and evidence:
        full, _ = dates.find(evidence)
        if len(full) == 1:                        # the date is right there in the sentence
            deadline = next(iter(full))
            notes.append("deadline read from the evidence sentence")
    if deadline is None:
        status = "Check"
        if call.get("deadline") not in (None, "", "null"):
            notes.append(f"AI gave an unreadable date: {call.get('deadline')}")
        # no full date, but every year it mentions is past: an old edition
        years = {int(y) for y in re.findall(r"\b(20\d\d)\b", " ".join(
            [deadline_text, evidence, str(call.get("deadline") or ""), title]))}
        if years and max(years) < today.year:
            status = "Closed"
            notes.append(f"old: only mentions {max(years)}")
    elif deadline < today:
        status = "Closed"
        if (today - deadline).days > config.OLD_AFTER_DAYS:
            notes.append("old page: deadline over a year ago")
    else:
        status = "Open"

    # Is the deadline really on the page? (guards against invented dates)
    if deadline and page_text:
        found = dates.on_page(deadline, page_text)
        if found == "missing":
            status = "Check"
            notes.append(f"deadline {deadline.isoformat()} is not on the page: check")
        elif found == "no_year":
            notes.append(f"page gives day and month without a year; "
                         f"AI assumed {deadline.year}")

    if conf is not None and conf < config.LOW_CONFIDENCE:
        notes.append(f"low AI confidence ({conf:.0%})")

    return {
        "key": dedupe_key(title, organizer),
        "title": title, "organizer": organizer, "type": s("type"),
        "deadline": deadline.isoformat() if deadline else "",
        "deadline_text": deadline_text,
        "who_can_apply": s("who_can_apply"), "pays_artist": s("pays_artist"),
        "entry_fee": s("entry_fee"), "place": s("place") or source.get("place", ""),
        "link": url, "found_via": domain(url), "evidence": evidence[:300],
        "confidence": conf, "status": status, "notes": " · ".join(notes),
        # who it is for: only what the page says, so the site can sort by fit
        "applicant": s("applicant") if s("applicant") in ("individual", "collective",
                                                          "organisation", "any") else "",
        "years_min": _int(call.get("years_min")), "years_max": _int(call.get("years_max")),
        "max_age": _int(call.get("max_age")),
        "students_ok": None if call.get("students_ok") is None else int(bool(call["students_ok"])),
        "residence": s("residence"),
        "fields": _list(call.get("fields"), ai_fields()),
        "offers": _list(call.get("offers"), ai_offers()),
        "series": series_key(title, organizer),
        "timing": timing_of(s("timing"), deadline, deadline_text, evidence, title),
        "summary": s("summary")[:240],
    }


def ai_fields():
    from .ai import FIELDS
    return FIELDS


def ai_offers():
    from .ai import OFFERS
    return OFFERS


ITEM_KINDS = ("exhibition", "event", "paid_work", "studio_space", "news", "result")


def check_item(item: dict, source: dict, url: str, today: date | None = None,
               page_text: str | None = None) -> dict | None:
    """A clean row for the items table (everything but opportunities), or
    None. Same honesty rules: the quote must be on the page, dates must be
    real, and what is over is dropped."""
    today = today or date.today()
    kind = item.get("kind")
    title = (item.get("title") or "").strip()
    if kind not in ITEM_KINDS or len(title) < 4:
        return None

    def s(k):
        v = item.get(k)
        return str(v).strip().replace("**", "") if v not in (None, "null") else ""
    evidence = s("evidence")
    if not evidence:
        return None
    if page_text and _squash(evidence)[:80] not in _squash(page_text):
        return None
    starts, ends = safe_date(item.get("starts")), safe_date(item.get("ends"))
    if starts and ends and ends < starts:
        starts, ends = ends, starts
    if kind in ("exhibition", "event"):
        if not (starts or ends or s("time_text")):
            return None                       # something to visit needs a when
        last = ends or starts
        if last and last < today:
            return None                       # over
        notes = []
        if page_text and starts and dates.on_page(starts, page_text) == "missing":
            notes.append(f"start {starts.isoformat()} is not on the page: check")
    else:
        notes = []
        years = {int(y) for y in re.findall(r"\b(20\d\d)\b", title + " " + evidence)}
        if years and max(years) < today.year:
            return None                       # old news
    organizer = (s("organizer") or source["name"]).strip()
    return {
        "key": kind + ": " + dedupe_key(title, organizer),
        "kind": kind, "title": title, "organizer": organizer,
        "venue": s("venue"), "place": s("place") or source.get("place", ""),
        "starts": starts.isoformat() if starts else "",
        "ends": ends.isoformat() if ends else (starts.isoformat() if starts and kind == "event" else ""),
        "time_text": s("time_text"), "summary": s("summary")[:240],
        "link": url, "found_via": domain(url), "evidence": evidence[:300],
        "notes": " · ".join(notes),
    }
