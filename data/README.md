# data

| File | What it is |
|---|---|
| `sources.csv` | the sites to read (edit in the admin, Sources tab) |
| `golden.csv` | test pages with the right answers, for `run.py evaluate` |
| `opencalls.sqlite` | the database: every call, page, source and run |
| `calls.csv` | export for a spreadsheet (`run.py export`) |
| `eval_results.csv`, `eval_cache/` | results and saved pages of `run.py evaluate` |
| `new_calls.csv`, `seen.json` | the government collector (`collect_overheid.py`) |

Only `sources.csv` and `golden.csv` go to GitHub; the rest stays here.
Close the admin before you copy or move `opencalls.sqlite`.

`settings.env` holds your API key, the AI model and your email address. It
never goes to GitHub. On GitHub the same values are repository secrets.
