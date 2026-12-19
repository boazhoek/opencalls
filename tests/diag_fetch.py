"""Why does a site refuse a page? Asks once with this program's own name
(as the pipeline does) and once without it, and prints both answers.

    python tests/diag_fetch.py <url>
"""
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline import config  # noqa: E402

url = sys.argv[1]
for label, agent in (("pipeline name", config.USER_AGENT), ("Python default", None)):
    req = urllib.request.Request(url, headers={"User-Agent": agent} if agent else {})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            print(f"{label:15} {r.status}  {r.geturl()}")
    except urllib.error.HTTPError as e:
        print(f"{label:15} {e.code} {e.reason}")
    except Exception as e:
        print(f"{label:15} failed: {e}")
