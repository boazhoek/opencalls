"""Settings. Edit these, nothing else needs changing to get started.

Every setting marked (env) can also be set with an environment variable of
the same name, which wins over the value here. The GitHub workflow uses that,
so the code in the public repository does not need your email in it.
"""
from __future__ import annotations

import os
from pathlib import Path


# invisible characters that sneak in when an address or key is pasted
# (byte-order mark, zero-width spaces, no-break spaces)
_INVISIBLE = dict.fromkeys(map(ord, "\ufeff\u200b\u200c\u200d\u2060\u00a0"), None)


def clean_value(v: str) -> str:
    return v.translate(_INVISIBLE).strip()


def _load_settings_file(path: Path | None = None):
    """data/settings.env: KEY=VALUE lines (API keys, the model). Stays on
    your computer: it is never uploaded. Real environment variables win."""
    path = path or Path(__file__).resolve().parents[1] / "data" / "settings.env"
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            key, value = clean_value(key), clean_value(value).strip('"').strip("'")
            if key and value and not os.environ.get(key):
                os.environ[key] = value


_load_settings_file()


def _env(name, default):
    v = os.environ.get(name)
    if v is not None:
        v = clean_value(v)
    if v is None or v == "":
        return default
    return type(default)(v) if not isinstance(default, str) else v


# Where things live (the project folder, wherever it is)
ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"        # database, sources.csv, golden.csv, exports
LOG_DIR = ROOT / "logs"         # what the Windows scripts and the admin print

SITE_URL = _env("SITE_URL", "")   # (env) the public site's address, for links in the feed, calendar and email
CONTACT = _env("CONTACT", "your-email@example.com")   # (env) sent with every request

# The most reading may cost per calendar month, in euros (env MONTHLY_BUDGET_EUR).
# At the limit the program stops asking the AI until the 1st; 0 = no limit.
MONTHLY_BUDGET_EUR = _env("MONTHLY_BUDGET_EUR", 10.0)

# Search round (zoektocht): Claude searches the web for calls and grants the
# daily run does not see. Mondays, every ZOEKTOCHT_EVERY_DAYS days, right
# after the daily run; one round may cost at most ZOEKTOCHT_MAX_USD.
ZOEKTOCHT_EVERY_DAYS = _env("ZOEKTOCHT_EVERY_DAYS", 14)
ZOEKTOCHT_MAX_USD = _env("ZOEKTOCHT_MAX_USD", 1.5)
ZOEKTOCHT_TIMEOUT_SECONDS = 300
# When the daily run starts on GitHub (the workflow's cron, in UTC): shown in the admin.
DAILY_RUN_UTC = "05:17"

# The newsletter inbox (all (env), in data/settings.env or GitHub secrets).
# A Gmail address with an app password: imap.gmail.com, the address, the
# 16-letter app password. IMAP_FOLDER: INBOX, or a Gmail label such as Opencalls.
IMAP_HOST = _env("IMAP_HOST", "imap.gmail.com")
IMAP_USER = _env("IMAP_USER", "")
IMAP_PASSWORD = _env("IMAP_PASSWORD", "")
IMAP_FOLDER = _env("IMAP_FOLDER", "INBOX")
INBOX_DAYS = _env("INBOX_DAYS", 14)          # (env) how far back the first read looks

# The weekly email (all (env), set them in data/settings.env, never in chat or code)
SMTP_HOST = _env("SMTP_HOST", "")          # e.g. smtp.your-mail-provider.nl
SMTP_PORT = _env("SMTP_PORT", 587)         # 587 (STARTTLS) or 465 (SSL)
SMTP_USER = _env("SMTP_USER", "")
SMTP_PASSWORD = _env("SMTP_PASSWORD", "")
DIGEST_FROM = _env("DIGEST_FROM", "")      # the address the email comes from (default SMTP_USER)
# HTTP headers may only hold plain (Latin-1) characters: anything else is dropped
USER_AGENT = f"OpenCallsGelderland/0.3 (+mailto:{CONTACT})".encode("ascii", "ignore").decode()

# Step 1 and 2: finding and picking pages
LASTMOD_DAYS = 180          # ignore sitemap pages unchanged for longer than this
MAX_CLASSIFY_PER_SOURCE = 400   # most new addresses the AI judges per run
CLASSIFY_BATCH = 40         # addresses per AI question
RECHECK_DAYS = 7            # re-open relevant pages without a date this often
SWEEP_PER_RUN = _env("SWEEP_PER_RUN", 10)   # (env) "no" pages per site given a second look per run
FOLLOW_LINKS_PER_PAGE = 80  # links inside a read page that become new candidates

# Step 3: fetching
DELAY_SECONDS = _env("DELAY_SECONDS", 3.0)   # (env) pause between requests to one site
MAX_PAGES_PER_SOURCE = _env("MAX_PAGES_PER_SOURCE", 25)   # (env) most pages opened per site per run
TIMEOUT_SECONDS = 30

# Step 5: the AI
OLLAMA_URL = _env("OLLAMA_URL", "http://localhost:11434/api/chat")   # (env)
# The AI model (env AI_MODEL, or OLLAMA_MODEL). Either
#   an Ollama model you pulled:        llama3.1, gemma3:4b, qwen2.5:3b
#   or an online service + its model:  anthropic:claude-haiku-5-5
#                                      mistral:mistral-small-latest
# Online services need their key: ANTHROPIC_API_KEY or MISTRAL_API_KEY.
OLLAMA_MODEL = _env("AI_MODEL", _env("OLLAMA_MODEL", "llama3.1"))
ONLINE = {"anthropic": "ANTHROPIC_API_KEY", "mistral": "MISTRAL_API_KEY"}
ANTHROPIC_URL = _env("ANTHROPIC_URL", "https://api.anthropic.com/v1/messages")
MISTRAL_URL = _env("MISTRAL_URL", "https://api.mistral.ai/v1/chat/completions")


def provider(model: str | None = None) -> tuple[str, str]:
    """("ollama" | "anthropic" | "mistral", model name)."""
    spec = model or OLLAMA_MODEL
    head, _, rest = spec.partition(":")
    if head.lower() in ONLINE and rest:
        return head.lower(), rest
    return "ollama", spec


def api_key(kind: str) -> str:
    return clean_value(os.environ.get(ONLINE.get(kind, ""), ""))     # GitHub kept an invisible mark in front
AI_TIMEOUT_SECONDS = _env("AI_TIMEOUT_SECONDS", 900)   # (env) a CPU-only machine is slow
MAX_TEXT_CHARS = 12000      # page text sent to a local model (builtin engine)
ONLINE_MAX_TEXT_CHARS = 40000   # an online model reads longer pages whole
OLLAMA_CONTEXT = _env("OLLAMA_CONTEXT", 8192)      # (env) tokens Ollama may read at once
MAX_ANSWER_TOKENS = _env("MAX_ANSWER_TOKENS", 1500)   # (env) longest answer from the model

# Which engine cleans pages and extracts the fields:
#   "crawl4ai"  Crawl4AI: drops menus, splits long pages into chunks for Ollama
#   "builtin"   our own: trafilatura + one Ollama question per page
EXTRACT_ENGINE = _env("EXTRACT_ENGINE", "crawl4ai")   # (env)
C4A_CHUNK_TOKENS = 1500     # chunk size for Crawl4AI; smaller suits small models

# What an online model costs, in US dollars per million tokens (input, output).
# From platform.claude.com/docs/en/about-claude/pricing (November 2026).
# Haiku 5.5's price holds while a question stays under 100,000 tokens, which
# ours do (pages are cut at ONLINE_MAX_TEXT_CHARS).
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}


def cost_usd(tokens_in: int, tokens_out: int, model: str | None = None) -> float | None:
    """Dollars for these tokens, or None for a local model or an unknown price."""
    kind, name = provider(model)
    if kind == "ollama":
        return 0.0
    price = PRICES.get(name)
    if not price:
        return None
    return round(tokens_in / 1e6 * price[0] + tokens_out / 1e6 * price[1], 6)


# Step 6: checks
OLD_AFTER_DAYS = 365        # deadlines older than this are flagged as an old page
LOW_CONFIDENCE = 0.5        # below this the row gets a warning
