"""Steps 2 and 5: the AI judges which pages matter, then fills in a fixed form.

The AI is Ollama on your own computer, or an online service (Anthropic or
Mistral), chosen with AI_MODEL in pipeline/config.py or data/settings.env.
Every answer comes back in the shape of a JSON schema."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

from . import config

CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "relevant": {"type": "array", "items": {"type": "integer"},
                     "description": "every page worth opening: all but the clearly irrelevant ones"},
        "likely": {"type": "array", "items": {"type": "integer"},
                   "description": "of those, the ones probably about something an artist can apply to"},
    },
    "required": ["relevant"],
}

CALL_FIELDS = {
    "title": {"type": "string"},
    "organizer": {"type": ["string", "null"]},
    "type": {"type": "string",
             "enum": ["open call", "grant", "residency", "prize",
                      "commission", "programme", "other"]},
    "deadline": {"type": ["string", "null"],
                 "description": "YYYY-MM-DD, or null if no full date is given"},
    "deadline_text": {"type": ["string", "null"]},
    "who_can_apply": {"type": ["string", "null"]},
    "pays_artist": {"type": ["string", "null"]},
    "entry_fee": {"type": ["string", "null"]},
    "place": {"type": ["string", "null"]},
    "evidence": {"type": ["string", "null"]},
    "confidence": {"type": "number"},
}
# One read of a page lists everything on it, each with a kind. Opportunities
# (kind "opportunity") carry CALL_FIELDS and who they are for; the rest carry
# dates and a short summary, for the second site and for later.
KINDS = ["opportunity", "exhibition", "event", "paid_work", "studio_space", "news", "result"]
FIELDS = ["visual arts", "design", "music", "film", "performing arts", "writing", "all"]
OFFERS = ["money", "exhibition", "residency", "commission", "studio", "training", "other"]
ITEM_FIELDS = {
    "kind": {"type": "string", "enum": KINDS},
    **CALL_FIELDS,
    "type": {"type": ["string", "null"],
             "enum": ["open call", "grant", "residency", "prize", "commission",
                      "programme", "other", None]},
    "timing": {"type": ["string", "null"], "enum": ["deadline", "rolling", "recurring", None],
               "description": "deadline: this round closes on a date; rolling: apply any time "
                              "(doorlopend); recurring: comes back every year or in rounds"},
    "applicant": {"type": ["string", "null"],
                  "enum": ["individual", "collective", "organisation", "any", None]},
    "years_min": {"type": ["integer", "null"],
                  "description": "at least this many years since graduating"},
    "years_max": {"type": ["integer", "null"],
                  "description": "at most this many years since graduating"},
    "max_age": {"type": ["integer", "null"]},
    "students_ok": {"type": ["boolean", "null"]},
    "residence": {"type": ["string", "null"],
                  "description": "where applicants must live or work: a town, a province, "
                                 "Netherlands, or anywhere"},
    "fields": {"type": "array", "items": {"type": "string", "enum": FIELDS}},
    "offers": {"type": "array", "items": {"type": "string", "enum": OFFERS}},
    "venue": {"type": ["string", "null"]},
    "starts": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
    "ends": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
    "time_text": {"type": ["string", "null"]},
    "summary": {"type": ["string", "null"], "description": "one sentence in Dutch, own words, max 20 words: "
                                                         "what it is and what you get"},
    "link": {"type": ["string", "null"],
             "description": "newsletters only: the web address from the email's link list where "
                            "this item is described or applied for; null on web pages"},
}
READ_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object", "properties": ITEM_FIELDS,
        "required": ["kind", "title", "evidence", "confidence"]}}},
    "required": ["items"],
}

EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {"calls": {"type": "array", "items": {
        "type": "object", "properties": CALL_FIELDS,
        "required": ["title", "type", "deadline", "confidence"]}}},
    "required": ["calls"],
}

CLASSIFY_PROMPT = """Below is a numbered list of web pages from a Dutch cultural
organisation: address and (if known) title. Reading a page is cheap; missing
an open call is expensive. So:

"relevant": every page that COULD hold one of these, which is nearly all of
them. Leave out only what is clearly something else: tickets, shop,
privacy, cookies, contact, login, venue hire, staff bios, press kits,
archives of years that are past.
- something an artist or maker can APPLY to: an open call, oproep, grant,
  subsidie, regeling, stipend, residency, prize, commission, pitch, or a
  page that lists such opportunities ("voor makers", "open calls");
- a current or coming exhibition, opening, festival, talk or other public
  event, or an agenda page that lists them;
- paid work for artists or art workers (vacatures, opdrachten), or studio
  or workspace that becomes available (atelier, werkruimte);
- news pages and news overviews: calls are often announced as news.

"likely": of the relevant ones, those probably about something to APPLY to.
These are read first.
When in doubt, put it in "relevant".
Answer with the numbers only, as JSON: {{"relevant": [..], "likely": [..]}}

{items}"""

EXTRACT_PROMPT = """Read this page from a Dutch cultural organisation and list
every opportunity an artist can apply for on it (open call, grant, residency,
prize, commission, programme). Today is {today}.

Rules:
- Only things someone can apply for, with a way to apply (a form, an
  email address, a deadline). A page that only announces winners, an
  exhibition, an event, a lecture, a reading group or a workshop that you
  simply attend gives "calls": [].
- Only what is open now or coming: an edition whose year is past is none.
- deadline: the last day to apply as YYYY-MM-DD. Never guess: if the page
  gives no full date (no year, "end of March", "rolling"), use null and put
  the words in deadline_text.
- evidence: the sentence the deadline comes from, max 200 characters.
- Keep answers short, in the page's own language.
- confidence: 0 to 1, how sure you are this is a real call with the right
  deadline.

Page address: {url}
Page title: {title}
Page text:
{text}"""


READ_PROMPT = """Read this page (or newsletter) from a Dutch cultural
organisation and list every item on it that belongs to one of these kinds.
Today is {today}.

Kinds:
- opportunity: something an artist can APPLY to with a way to apply (form,
  email, deadline): open call, grant, residency, prize, commission, programme.
  A workshop, course, talk or reading group that you simply sign up for to
  attend is an event, not an opportunity.
  Dutch pages often say it like this: "open call", "oproep", "we zoeken
  kunstenaars / makers", "inzenden, aanmelden of solliciteren kan tot / vóór /
  uiterlijk", "sluitingsdatum", "aanvragen", "indienen", "regeling",
  "werkbijdrage", "stipendium", "residentie", "prijsvraag", "pitch",
  "stuur je portfolio / voorstel / plan".
  NOT an opportunity: signing up to attend something ("meld je aan voor de
  rondleiding / workshop"), a newsletter sign-up, a call to visitors to
  vote, a round that is over ("de selectie is bekend", "de winnaars zijn"),
  a job for office staff with no art in it. A page can hold several
  opportunities: list each one.
- exhibition: a show people can visit, with its dates.
- event: an opening, talk, performance, screening, festival, open studio,
  workshop or other public moment, with its date.
- paid_work: a paid job or assignment for artists or art workers.
- studio_space: a studio or workspace for artists that becomes available.
- news: other news that matters to artists (a fund's new policy, a closure).
- result: who was selected or awarded.

Rules:
- Only what is current or coming. Leave out anything whose dates or year
  are past, and anything the page only mentions in passing.
- Dates as YYYY-MM-DD. Never guess: with no full date (no year, "end of
  March", "rolling"), use null and put the words in deadline_text or time_text.
- opportunity: deadline is the last day to apply. timing: "deadline" when this
  round closes on a date, "rolling" when you can apply any time (doorlopend,
  het hele jaar), "recurring" when it comes back in yearly or regular rounds
  (also when this year's round is over: then say when it returns in
  deadline_text, as the page says). Fill who it is for only
  from what the page says (applicant, years since graduating, age, students,
  where applicants must live or work, fields, what it offers); leave the
  rest null or empty.
- exhibition and event: starts and ends (one day: both the same), venue,
  and place (the town).
- evidence: one sentence copied exactly from the page that shows the item
  is real (for an opportunity: the deadline sentence), max 200 characters.
- summary: one short sentence in your own words, in the page's language.
- confidence: 0 to 1.
- If nothing fits, give "items": [].

{lessons}Page address: {url}
Page title: {title}
Page text:
{text}"""

# Tokens used since the last take_usage(): the runner stores them per run,
# with the cost, so you can see what the online service really costs.
USAGE = {"calls": 0, "tokens_in": 0, "tokens_out": 0}


def take_usage() -> dict:
    u = dict(USAGE)
    USAGE.update(calls=0, tokens_in=0, tokens_out=0)
    return u


def _count(tokens_in, tokens_out):
    USAGE["calls"] += 1
    USAGE["tokens_in"] += int(tokens_in or 0)
    USAGE["tokens_out"] += int(tokens_out or 0)


class AIError(RuntimeError):
    """The online service refused (wrong key, no credit, unknown model)."""


def chat(prompt: str, schema: dict) -> dict:
    kind, model = config.provider()
    if kind == "anthropic":
        return _anthropic(prompt, schema, model)
    if kind == "mistral":
        return _mistral(prompt, schema, model)
    return _ollama(prompt, schema, model)


def _post(url: str, body: dict, headers: dict) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                 headers={"content-type": "application/json", **headers},
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=config.AI_TIMEOUT_SECONDS) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:300]
        hint = {401: "the API key is wrong or missing", 402: "no credit left",
                403: "the API key may not use this model", 404: "unknown model name",
                429: "too many requests or no credit left"}.get(e.code, "")
        raise AIError(f"{urllib.parse.urlsplit(url).netloc} answered {e.code}"
                      + (f" ({hint})" if hint else "") + f": {detail}") from None


def _key(kind: str) -> str:
    key = config.api_key(kind)
    if not key:
        raise AIError(f"No API key: put {config.ONLINE[kind]}=... in data/settings.env")
    return key


def _parse(text: str) -> dict:
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        m = re.search(r"\{.*\}", text or "", re.S)       # JSON inside other text
        try:
            return json.loads(m.group(0)) if m else {}
        except json.JSONDecodeError:
            return {}


def _anthropic(prompt: str, schema: dict, model: str) -> dict:
    # A tool whose input is the schema: the answer always has that shape.
    data = _post(config.ANTHROPIC_URL, {
        # no temperature: the newest Claude models refuse it ("deprecated");
        # the forced tool answer below keeps the output steady anyway
        "model": model, "max_tokens": 4096,
        "messages": [{"role": "user", "content": prompt}],
        "tools": [{"name": "answer", "description": "Give the answer in this shape.",
                   "input_schema": schema}],
        "tool_choice": {"type": "tool", "name": "answer"},
    }, {"x-api-key": _key("anthropic"), "anthropic-version": "2023-06-01"})
    u = data.get("usage") or {}
    _count((u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0)
           + (u.get("cache_creation_input_tokens") or 0), u.get("output_tokens"))
    for block in data.get("content", []):
        if block.get("type") == "tool_use":
            return block.get("input") or {}
    return {}


def _mistral(prompt: str, schema: dict, model: str) -> dict:
    data = _post(config.MISTRAL_URL, {
        "model": model, "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "user", "content": prompt + "\n\nAnswer with JSON only, "
                      "in exactly this shape (JSON schema):\n" + json.dumps(schema)}],
    }, {"authorization": f"Bearer {_key('mistral')}"})
    u = data.get("usage") or {}
    _count(u.get("prompt_tokens"), u.get("completion_tokens"))
    try:
        return _parse(data["choices"][0]["message"]["content"])
    except (KeyError, IndexError):
        return {}


def _ollama(prompt: str, schema: dict, model: str) -> dict:
    body = {"model": model, "stream": False, "format": schema,
            # num_ctx: room for a whole page (Ollama's default of 4096 tokens
            # silently cuts the start of the text); num_predict: a small model
            # sometimes keeps writing, so the answer has a ceiling
            "options": {"temperature": 0, "num_ctx": config.OLLAMA_CONTEXT,
                        "num_predict": config.MAX_ANSWER_TOKENS},
            "messages": [{"role": "user", "content": prompt}]}
    req = urllib.request.Request(config.OLLAMA_URL,
                                 data=json.dumps(body).encode("utf-8"),
                                 headers={"content-type": "application/json"},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=config.AI_TIMEOUT_SECONDS) as r:
        data = json.loads(r.read())
    _count(data.get("prompt_eval_count"), data.get("eval_count"))
    content = data["message"]["content"]
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        return {}


def classify_tiers(candidates: list[tuple[str, str | None]]) -> dict[str, int]:
    """{url: 2 likely a call, 1 worth opening} for the pages worth opening;
    the clearly irrelevant ones are left out. Asked in batches."""
    keep: dict[str, int] = {}
    for i in range(0, len(candidates), config.CLASSIFY_BATCH):
        batch = candidates[i:i + config.CLASSIFY_BATCH]
        items = "\n".join(f"{n}. {url}" + (f"  |  {title}" if title else "")
                          for n, (url, title) in enumerate(batch, 1))
        answer = chat(CLASSIFY_PROMPT.format(items=items), CLASSIFY_SCHEMA)
        likely = {n for n in answer.get("likely") or [] if isinstance(n, int)}
        for n in set(answer.get("relevant") or []) | likely:
            if isinstance(n, int) and 1 <= n <= len(batch):
                keep[batch[n - 1][0]] = 2 if n in likely else 1
    return keep


def classify(candidates: list[tuple[str, str | None]]) -> set[str]:
    """Which of these (url, title) are worth opening."""
    return set(classify_tiers(candidates))


def extract(url: str, title: str, text: str, today: date | None = None) -> list[dict]:
    today = today or date.today()
    answer = chat(EXTRACT_PROMPT.format(today=today.isoformat(), url=url,
                                        title=title,
                                        text=text[:config.ONLINE_MAX_TEXT_CHARS
                                                  if config.provider()[0] != "ollama"
                                                  else config.MAX_TEXT_CHARS]),
                  EXTRACT_SCHEMA)
    calls = answer.get("calls", []) if isinstance(answer, dict) else []
    return [c for c in calls if isinstance(c, dict) and c.get("title")]


def read_page(url: str, title: str, text: str, today: date | None = None,
              lessons: str = "") -> list[dict]:
    """Everything on a page, each item with its kind. An answer in the old
    shape ({"calls": [...]}) counts as opportunities."""
    today = today or date.today()
    limit = (config.ONLINE_MAX_TEXT_CHARS if config.provider()[0] != "ollama"
             else config.MAX_TEXT_CHARS)
    answer = chat(READ_PROMPT.format(today=today.isoformat(), url=url, title=title,
                                     text=text[:limit],
                                     lessons=(lessons + "\n") if lessons else ""), READ_SCHEMA)
    if not isinstance(answer, dict):
        return []
    items = answer.get("items")
    if not isinstance(items, list):
        items = [{**c, "kind": "opportunity"} for c in answer.get("calls", [])
                 if isinstance(c, dict)]
    out = []
    for it in items:
        if isinstance(it, dict) and it.get("title"):
            it.setdefault("kind", "opportunity")
            if it["kind"] not in KINDS:
                continue
            out.append(it)
    return out
