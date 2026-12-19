"""GitHub setup tests, with local bare repositories standing in for GitHub.

    python3 tests/test_sync.py

Simulates: the weekly run (machine) and the admin on your laptop (human)
working on the same data at the same time, a push clash, a fresh clone,
the review issue on your phone, publishing the site, and the workflows.
"""
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline import db, review_issue, sync  # noqa: E402

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_GLOBAL": os.devnull,
           "GIT_CONFIG_NOSYSTEM": "1"}
os.environ.update(GIT_ENV)


def sh(*args, cwd=None):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def call(key, title, deadline="2027-03-01", review="New", updated=None, **kw):
    row = {"key": key, "title": title, "organizer": "CODA", "type": "open call",
           "deadline": deadline, "deadline_text": "", "who_can_apply": "", "pays_artist": "",
           "entry_fee": "", "place": "Apeldoorn", "link": f"https://example.org/{key}",
           "found_via": "https://example.org", "evidence": "Deadline 1 March 2027.",
           "confidence": 0.9, "status": db.status_for(deadline), "review": review, "notes": "",
           "first_seen": "2026-01-01T00:00:00+00:00", "updated": updated or db.now()}
    row.update(kw)
    return row


def put(path, *rows):
    con = db.connect(str(path))
    for r in rows:
        con.execute(f"INSERT OR REPLACE INTO calls ({','.join(r)}) VALUES ({','.join('?' * len(r))})",
                    list(r.values()))
    con.commit()
    con.close()


def edit(path, key, **fields):
    con = db.connect(str(path))
    fields["updated"] = db.now()
    con.execute(f"UPDATE calls SET {','.join(f'{k}=?' for k in fields)} WHERE key=?",
                [*fields.values(), key])
    con.commit()
    con.close()


def get(path, key):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    r = con.execute("SELECT * FROM calls WHERE key=?", (key,)).fetchone()
    con.close()
    return dict(r) if r else None


def tick():
    time.sleep(1.05)   # timestamps are per second


def setup(d: Path):
    """A bare 'GitHub' data repository with one commit, and two clones."""
    sh("git", "init", "-q", "--bare", "-b", "main", str(d / "data.git"))
    sh("git", "init", "-q", "--bare", "-b", "main", str(d / "site.git"))
    seed = d / "seed"
    sh("git", "clone", "-q", str(d / "data.git"), str(seed))
    (seed / ".gitignore").write_text((ROOT / "templates/data-repo/.gitignore").read_text())
    (seed / "sources.csv").write_text("name,url,place,active,js\nCODA,https://example.org,Apeldoorn,yes,no\n")
    put(seed / sync.DB_NAME, call("a", "Call A"), call("b", "Call B"),
        call("old", "Old call", review="Approved"))
    sync.checkpoint(seed / sync.DB_NAME)
    sh("git", "add", ".", cwd=seed)
    sh("git", "commit", "-qm", "start", cwd=seed)
    sh("git", "push", "-q", "origin", "main", cwd=seed)
    laptop, runner = d / "laptop", d / "runner"
    for c in (laptop, runner):
        sh("git", "clone", "-q", str(d / "data.git"), str(c))
    return laptop, runner


def main():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        d = Path(d)
        laptop, runner = setup(d)
        L, R = laptop / sync.DB_NAME, runner / sync.DB_NAME

        # ---- fresh clone: nothing of ours to send, nothing lost ------------
        tick()
        r = sync.sync(laptop, role="human")
        assert not r["pushed"] and get(L, "a")["title"] == "Call A"
        st = sync.status(laptop)
        assert st["behind"] == 0 and st["local_changes"] == 0, st
        print("ok  fresh clone syncs without pushing anything")

        # ---- the weekly run starts; meanwhile you review on the laptop -----
        tick()
        start = db.now()
        tick()
        edit(L, "a", review="Approved")                       # you approve A
        edit(L, "b", title="Call B (fixed title)")            # and fix B's title
        put(R, call("c", "Call C"))                           # the run finds C
        put(R, call("b", "Call B", evidence="New wording on the page."))  # and re-reads B
        put(R, call("a", "Call A", evidence="A re-read."))    # and A, still 'New' in its copy
        con = db.connect(str(R))
        con.execute("INSERT INTO pages (url, source, first_seen, last_checked) VALUES (?,?,?,?)",
                    ("https://example.org/c", "CODA", db.now(), db.now()))
        con.execute("INSERT INTO runs (source, started, finished, found) VALUES (?,?,?,?)",
                    ("CODA", start, db.now(), 3))
        con.commit()
        con.close()

        # laptop publishes first
        st = sync.status(laptop)
        assert st["local_changes"] == 2 and st["behind"] == 0, st
        r = sync.sync(laptop, role="human", message="Admin")
        assert r["pushed"]
        # then the run saves: it must not undo your decision or your fix
        r = sync.sync(runner, role="machine", since=start, message="Weekly run")
        assert r["pulled"] and r["pushed"], r
        a, b, c = get(R, "a"), get(R, "b"), get(R, "c")
        assert a["review"] == "Approved" and a["evidence"] == "A re-read.", a
        assert b["title"] == "Call B (fixed title)" and b["evidence"] == "New wording on the page.", b
        assert c and c["review"] == "New"
        print("ok  weekly run and admin at the same time: your decisions and fixes win")

        # laptop gets the latest: C, the page and the run arrive
        assert sync.status(laptop)["behind"] == 1
        r = sync.sync(laptop, role="human")
        assert r["pulled"] and not r["pushed"]
        assert get(L, "c")["title"] == "Call C"
        con = db.connect(str(L))
        assert con.execute("SELECT count(*) FROM pages").fetchone()[0] == 1
        assert con.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
        con.close()
        print("ok  Get latest data brings the run's calls, pages and history")

        # ---- a changed deadline sends an approved call back to review ------
        tick()
        start = db.now()
        tick()
        sync.sync(runner, role="machine", since=start)       # runner in step first
        put(R, call("a", "Call A", deadline="2027-04-15", review="New"))
        sync.sync(runner, role="machine", since=start)
        a = get(R, "a")
        assert a["deadline"] == "2027-04-15" and a["review"] == "New", a
        print("ok  a changed deadline goes back to review")

        # ---- push clash: someone pushes between our fetch and our push ------
        sync.sync(laptop, role="human")
        sync.sync(runner, role="machine", since=db.now())
        tick()
        edit(L, "c", review="Rejected")
        edit(R, "b", notes="runner note")                    # runner's own change, pushed in between
        real_apply, clashed = sync.apply, []

        def apply_then_clash(*a, **k):
            out = real_apply(*a, **k)
            if not clashed:
                clashed.append(1)
                sync.apply = real_apply
                sync.sync(runner, role="human", message="pushed in between")
                sync.apply = apply_then_clash
            return out
        sync.apply = apply_then_clash
        try:
            r = sync.sync(laptop, role="human", message="after clash")
        finally:
            sync.apply = real_apply
        assert clashed and r["pushed"]
        sh("git", "fetch", "-q", cwd=runner)
        sh("git", "reset", "-q", "--hard", "origin/main", cwd=runner)
        assert get(R, "c")["review"] == "Rejected" and get(R, "b")["notes"] == "runner note"
        assert not (laptop / sync.BACKUP_FILE).exists()
        print("ok  push clash: fetched again, both changes kept")

        # ---- safety checks ---------------------------------------------------
        (laptop / "sources.csv").write_text("changed by hand\n")
        try:
            sync.sync(laptop, role="human")
            raise AssertionError("sync should refuse with other unsaved files")
        except sync.SyncError as e:
            assert "sources.csv" in str(e)
        sh("git", "checkout", "-q", "--", "sources.csv", cwd=laptop)
        (runner / "overheid-seen.json").write_text('{"seen": ["x"]}')
        sync.sync(runner, role="machine", since=db.now(), carry=("overheid-seen.json",))
        sync.sync(laptop, role="human")
        assert (laptop / "overheid-seen.json").read_text() == '{"seen": ["x"]}'
        assert not list(laptop.glob("*.sqlite-wal"))
        print("ok  refuses with other unsaved files; carries the collector's memory")

        # ---- the review issue on your phone ----------------------------------
        put(L, call("d", "Call D", notes="deadline 2027-03-01 is not on the page: check"),
            call("e", "Call E"))
        edit(L, "a", review="New")
        con = db.connect(str(L))
        body, n = review_issue.make_report(con)
        assert n == 4 and review_issue.MARKER in body and "**check:** deadline not found" in body, body
        phone = body.replace("- [ ] **Call D**", "- [x] **Call D**")
        body2, _ = review_issue.make_report(con, keep_ticks_from=phone)
        assert "- [x] **Call D**" in body2, "ticks lost when the issue was updated"
        edit(L, "e", review="Approved")       # decided in the admin meanwhile
        con = db.connect(str(L))
        phone = phone.replace(f"- [ ] {review_issue.REJECT_REST}", f"- [x] {review_issue.REJECT_REST}")
        res = review_issue.apply_issue(con, phone)
        assert res == {"approved": 1, "rejected": 2, "listed": 4}, res
        assert get(L, "d")["review"] == "Approved" and get(L, "a")["review"] == "Rejected"
        assert get(L, "b")["review"] == "Rejected"
        assert get(L, "e")["review"] == "Approved"
        con.close()
        print("ok  review issue: ticks approve, keep their ticks, admin decisions stay")

        # ---- publish the site ------------------------------------------------
        site = d / "site"
        sh("git", "clone", "-q", str(d / "site.git"), str(site))
        r = sync.publish_site(L, site, ROOT / "frontend", message="Test")
        assert r["changed"]
        import json
        pub = json.loads((site / "calls.json").read_text())
        assert {c["title"] for c in pub} == {"Call D", "Call E", "Old call"}, pub
        assert (site / "index.html").exists() and (site / ".nojekyll").exists()
        assert not sync.publish_site(L, site, ROOT / "frontend")["changed"]
        assert sh("git", "--git-dir", str(d / "site.git"), "log", "--oneline", "main").count("\n") == 0
        print("ok  publish: only approved calls, pushed once, nothing when unchanged")

        # ---- the admin's buttons ---------------------------------------------
        from fastapi.testclient import TestClient
        from admin import server
        server.configure(db_path=str(L), sources_csv=str(laptop / "sources.csv"),
                         data_dir=str(laptop), site_dir=str(site), delay=0)
        sync.sync(laptop, role="human")                       # as run.py admin --data does
        client = TestClient(server.app, headers={"X-Admin-Request": "1"})
        s = client.get("/api/sync").json()
        assert s["enabled"] and s["site"] and s["local_changes"] == 0, s
        key = "c"
        assert client.patch("/api/calls/" + key, json={"review": "Approved"}).status_code == 200
        assert client.get("/api/sync").json()["local_changes"] == 1
        server.GATE["syncing"] = True
        assert client.patch("/api/calls/" + key, json={"notes": "x"}).status_code == 409
        server.GATE["syncing"] = False
        r = client.post("/api/publish").json()
        assert r.get("pushed") and r["changed"] and r["published"] == 4, r
        assert client.get("/api/sync").json()["local_changes"] == 0
        r = client.post("/api/sync").json()
        assert r["pushed"] is False, r
        print("ok  admin: status line, Publish, Get latest data, edits wait during a sync")

    # ---- the workflows parse and point at the right commands ----------------
    import yaml
    w = yaml.safe_load((ROOT / ".github/workflows/run.yml").read_text())
    steps = " ".join(s.get("run", "") for s in w["jobs"]["run"]["steps"])
    for needle in ("run.py sync --data . --role machine", "report --out review.md", "run.py publish",
                   "actions/workflows/run.yml/enable", "ollama pull", "opencalls.sqlite digest"):
        assert needle in steps, needle
    assert w[True]["schedule"][0]["cron"].endswith("* * *"), "every day"
    a = yaml.safe_load((ROOT / "templates/data-repo/.github/workflows/apply-review.yml").read_text())
    steps = " ".join(s.get("run", "") for s in a["jobs"]["apply"]["steps"])
    assert "apply-issue issue.md" in steps and "--role human" in steps
    assert a[True]["issues"]["types"] == ["closed"]       # yaml reads 'on' as True
    # put-online.bat copies these into place: they must be the same files
    assert (ROOT / "templates/workflows/run.yml").read_bytes() == (ROOT / ".github/workflows/run.yml").read_bytes()
    assert (ROOT / "templates/workflows/apply-review.yml").read_bytes() == \
        (ROOT / "templates/data-repo/.github/workflows/apply-review.yml").read_bytes()
    print("ok  workflows parse")
    print("\nall sync tests passed")


if __name__ == "__main__":
    main()
