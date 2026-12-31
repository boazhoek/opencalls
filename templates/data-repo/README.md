# Open calls Gelderland: data (private)

This repository holds the data. Keep it **private**: it contains the text of
every page the pipeline read, and calls nobody has reviewed yet.

- `opencalls.sqlite`: the database (calls, pages, sources, runs). Written by
  the daily run in the code repository and by the admin on your computer.
- `sources.csv`: the sites to read. Edit it here or in the admin.
- `overheid-seen.json`: which government publications were already seen.
- `.github/workflows/apply-review.yml`: closing the review issue approves the
  ticked calls and updates the website.

## Reviewing on your phone

Every day the daily run opens (or updates) the issue **Review new open
calls**. Tick the calls that may go on the website and close the issue.
Tick the last box to reject everything you did not tick. Close the issue as
**not planned** to leave everything as it is.

Calls you already decided in the admin are left alone.
