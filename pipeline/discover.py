"""Step 1: find the pages a site has, through three doors:
the sitemap, the RSS feed, and the links on its news or agenda page."""
from __future__ import annotations

import html
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime

from . import config

SKIP_EXT = re.compile(r"\.(jpe?g|png|gif|webp|svg|css|js|ico|mp4|mp3|zip|woff2?)$", re.I)
SKIP_PATH = re.compile(r"/(tag|tags|category|categorie|author|wp-json|feed|"
                       r"page/\d+|cart|login|account|zoeken|search)\b", re.I)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def same_site(url: str, base: str) -> bool:
    a = urllib.parse.urlsplit(url).netloc.removeprefix("www.")
    b = urllib.parse.urlsplit(base).netloc.removeprefix("www.")
    return a == b


def usable(url: str, base: str) -> bool:
    path = urllib.parse.urlsplit(url).path
    return (url.startswith("http") and same_site(url, base)
            and not SKIP_EXT.search(path) and not SKIP_PATH.search(path))


def _date(text: str | None) -> str | None:
    if not text:
        return None
    text = text.strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(text).date().isoformat()   # RSS dates
    except (TypeError, ValueError):
        return text[:10] if re.match(r"\d{4}-\d{2}-\d{2}", text) else None


# -- sitemap -----------------------------------------------------------------

def sitemaps_for(fetcher, base: str) -> list[str]:
    p = urllib.parse.urlsplit(base)
    root = f"{p.scheme}://{p.netloc}"
    listed = fetcher.robots(base).site_maps() or []
    return listed or [root + "/sitemap.xml", root + "/sitemap_index.xml",
                      root + "/wp-sitemap.xml"]


def read_sitemap(fetcher, url: str, base: str, depth: int = 0,
                 out: dict | None = None) -> dict:
    """{page url: lastmod or None}. Follows sitemap indexes, newest first."""
    out = {} if out is None else out
    try:
        res = fetcher.get(url)
        root = ET.fromstring(res.body)
    except Exception:
        return out
    if _local(root.tag) == "sitemapindex" and depth < 2:
        children = []
        for sm in root:
            loc = next((e.text for e in sm if _local(e.tag) == "loc"), None)
            mod = next((e.text for e in sm if _local(e.tag) == "lastmod"), None)
            if loc:
                children.append((_date(mod) or "", loc.strip()))
        cutoff = (date.today() - timedelta(days=config.LASTMOD_DAYS)).isoformat()
        for mod, loc in sorted(children, reverse=True)[:20]:
            if mod and mod < cutoff:
                continue                    # whole sitemap is old
            read_sitemap(fetcher, loc, base, depth + 1, out)
    elif _local(root.tag) == "urlset":
        for u in root:
            loc = next((e.text for e in u if _local(e.tag) == "loc"), None)
            mod = next((e.text for e in u if _local(e.tag) == "lastmod"), None)
            if loc and usable(loc.strip(), base):
                out[loc.strip()] = _date(mod)
    return out


# -- RSS / Atom --------------------------------------------------------------

def feed_links_in(page_html: str, page_url: str) -> list[str]:
    found = []
    for m in re.finditer(r"(?is)<link\b[^>]*>", page_html):
        tag = m.group(0)
        if re.search(r"application/(rss|atom)\+xml", tag):
            href = re.search(r'href=["\']([^"\']+)', tag)
            if href:
                found.append(urllib.parse.urljoin(page_url, html.unescape(href.group(1))))
    return found


def read_feed(fetcher, url: str, base: str) -> dict:
    """{page url: (title, date)}"""
    out = {}
    try:
        root = ET.fromstring(fetcher.get(url).body)
    except Exception:
        return out
    for item in root.iter():
        if _local(item.tag) not in ("item", "entry"):
            continue
        link = title = when = None
        for e in item:
            name = _local(e.tag)
            if name == "link":
                link = (e.text or e.attrib.get("href") or "").strip()
            elif name == "title":
                title = (e.text or "").strip()
            elif name in ("pubDate", "updated", "published", "date"):
                when = _date(e.text)
        if link and usable(link, base):
            out[link] = (title, when)
    return out


# -- links on the news / agenda page -----------------------------------------

def links_on_page(page_html: str, page_url: str) -> dict:
    """{url: link text}. Looks in <main> when there is one (menus repeat on
    every page), otherwise the whole page."""
    m = re.search(r"(?is)<main\b.*?</main>", page_html)
    region = m.group(0) if m else page_html
    out = {}
    for a in re.finditer(r'(?is)<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', region):
        url = urllib.parse.urljoin(page_url, html.unescape(a.group(1))).split("#")[0]
        text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", a.group(2)))).strip()
        if usable(url, page_url) and url.rstrip("/") != page_url.rstrip("/"):
            out.setdefault(url, text[:150])
    return out


def menu_links(page_html: str, page_url: str) -> dict:
    """Links in <nav>/<header>: used to find fixed pages like 'Voor makers'."""
    out = {}
    for block in re.findall(r"(?is)<(?:nav|header)\b.*?</(?:nav|header)>", page_html):
        out.update(links_on_page(f"<main>{block}</main>", page_url))
    return out


# -- all doors together -------------------------------------------------------

def discover(fetcher, source_url: str, js: bool = False, scope: str = "") -> dict:
    """{url: {"title": str|None, "lastmod": str|None, "via": str}}

    scope: for a big site (a province, a municipality), only sitemap pages
    whose path starts with this, such as "/subsidies/". The source page and
    the links on it are always used."""
    found: dict[str, dict] = {}

    def add(url, title=None, lastmod=None, via=""):
        cur = found.setdefault(url, {"title": None, "lastmod": None, "via": via})
        cur["title"] = cur["title"] or title
        cur["lastmod"] = max(filter(None, [cur["lastmod"], lastmod]), default=None)

    for sm in sitemaps_for(fetcher, source_url):
        for url, mod in read_sitemap(fetcher, sm, source_url).items():
            if scope and not urllib.parse.urlsplit(url).path.startswith(scope):
                continue
            add(url, lastmod=mod, via="sitemap")

    try:
        res = fetcher.render(source_url) if js else fetcher.get(source_url)
        page_html = res.body.decode("utf-8", "replace")
    except Exception:
        page_html = ""
    if page_html:
        add(source_url, title="(the source page itself)", via="source")
        for feed in feed_links_in(page_html, source_url)[:2]:
            for url, (title, when) in read_feed(fetcher, feed, source_url).items():
                add(url, title, when, via="rss")
        for url, text in links_on_page(page_html, source_url).items():
            add(url, title=text, via="page")
        for url, text in menu_links(page_html, source_url).items():
            add(url, title=text, via="menu")
    return found
