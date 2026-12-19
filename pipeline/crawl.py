"""Steps 4 and 5 with Crawl4AI: clean the page and let Ollama fill in the
fields, split into chunks so long pages fit a small local model.

Our own fetcher still does step 3 (robots.txt, pauses, "has it changed?"),
so Crawl4AI works on HTML we already have and does not fetch it again.
For JavaScript sites (js=yes) Crawl4AI opens the page in its browser.
"""
from __future__ import annotations

import asyncio
import json
import os
import urllib.parse
from datetime import date

from . import ai, config

os.environ.setdefault("CRAWL4AI_NO_CLOUD_NOTICE", "1")

INSTRUCTION = """This page comes from a Dutch cultural organisation.
Address: {url}
Title: {title}
Today is {today}.

List every opportunity an artist can apply for on this page (open call,
grant, residency, prize, commission, programme), one JSON object each.
- Only things someone can apply for, with a way to apply. Winners,
  exhibitions, events, lectures, reading groups and workshops that you
  simply attend: none. An edition whose year is past: none.
- deadline: last day to apply as YYYY-MM-DD, taken from this page. If the
  page gives no date with day, month and year, use null.
- deadline_text: the words this page itself uses for the deadline, copied
  exactly. Never write words that are not on this page.
- evidence: the sentence the deadline comes from, max 200 characters.
- confidence: 0 to 1, how sure you are this is a real call with the right
  deadline.
If there is nothing to apply for, return an empty list."""

CALL_SCHEMA = {"type": "object", "properties": ai.CALL_FIELDS,
               "required": ["title", "type", "deadline", "confidence"]}

EXCLUDED = ["nav", "header", "footer", "script", "style", "noscript", "form", "aside"]
LAST = {"raw": "", "markdown": ""}     # what the model answered last time, for `run.py try`


def _ollama_base() -> str:
    p = urllib.parse.urlsplit(config.OLLAMA_URL)
    return f"{p.scheme}://{p.netloc}"


def _llm_config():
    from crawl4ai import LLMConfig
    kind, model = config.provider()
    if kind == "ollama":
        return LLMConfig(provider=f"ollama_chat/{model}", base_url=_ollama_base(), temperature=0)
    key = config.api_key(kind)
    if not key:
        raise ai.AIError(f"No API key: put {config.ONLINE[kind]}=... in data/settings.env")
    return LLMConfig(provider=f"{kind}/{model}", api_token=key, temperature=0)


def _strategy(url: str, title: str, today: date):
    from crawl4ai import LLMExtractionStrategy
    return LLMExtractionStrategy(
        llm_config=_llm_config(),
        schema=CALL_SCHEMA,
        extraction_type="schema",
        instruction=INSTRUCTION.format(url=url, title=title or "",
                                       today=today.isoformat()),
        apply_chunking=True,
        chunk_token_threshold=config.C4A_CHUNK_TOKENS,
        overlap_rate=0.1,
        force_json_response=True,       # Ollama answers in JSON only
        input_format="markdown",
        verbose=False,
    )


def _flatten(items) -> list[dict]:
    """Crawl4AI returns a list; a model sometimes nests {"calls": [...]}.
    Error entries (a chunk that failed) are dropped."""
    out = []
    for it in items if isinstance(items, list) else [items]:
        if not isinstance(it, dict) or it.get("error") is True:
            continue
        if isinstance(it.get("calls"), list):
            out.extend(_flatten(it["calls"]))
        elif it.get("title"):
            it.pop("error", None)
            out.append(it)
    return out


async def _extract(html: str, url: str, title: str, today: date):
    from crawl4ai import AsyncWebCrawler, CacheMode, CrawlerRunConfig
    from crawl4ai.async_crawler_strategy import AsyncHTTPCrawlerStrategy
    run_cfg = CrawlerRunConfig(extraction_strategy=_strategy(url, title, today),
                               cache_mode=CacheMode.BYPASS,
                               excluded_tags=EXCLUDED, verbose=False)
    # "raw:" = work on HTML we already have; the HTTP strategy needs no browser
    async with AsyncWebCrawler(crawler_strategy=AsyncHTTPCrawlerStrategy(),
                               verbose=False) as crawler:
        res = await crawler.arun(url="raw:" + html, config=run_cfg)
    if not res.success:
        raise RuntimeError(res.error_message or "Crawl4AI could not read the page")
    LAST["raw"] = res.extracted_content or ""
    LAST["markdown"] = str(res.markdown or "")
    try:
        items = json.loads(res.extracted_content or "[]")
    except json.JSONDecodeError:
        items = []
    return str(res.markdown or ""), _flatten(items)


def extract(html: bytes | str, url: str, title: str = "",
            today: date | None = None) -> tuple[str, list[dict]]:
    """(clean markdown text, calls found)."""
    if isinstance(html, bytes):
        html = html.decode("utf-8", errors="replace")
    return asyncio.run(_extract(html, url, title, today or date.today()))


async def _render(url: str) -> tuple[str, str]:
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig
    browser = BrowserConfig(headless=True, user_agent=config.USER_AGENT, verbose=False)
    run_cfg = CrawlerRunConfig(cache_mode=CacheMode.BYPASS, check_robots_txt=True,
                               wait_until="networkidle",
                               page_timeout=config.TIMEOUT_SECONDS * 1000,
                               verbose=False)
    async with AsyncWebCrawler(config=browser, verbose=False) as crawler:
        res = await crawler.arun(url=url, config=run_cfg)
    if not res.success:
        raise RuntimeError(res.error_message or f"could not open {url}")
    return res.html, res.url or url


def render(url: str) -> tuple[bytes, str]:
    """Open a JavaScript page in Crawl4AI's browser. Run `crawl4ai-setup`
    once to install the browser."""
    html, final = asyncio.run(_render(url))
    return html.encode("utf-8"), final
