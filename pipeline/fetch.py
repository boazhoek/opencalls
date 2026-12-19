"""Step 3: fetch politely."""
from __future__ import annotations

import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import dataclass

from . import config


@dataclass
class Result:
    body: bytes | None          # None = unchanged since last time
    url: str
    content_type: str = ""
    etag: str = ""
    last_modified: str = ""


class Fetcher:
    def __init__(self, delay: float = config.DELAY_SECONDS):
        self.delay = delay
        self._robots: dict[str, urllib.robotparser.RobotFileParser] = {}
        self._last: dict[str, float] = {}

    # -- robots.txt ---------------------------------------------------------
    def robots(self, url: str) -> urllib.robotparser.RobotFileParser:
        p = urllib.parse.urlsplit(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                rp.parse(self._get(base + "/robots.txt").body
                         .decode("utf-8", "replace").splitlines())
            except Exception:
                rp.parse([])                # none: everything allowed
            self._robots[base] = rp
        return self._robots[base]

    def allowed(self, url: str) -> bool:
        return self.robots(url).can_fetch(config.USER_AGENT, url)

    # -- requests -----------------------------------------------------------
    def _wait(self, url: str):
        host = urllib.parse.urlsplit(url).netloc
        gap = time.time() - self._last.get(host, 0)
        if gap < self.delay:
            time.sleep(self.delay - gap)
        self._last[host] = time.time()

    def _get(self, url: str, headers: dict | None = None) -> Result:
        self._wait(url)
        req = urllib.request.Request(
            url, headers={"User-Agent": config.USER_AGENT, **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=config.TIMEOUT_SECONDS) as r:
                return Result(r.read(), r.geturl(),
                              r.headers.get("Content-Type", ""),
                              r.headers.get("ETag", ""),
                              r.headers.get("Last-Modified", ""))
        except urllib.error.HTTPError as e:
            if e.code == 304:
                return Result(None, url)
            raise

    def get(self, url: str, etag: str = "", last_modified: str = "") -> Result:
        """Fetch a page, asking the server whether it changed."""
        if not self.allowed(url):
            raise PermissionError("robots.txt asks bots not to open this page")
        headers = {}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        return self._get(url, headers)

    def render(self, url: str) -> Result:
        """For sites that build their pages with JavaScript: open the page in
        Crawl4AI's headless browser (run `crawl4ai-setup` once)."""
        if not self.allowed(url):
            raise PermissionError("robots.txt asks bots not to open this page")
        from . import crawl
        self._wait(url)
        html, final = crawl.render(url)
        return Result(html, final, "text/html")
