# Open calls Gelderland

Reads the websites of cultural institutions, finds open calls, pulls out the
facts with a local AI (Ollama), keeps everything in one database file and
exports it in the columns of the Calls spreadsheet.

```
1 Find pages      sitemap.xml, RSS feed, links on the news page, menu
2 Pick            new or changed? Ollama: "can an artist apply to this?"
3 Fetch politely  robots.txt, 3 s pause per site, only if changed
4 Clean to text   Crawl4AI drops menus and footers; PDFs read with pypdf
5 Extract         Crawl4AI splits long pages into chunks, Ollama fills the form
6 Check, dedupe   real dates, past = Closed, old pages flagged, one row per call
7 Store, export   data/opencalls.sqlite  ->  data/calls.csv  ->  your spreadsheet
```

Steps 4 and 5 run on Crawl4AI by default. The older builtin engine
(trafilatura + one Ollama question per page) is still there: set
`EXTRACT_ENGINE = "builtin"` in `pipeline/config.py`. The builtin engine only
reads the first 12,000 characters of a page; Crawl4AI reads all of it.

```
opencalls/
  Start admin.bat     double-click: the admin in your browser (Windows)
  README.md           this file
  run.py              the program (all commands below)
  requirements.txt    the Python packages it needs
  collect_overheid.py government open-data collector (subsidy rounds)
  admin/              the admin page and its server
  frontend/           the public website
  pipeline/           the seven steps, one file each; settings in pipeline/config.py
  data/               your data: opencalls.sqlite, sources.csv, golden.csv, exports
  logs/               what the scripts and the admin printed
  windows/            setup and check scripts for Windows
  tests/              tests with a fake website and a fake Ollama
  templates/          starting files for the GitHub data and site repositories
  .github/workflows/  the daily run on GitHub
```

Only `data/sources.csv` and `data/golden.csv` go to GitHub; the database,
exports and logs stay on your computer (and the database in the private data
repository).

## Set up (once)

**Windows:** double-click `windows\setup.bat`. It installs Python, Git, Ollama
and the model if they are missing, installs the packages into `.venv\`, runs
the tests and lets the AI read one real page. Everything it does is in
`logs\setup-log.txt`. Then double-click `Start admin.bat`.

Checks, when something is off:

| Script | What it does |
|---|---|
| `windows\check-crawl4ai.bat` | one real page through Crawl4AI, with what the model answered |
| `windows\check-ollama.bat` | whether the model runs on the graphics card or the processor |
| `windows\compare-models.bat` | small models side by side on the test pages: found, right, time |

**By hand (Mac, Linux, Windows):**

1. Python 3.10 or newer (Crawl4AI needs it).
2. `pip install -r requirements.txt` (Crawl4AI, trafilatura, pypdf)
3. Install Ollama (ollama.com), then `ollama pull llama3.1`. Keep the Ollama
   app open while the program runs. Using another model? Set `OLLAMA_MODEL`
   in `pipeline/config.py`.
4. In `pipeline/config.py`, put your email in `CONTACT`. It is sent with every
   request so a site knows who is reading.
5. In `data/sources.csv`, check the rows with `url_checked` = `no`: open them
   in a browser and paste the institution's news or agenda page.

## Use

    python3 run.py try https://www.coda-apeldoorn.nl/nieuws/41/open-call-coda-paper-art-2027
        test one page: shows the clean text and what the AI makes of it

    python3 run.py try <url> --engine both
        the same page through Crawl4AI and the builtin engine, side by side

    python3 run.py run                    read all active sources
    python3 run.py run --source "Go Short"   just one

Each run writes `data/calls.csv`. The first run takes longest: the AI judges every
page from the last 180 days. After that only new or changed pages are read.

## The admin page (`run.py admin`)

The easiest way to work with everything: one page on your own computer.

    python3 run.py admin

Then open **http://127.0.0.1:8000/admin** (the public site is at
http://127.0.0.1:8000/). Stop with Ctrl+C.

- **Review**: new calls one by one, open ones with the soonest deadline first.
  The form on the left, the page text on the right with the deadline and the
  evidence sentence highlighted. Fix a field, then Approve or Reject.
  Keys: `J` next, `K` previous, `A` approve, `R` reject, `S` save.
  Rows marked *check* need a closer look (deadline not on the page, low AI
  confidence, old page, deadline changed).
- **Sources**: every site with its health (ok, new, warning, broken, paused),
  pages found, calls and last run. Switch a source on or off, mark it as a
  JavaScript site, change its address, or add a new one. A source that finds
  nothing three runs in a row is marked broken.
- **Runs**: start a run and follow it live; keep reviewing meanwhile. The
  history shows every run per source.
- **Update website** writes `frontend/calls.json` with the approved calls.
  The public site on this server always shows the approved calls live.

`data/sources.csv` fills the source list the first time. After you change a source
in the admin, the admin's version wins.

It only listens on 127.0.0.1, so nobody else on your network can open it. To
also ask for a password: `ADMIN_PASSWORD=yourpassword python3 run.py admin`
(Windows: `set ADMIN_PASSWORD=yourpassword` first). The public site never
needs the password.

## How good is it? (`evaluate`)

`data/golden.csv` is a test set: real pages with the right answer. `evaluate` runs
them through steps 2–6 and scores the result.

    python3 run.py evaluate
    python3 run.py evaluate --engine both --models llama3.1,qwen2.5:7b,gemma3

You get a table per engine and model:
- **calls found**: pages with a call where the right call was found
- **deadline right**: of those, how often the exact deadline is right
- **false alarms**: pages with nothing to apply for where it still found a call
- **s/page**: speed on your computer
- plus how often step 2 judged a page right, and how often the date check
  caught a deadline that is not on the page

Details per page go to `eval_results.csv`. Pages are downloaded once into
`data/eval_cache/`, so trying five models does not hit the sites five times
(`--refresh` downloads them again).

**First check data/golden.csv yourself.** I filled it from research: open each
page, confirm `expect` and `deadline`, fill in the `?` deadlines and set
`checked` to `yes`. The scores are only as good as this file. Aim for 20–30
pages, including a few with nothing to apply for, and add every page the
pipeline gets wrong in real use: that is how it gets better over time.

Deadline column: `YYYY-MM-DD`, `none` (page gives no full date), or `?`
(unknown: not scored).

## The date check

Every deadline the AI gives is looked up in the page text, in Dutch, English
and numeric notations ("1 juli 2027", "July 1st, 2027", "01-07-2027", ...).
- not on the page at all: status becomes `Check`, with a note
- only day and month on the page: a note that the AI added the year

## Review, then the spreadsheet

Every new row has `Review` = `New`. Open `data/calls.csv`, set `Review` to
`Approved` or `Rejected`, save, then:

    python3 run.py review data/calls.csv

Your decisions stay. If a site later changes a deadline, that row goes back
to `New` with a note. `python3 run.py export --new` gives only rows to review.
Paste or import `data/calls.csv` into the Calls tab (the extra `Review` and `Key`
columns can sit at the end).

Government rounds: run `python3 collect_overheid.py`, then
`python3 run.py import data/new_calls.csv`.

## The website prototype (`frontend/`)

`frontend/index.html` is a first version of the public site: calls grouped
by deadline month, with filters for type and entry fee, search, a days-left
status, saved calls, and a credit to the source on every call.

    python3 run.py export --json                 approved rows -> frontend/calls.json
    python3 run.py export --json --include-new   preview, also rows not reviewed yet
    python3 -m http.server -d frontend           then open http://localhost:8000

Without `calls.json` next to it, the page shows built-in example data.

## Sites built with JavaScript

If `try` shows almost no text for a page you can read in your browser, the
site builds its content with JavaScript. Set `js` to `yes` for that source and
install Crawl4AI's browser once: `crawl4ai-setup`. Test with
`python3 run.py try <url> --js`.

## Run it every day

On your own computer: `crontab -e` (Mac, Linux) with
`0 7 * * * cd /path/to/opencalls && python3 run.py run`, or Task Scheduler on
Windows. Or let GitHub do it for free, below.

## Run it on GitHub

**The short way (Windows):** double-click `windows\use-claude.bat` (your Claude key,
tested on the 11 test pages), then `windows\put-online.bat`. It signs you in to
GitHub in your browser, makes the three repositories below, uploads the code,
your data and the website, asks for one token, sets every setting and starts
the first run. Safe to run again. After that, `Start admin.bat` syncs with
GitHub by itself.

Three repositories:

| Repository | Visibility | What is in it |
|---|---|---|
| `opencalls` | public | this code, and the daily run (`.github/workflows/run.yml`) |
| `opencalls-data` | **private** | the database, `sources.csv`, the review issue |
| `opencalls-site` | public | the website, on GitHub Pages |

The code is public because GitHub's machines are free for public repositories.
The data stays private: it holds the text of every page read and calls nobody
approved yet. The website only ever gets approved calls.

```
Every day 05:17 UTC   daily run (code repo, GitHub machine, Claude Haiku)
                        reads the sources -> saves in opencalls-data
                        -> updates the issue "Review new open calls"
                        -> refreshes opencalls-site (deadlines that passed close)
                        -> Mondays: the weekly email, when the mail settings are there

Your laptop    Start admin.bat (uses ../opencalls-data and ../opencalls-site)
                 Get latest data  <- opencalls-data
                 Publish          -> opencalls-data and opencalls-site

Your phone     tick calls in the review issue, close it
                 -> apply-review.yml approves them and refreshes the site
```

You and the daily run can work at the same time. Your decisions and the
fields you edited always win; the run never undoes them. Only a changed
deadline sends an approved call back to review.

### Set up by hand (what put-online.bat does)

1. **Create the three repositories** on GitHub (`opencalls` public,
   `opencalls-data` private, `opencalls-site` public), and push this folder to
   `opencalls`.
2. **Fill the data repository** with what is in `templates/data-repo/`
   (including the hidden `.gitignore` and `.github/`), plus `data/sources.csv`
   and `data/opencalls.sqlite` if you have one.
3. **The site repository** starts with `templates/site-repo/README.md`,
   `frontend/index.html` and an empty `.nojekyll`. Turn on Settings > Pages >
   Deploy from a branch > `main`, folder `/ (root)`.
4. **One token**: github.com > Settings > Developer settings > Fine-grained
   tokens. Repository access: only `opencalls-data` and `opencalls-site`.
   Permissions: Contents *read and write*, Issues *read and write*. Note the
   expiry date in your calendar: when it runs out, the daily run stops.
5. **In `opencalls`** (Settings > Secrets and variables > Actions):
   variables `DATA_REPO` = `you/opencalls-data`, `SITE_REPO` = `you/opencalls-site`,
   `AI_MODEL` (default `anthropic:claude-haiku-5-5`), `SITE_URL`; secrets
   `DATA_REPO_TOKEN` and `SITE_REPO_TOKEN` (the same token twice is fine),
   `ANTHROPIC_API_KEY` and `CONTACT_EMAIL`. For the weekly email also
   `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `DIGEST_FROM` and
   `DIGEST_TO` (addresses, comma-separated).
6. **In `opencalls-data`**: variables `CODE_REPO` = `you/opencalls`,
   `SITE_REPO`; secret `SITE_REPO_TOKEN`.
7. **Try it**: Actions > Daily run > Run workflow. You can fill in one source
   name to test with a single site.
8. **On your laptop**, clone the data and site repositories next to this
   folder; `Start admin.bat` then uses them:

        git clone https://github.com/you/opencalls-data ../opencalls-data
        git clone https://github.com/you/opencalls-site ../opencalls-site

### Day to day

- The admin syncs when it starts. The line at the top says when GitHub has
  newer data or you have unpublished changes.
- **Get latest data** takes in the latest daily run. Unsaved typing in the
  open call is lost, so save first.
- **Publish** sends your decisions and edits to `opencalls-data` and puts the
  approved calls on the website, which is online a few minutes later.
- **Review issue**: tick, then close. Tick the last box to reject the rest.
  Close as *not planned* to change nothing. Calls you already decided in the
  admin are left alone. Fixing a field is only possible in the admin.
- Edit `sources.csv` in the admin (Sources tab), not by hand in the data
  folder: the sync refuses to run while other files there have changes.
- A wrong sync is never fatal: before every sync your database is copied to
  `.sync-backup.sqlite`, and every version is in the data repository's history.

### Good to know

- A job on GitHub stops after 6 hours. The reading step stops at 5 hours, and
  everything found until then is still saved.
- GitHub switches off schedules in repositories without activity for 60 days;
  the last step of the daily run switches it on again, so it keeps going.
- With a local model (`AI_MODEL` = e.g. `gemma3:4b`) every run downloads Ollama; the model itself is kept between runs. Slow on GitHub's machine: Claude is the default.
- A run started in the admin on your laptop also works: Publish sends its
  calls, pages and history along.
- `run.py sync`, `publish`, `report` and `apply-issue` are what the workflows
  use; you can also run them by hand.

## Settings worth knowing (`pipeline/config.py`)

| Setting | Default | Meaning |
|---|---|---|
| `LASTMOD_DAYS` | 180 | ignore pages unchanged for longer |
| `MAX_PAGES_PER_SOURCE` | 25 | most pages opened per site per run |
| `DELAY_SECONDS` | 3 | pause between requests to one site |
| `LOW_CONFIDENCE` | 0.5 | below this a row gets a warning |
| `EXTRACT_ENGINE` | crawl4ai | or `builtin` |
| `C4A_CHUNK_TOKENS` | 1500 | piece size per Ollama question; lower if your model misses things |

These can also be set as environment variables (the daily run does):
`OLLAMA_MODEL`, `OLLAMA_URL`, `CONTACT`, `DELAY_SECONDS`,
`MAX_PAGES_PER_SOURCE`, `AI_TIMEOUT_SECONDS`, `EXTRACT_ENGINE`.

## Tests

    python3 tests/test_pipeline.py    whole pipeline, fake site + fake Ollama
    python3 tests/test_dates_eval.py  date check and evaluation
    python3 tests/test_admin.py       admin: run button, review, sources, password
    python3 tests/test_collect.py     government collector
    python3 tests/test_sync.py        GitHub setup: sync, clashes, review issue, publish
