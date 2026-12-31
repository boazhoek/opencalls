"""Keep the database in the private data repository in step with your
computer and with the weekly run on GitHub, and publish the website.

The database is one file, so git cannot merge two versions of it. Instead,
every sync works like this:

  1. collect what changed here since the last sync (in memory, plus a backup);
  2. fetch the latest version from GitHub and switch to it;
  3. apply the collected changes on top of it;
  4. commit and push. If someone pushed in the meantime, start again at 2.

Two roles decide what "changed here" means and who wins:
  human    (the admin, the review issue): edits and review decisions.
           A human decision always wins over the weekly run.
  machine  (the weekly run): new and updated calls, pages, runs. It never
           overwrites a review decision or a field a person edited since the
           run started.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
from datetime import date
from pathlib import Path

from . import db, export, websites

DB_NAME = "opencalls.sqlite"
STATE_FILE = ".sync-state.json"
BACKUP_FILE = ".sync-backup.sqlite"
SHEET_FILE = "sheet.json"          # what the Google Sheet shows (pipeline/sheet.py)
OWN_FILES = {DB_NAME, STATE_FILE, BACKUP_FILE, DB_NAME + "-wal", DB_NAME + "-shm", SHEET_FILE}
HUMAN_FIELDS = ["title", "organizer", "type", "deadline", "deadline_text", "who_can_apply",
                "pays_artist", "entry_fee", "place", "link", "notes", "review", "status",
                "reject_reason", "applicant", "years_min", "years_max", "max_age",
                "students_ok", "residence", "fields", "offers", "timing",
                "later_until", "listing_title", "summary"]
TEXT_FIELDS = ["details", "details_hand", "text_ok", "details_new", "title_new"]   # approved or changed by you


class SyncError(RuntimeError):
    pass


# ---------------------------------------------------------------- git

def git(repo: Path, *args: str, check: bool = True) -> str:
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        msg = (r.stderr or r.stdout).strip().splitlines()
        raise SyncError(f"git {args[0]} failed: {msg[-1] if msg else r.returncode}")
    return r.stdout.rstrip()      # keep the leading space of "git status --porcelain"


def branch(repo: Path) -> str:
    return git(repo, "symbolic-ref", "--short", "HEAD")      # works in an empty repository too


def has_remote_branch(repo: Path, br: str) -> bool:
    return bool(git(repo, "ls-remote", "--heads", "origin", br, check=False))


def foreign_changes(repo: Path, carry: tuple[str, ...] = ()) -> list[str]:
    """Uncommitted changes to files other than the database."""
    out = []
    for line in git(repo, "status", "--porcelain").splitlines():
        name = line[3:].strip().strip('"')
        if Path(name).name not in OWN_FILES and name not in carry:
            out.append(name)
    return out


# ---------------------------------------------------------------- state

def load_state(repo: Path) -> dict:
    try:
        return json.loads((repo / STATE_FILE).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(repo: Path, **kw):
    st = load_state(repo)
    st.update(kw)
    (repo / STATE_FILE).write_text(json.dumps(st, indent=1))


def checkpoint(db_path: Path, cleanup: bool = True):
    """Write everything into the main database file before git sees it, and
    remove SQLite's side files so a newer file from GitHub starts clean.
    Only call this while nothing else has the database open."""
    if db_path.exists():
        con = sqlite3.connect(db_path)
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.close()
    for side in ("-wal", "-shm") if cleanup else ():
        Path(str(db_path) + side).unlink(missing_ok=True)


def db_changed(repo: Path) -> bool:
    """Does the database differ from the last commit? A fresh clone does
    not, and then there is nothing of ours to carry over."""
    if not git(repo, "ls-files", DB_NAME):
        return (repo / DB_NAME).exists()
    return bool(git(repo, "status", "--porcelain", "--", DB_NAME))


# ---------------------------------------------------------------- changes

def collect(db_path: Path, since: str, role: str) -> dict:
    # ">=": timestamps are per second, and a change made in the same second
    # as the last sync must not be lost. Sending a row twice is harmless.
    if not db_path.exists():
        return {"calls": [], "sources": [], "pages": [], "runs": [], "items": [], "digest_sent": [],
                "inbox": [], "dismissed": [], "newsletters": []}
    con = db.connect(str(db_path))
    calls = [dict(r) for r in con.execute("SELECT * FROM calls WHERE updated >= ?", (since,))]
    items = [dict(r) for r in con.execute("SELECT * FROM items WHERE updated >= ?", (since,))]
    if role == "human":
        sources = [dict(r) for r in con.execute("SELECT * FROM sources WHERE managed='admin'")]
    else:
        sources = [dict(r) for r in con.execute(
            "SELECT * FROM sources WHERE coalesce(added,'') >= ?", (since,))]
    # pages and runs also come along from a run started in the admin
    pages = [dict(r) for r in con.execute(
        "SELECT * FROM pages WHERE coalesce(last_checked,'') >= ? OR coalesce(first_seen,'') >= ? "
        "OR coalesce(swept,'') >= ? OR coalesce(pinned_at,'') >= ?", (since,) * 4)]
    runs = [dict(r) for r in con.execute(
        "SELECT * FROM runs WHERE coalesce(started,'') >= ?", (since,))]
    con.execute("CREATE TABLE IF NOT EXISTS digest_sent (key TEXT PRIMARY KEY, sent TEXT)")
    sent = [dict(r) for r in con.execute("SELECT * FROM digest_sent WHERE sent >= ?", (since,))]
    from . import inbox as _inbox
    _inbox._table(con)
    mails = [dict(r) for r in con.execute("SELECT * FROM inbox WHERE read_at >= ?", (since,))]
    con.execute("CREATE TABLE IF NOT EXISTS source_dismissed (host TEXT PRIMARY KEY, at TEXT)")
    dismissed = [dict(r) for r in con.execute("SELECT * FROM source_dismissed WHERE at >= ?", (since,))]
    from . import newsletters as _nl
    _nl._table(con)
    letters = [dict(r) for r in con.execute(
        "SELECT * FROM newsletters WHERE coalesce(found_at,'') >= ? OR coalesce(status_at,'') >= ?", (since, since))]
    con.close()
    return {"calls": calls, "sources": sources, "pages": pages, "runs": runs, "items": items,
            "digest_sent": sent, "inbox": mails, "dismissed": dismissed,
            "newsletters": letters}


def _insert(con, table: str, row: dict, mode: str = "INSERT OR REPLACE"):
    have = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
    row = {k: v for k, v in row.items() if k in have}
    con.execute(f"{mode} INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                list(row.values()))


def apply(db_path: Path, changes: dict, role: str, since: str) -> dict:
    con = db.connect(str(db_path))
    n = {"calls": 0, "sources": 0, "pages": 0, "runs": 0, "items": 0}
    for c in changes["calls"]:
        cur = con.execute("SELECT * FROM calls WHERE key=?", (c["key"],)).fetchone()
        if cur is None:
            _insert(con, "calls", c)
        elif role == "human":
            sets = {k: c[k] for k in HUMAN_FIELDS if k in c}
            if c.get("text_ok"):
                sets.update({k: c[k] for k in TEXT_FIELDS})
                if (cur["details_at"] or "") > (c.get("details_at") or ""):
                    sets["details_new"] = cur["details_new"]     # read again since: still to approve
            sets["updated"] = c["updated"]
            con.execute(f"UPDATE calls SET {','.join(f'{k}=?' for k in sets)} WHERE key=?",
                        [*sets.values(), c["key"]])
        else:
            row = dict(c)
            if (cur["updated"] or "") > since:
                # a person changed this call while the run was going: keep
                # their fields and decision, take the run's other findings
                for k in HUMAN_FIELDS:
                    row[k] = cur[k]
                if cur["text_ok"]:
                    fresh = row.get("details_new") if (c.get("details_at") or "") > (cur["text_ok"] or "") else None
                    row.update({k: cur[k] for k in TEXT_FIELDS})
                    row["details_new"] = fresh or cur["details_new"]
            elif (cur["review"] != "New" and c.get("deadline") == cur["deadline"]
                  and ("no longer on the page" not in (c.get("notes") or "")
                       or "no longer on the page" in (cur["notes"] or ""))):
                row["review"] = cur["review"]       # never undo a decision
            _insert(con, "calls", row)
        n["calls"] += 1
    for it in changes.get("items", []):
        cur = con.execute("SELECT * FROM items WHERE key=?", (it["key"],)).fetchone()
        if cur is None:
            _insert(con, "items", it)
        elif role == "human":
            con.execute("UPDATE items SET review=?, updated=? WHERE key=?",
                        (it["review"], it["updated"], it["key"]))
        else:
            row = dict(it)
            if cur["review"] != "Auto":
                row["review"] = cur["review"]        # a person's decision stays
            _insert(con, "items", row)
        n["items"] += 1
    if changes.get("digest_sent"):               # so a call is never emailed twice
        con.execute("CREATE TABLE IF NOT EXISTS digest_sent (key TEXT PRIMARY KEY, sent TEXT)")
        con.executemany("INSERT OR IGNORE INTO digest_sent (key, sent) VALUES (:key, :sent)",
                        changes["digest_sent"])
    if changes.get("dismissed"):                 # suggested sources you said no to
        con.execute("CREATE TABLE IF NOT EXISTS source_dismissed (host TEXT PRIMARY KEY, at TEXT)")
        con.executemany("INSERT OR REPLACE INTO source_dismissed (host, at) VALUES (:host, :at)",
                        changes["dismissed"])
    if changes.get("inbox"):                     # so a newsletter is read only once
        from . import inbox as _inbox
        _inbox._table(con)
        cols = list(changes["inbox"][0])
        con.executemany(f"INSERT OR IGNORE INTO inbox ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                        [[m[c] for c in cols] for m in changes["inbox"]])
    if changes.get("newsletters"):               # newsletters found, and which you subscribed to
        from . import newsletters as _nl
        _nl._table(con)
        for row in changes["newsletters"]:
            cur = con.execute("SELECT status_at FROM newsletters WHERE id=?", (row["id"],)).fetchone()
            if cur is None:
                _insert(con, "newsletters", row, "INSERT")
            elif (row.get("status_at") or "") > (cur["status_at"] or ""):
                con.execute("UPDATE newsletters SET status=?, status_at=? WHERE id=?",
                            (row["status"], row["status_at"], row["id"]))
    for s in changes["sources"]:
        _insert(con, "sources", s, "INSERT OR REPLACE" if role == "human" else "INSERT OR IGNORE")
        n["sources"] += 1
    for p in changes["pages"]:
        _insert(con, "pages", p)
        n["pages"] += 1
    for r in changes["runs"]:
        r = {k: v for k, v in r.items() if k != "id"}
        if not con.execute("SELECT 1 FROM runs WHERE source=? AND started=?",
                           (r["source"], r["started"])).fetchone():
            _insert(con, "runs", r, "INSERT")
            n["runs"] += 1
    con.commit()
    con.close()
    return n


def changed_rows(repo: Path) -> int:
    """How many calls and sources differ from the last commit."""
    import tempfile
    db_path = repo / DB_NAME
    with tempfile.TemporaryDirectory() as tmp:
        head = Path(tmp) / "head.sqlite"
        r = subprocess.run(["git", "-C", str(repo), "show", f"HEAD:{DB_NAME}"], capture_output=True)
        if r.returncode != 0:
            return 1
        head.write_bytes(r.stdout)
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        con.execute("ATTACH DATABASE ? AS head", (str(head),))
        n = 0
        for table, key in (("calls", "key"), ("sources", "name"), ("items", "key")):
            try:
                n += con.execute(f"SELECT count(*) FROM (SELECT * FROM main.{table} "
                                 f"EXCEPT SELECT * FROM head.{table})").fetchone()[0]
                n += con.execute(f"SELECT count(*) FROM head.{table} WHERE {key} NOT IN "
                                 f"(SELECT {key} FROM main.{table})").fetchone()[0]
            except sqlite3.OperationalError:
                n += 1                                # the columns changed: just say "changed"
        con.close()
    return n


# ---------------------------------------------------------------- sync

def status(repo: Path) -> dict:
    """How far this copy is from GitHub, without changing anything."""
    repo = Path(repo)
    br = branch(repo)
    git(repo, "fetch", "--quiet", "origin")
    behind = int(git(repo, "rev-list", "--count", f"HEAD..origin/{br}") or 0) \
        if has_remote_branch(repo, br) else 0
    since = load_state(repo).get("last_sync", "")
    db_path = repo / DB_NAME
    checkpoint(db_path, cleanup=False)
    local = changed_rows(repo) if db_path.exists() and db_changed(repo) else 0
    return {"behind": behind, "local_changes": local, "last_sync": since or None,
            "branch": br, "foreign_changes": foreign_changes(repo)}


def sync(repo: Path, role: str = "human", since: str | None = None,
         message: str = "Update data", retries: int = 4,
         carry: tuple[str, ...] = ()) -> dict:
    """carry: small files that only the weekly run writes (like the
    government collector's memory); our version simply replaces GitHub's."""
    repo = Path(repo)
    db_path = repo / DB_NAME
    carry = tuple(carry)
    if foreign_changes(repo, carry):
        raise SyncError("Other files in the data folder have unsaved changes: "
                        + ", ".join(foreign_changes(repo, carry)) + ". Commit or undo them first.")
    carried = {name: (repo / name).read_bytes() for name in carry if (repo / name).exists()}
    stamp = db.now()
    since = since or load_state(repo).get("last_sync") or ""
    checkpoint(db_path)
    if db_path.exists():
        shutil.copy2(db_path, repo / BACKUP_FILE)     # safety net while we switch
    empty = {"calls": [], "sources": [], "pages": [], "runs": [], "items": []}
    changes = collect(db_path, since, role) if db_changed(repo) else empty
    br = branch(repo)
    pulled = pushed = False
    applied = {}
    for attempt in range(retries):
        git(repo, "fetch", "--quiet", "origin")
        if has_remote_branch(repo, br):
            before = git(repo, "rev-parse", "HEAD")
            git(repo, "reset", "--hard", "--quiet", f"origin/{br}")
            pulled = pulled or before != git(repo, "rev-parse", "HEAD")
        applied = apply(db_path, changes, role, since)
        checkpoint(db_path)
        for name, data in carried.items():
            (repo / name).write_bytes(data)
        # the Google Sheet's content, whenever the data itself changes
        extra = write_sheet(db_path, repo / SHEET_FILE) if git(repo, "status", "--porcelain", "--", DB_NAME) else []
        git(repo, "add", DB_NAME, *carried, *extra)
        if not git(repo, "status", "--porcelain", "--", DB_NAME, *carried, *extra):
            break                                     # nothing new to send
        git(repo, "commit", "--quiet", "-m", message)
        r = subprocess.run(["git", "-C", str(repo), "push", "--quiet", "origin", f"HEAD:{br}"],
                           capture_output=True, text=True)
        if r.returncode == 0:
            pushed = True
            break
        # someone else pushed in between: go round again on top of theirs
    else:
        raise SyncError("Could not send the data to GitHub after several tries. "
                        f"Your work is safe in {BACKUP_FILE}; try again in a minute.")
    save_state(repo, last_sync=stamp)
    (repo / BACKUP_FILE).unlink(missing_ok=True)
    return {"pulled": pulled, "pushed": pushed, "applied": applied, "last_sync": stamp}


def write_sheet(db_path: Path, path: Path) -> list[str]:
    """The Google Sheet's content, from the merged database. Never stops a sync."""
    try:
        from . import sheet
        con = db.connect(str(db_path))
        try:
            sheet.write_json(con, path)
            con.commit()
        finally:
            con.close()
        checkpoint(db_path)
        return [path.name]
    except Exception as e:                       # the sheet is a view: the data matters more
        print(f"Could not write {path.name}: {e}")
        return [path.name] if path.exists() else []


# ---------------------------------------------------------------- website

def publish_site(db_path: Path, site: Path, frontend: Path,
                 message: str = "Update calls", retries: int = 4,
                 check_sites: int = 0) -> dict:
    """Write the approved calls and the page into the site repository and
    push. The site is fully made from the database, so on a clash we simply
    take GitHub's version and write it again."""
    site = Path(site)
    br = branch(site)
    con = db.connect(str(db_path))
    checked = False
    for attempt in range(retries):
        git(site, "fetch", "--quiet", "origin")
        if has_remote_branch(site, br):
            git(site, "reset", "--hard", "--quiet", f"origin/{br}")
        n = export.export_json(con, str(site / "calls.json"))
        # the list of websites for the Google Sheet; never stops the site itself
        if not checked:
            try:
                rows = websites.build(con, previous=websites.read(site / "websites.csv"))
                if check_sites:
                    websites.check(rows, date.today(), check_sites)
                sites_csv = websites.text(rows)
            except Exception as e:
                print(f"websites.csv not updated: {e}")
                sites_csv = None
            checked = True
        if sites_csv:
            (site / "websites.csv").write_text(sites_csv, encoding="utf-8")
        shutil.copy2(Path(frontend) / "index.html", site / "index.html")
        (site / ".nojekyll").touch()                   # serve files as they are
        git(site, "add", "calls.json", "feed.xml", "deadlines.ics", "index.html", ".nojekyll")
        if sites_csv:
            git(site, "add", "websites.csv")
        if not git(site, "status", "--porcelain"):
            con.close()
            return {"published": n, "changed": False}
        git(site, "commit", "--quiet", "-m", f"{message}: {n} calls")
        r = subprocess.run(["git", "-C", str(site), "push", "--quiet", "origin", f"HEAD:{br}"],
                           capture_output=True, text=True)
        if r.returncode == 0:
            con.close()
            return {"published": n, "changed": True}
    con.close()
    raise SyncError("Could not push the website after several tries; try again in a minute.")
