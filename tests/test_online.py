"""Online AI services (Anthropic, Mistral), against fake local servers.

    python3 tests/test_online.py
"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1,localhost"

from pipeline import ai, checks, config  # noqa: E402

PAGE = "Open call: CODA Paper Art 2027. Dien je voorstel uiterlijk 30 juni 2026 in."
CALL = {"title": "Open call: CODA Paper Art 2027", "organizer": "CODA", "type": "open call",
        "deadline": "2026-06-30", "deadline_text": "uiterlijk 30 juni 2026",
        "evidence": "Dien je voorstel uiterlijk 30 juni 2026 in.", "confidence": 0.95}
SEEN = []


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        SEEN.append((self.path, dict(self.headers), body))
        if self.path == "/v1/messages":                       # Anthropic
            if self.headers.get("x-api-key") != "good-key":
                return self.reply(401, {"type": "error", "error": {"message": "invalid x-api-key"}})
            schema = body["tools"][0]["input_schema"]
            answer = {"relevant": [1]} if "relevant" in schema["properties"] else {"calls": [CALL]}
            return self.reply(200, {"content": [{"type": "tool_use", "name": "answer", "input": answer}]})
        if self.path == "/v1/chat/completions":               # Mistral
            if self.headers.get("authorization") != "Bearer good-key":
                return self.reply(401, {"message": "Unauthorized"})
            text = body["messages"][0]["content"]
            answer = {"relevant": [1]} if '"relevant"' in text.split("JSON schema")[-1] else {"calls": [CALL]}
            return self.reply(200, {"choices": [{"message": {"content": json.dumps(answer)}}]})
        self.reply(404, {})

    def reply(self, code, data):
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def main():
    srv = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    config.ANTHROPIC_URL = base + "/v1/messages"
    config.MISTRAL_URL = base + "/v1/chat/completions"

    for spec, key_name in (("anthropic:claude-haiku-5-5", "ANTHROPIC_API_KEY"),
                           ("mistral:mistral-small-latest", "MISTRAL_API_KEY")):
        config.OLLAMA_MODEL = spec
        kind, model = config.provider()
        os.environ.pop(key_name, None)
        try:
            ai.extract("https://x", "t", PAGE)
            raise AssertionError("should ask for a key")
        except ai.AIError as e:
            assert key_name in str(e) and "settings.env" in str(e), e

        os.environ[key_name] = "wrong-key"
        try:
            ai.extract("https://x", "t", PAGE)
            raise AssertionError("should refuse a wrong key")
        except ai.AIError as e:
            assert "401" in str(e) and "key" in str(e), e

        os.environ[key_name] = "good-key"
        calls = ai.extract("https://www.coda-apeldoorn.nl/x", "Open call", PAGE)
        assert len(calls) == 1 and calls[0]["deadline"] == "2026-06-30", calls
        row = checks.check(calls[0], {"name": "CODA"}, "https://x", page_text=PAGE)
        assert row and row["deadline"] == "2026-06-30" and "not on the page" not in row["notes"], row
        keep = ai.classify([("https://x/open-call", "Open call"), ("https://x/agenda", "Agenda")])
        assert keep == {"https://x/open-call"}, keep
        path, headers, body = SEEN[-1]
        assert body["model"] == model
        if kind == "anthropic":
            assert "temperature" not in body, "Claude Haiku 5.5 refuses temperature"
        print(f"ok  {kind}: no key, wrong key, extract, classify")

    # settings.env is read, real environment variables win
    import tempfile
    os.environ.pop("ANTHROPIC_API_KEY", None)
    os.environ.pop("AI_MODEL", None)
    os.environ["CONTACT"] = "from-env@example.org"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        p = Path(d) / "settings.env"
        p.write_text("# my settings\nANTHROPIC_API_KEY = from-file\nAI_MODEL=anthropic:claude-haiku-5-5\n"
                     "CONTACT='me@example.org'\nMISTRAL_API_KEY=\n", encoding="utf-8-sig")
        config._load_settings_file(p)
    assert os.environ["ANTHROPIC_API_KEY"] == "from-file"
    assert os.environ["AI_MODEL"] == "anthropic:claude-haiku-5-5"
    assert os.environ["CONTACT"] == "from-env@example.org", "environment must win"
    print("ok  data/settings.env read; environment variables win")
    print("\nall online tests passed")


if __name__ == "__main__":
    main()
