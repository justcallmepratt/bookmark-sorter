# Bookmark Sorter

A Claude skill and a Python command-line tool that sort, dedupe and rebuild a browser bookmarks
export. Export in, clean export out, with a log of every change. Never deletes.

[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)

## Data and privacy

- **What it reads:** a bookmarks export file (`bookmarks.html`) that you give it. Titles, URLs and
  folder names only; it does not open the pages.
- **What it changes:** nothing in your browser. It writes a new export file for you to import.
- **What goes to Claude:** when used as a skill, bookmark titles and site names are read by Claude
  so it can judge where each link belongs. The script alone sends nothing anywhere.
- **What it stores:** `bookmark_decisions.json`, a local file that remembers where each link was
  filed so the next run only looks at new links. It is git-ignored, as are exports and logs.
- `checklinks` is the only command that uses the network: it requests each bookmarked URL.

## What and why

Keyword sorting misfiles thousands of links ("chair" matches "hair"; a PC "case" lands under tool
cases). This tool keeps the mechanical work in a tested script and leaves only the judgement, where
does this link belong, to a model that must pick from your existing folders.

| Step | Who does it |
|---|---|
| Parse the export, find duplicates and catch-all folders | script (`profile`) |
| Split links into review batches with the list of allowed folders | script (`batches`) |
| Decide which links are misfiled and where they go | Claude, one agent per batch |
| Validate and apply moves, set duplicates aside, clean tracking junk, write the new file | script (`build`) |
| Prove no original link was lost | script (`verify`) |

Duplicates are matched by an identity key, not the raw URL: scheme, `www`, trailing slash and
listed tracking parameters are ignored, and Amazon products, YouTube videos, Reddit posts, GitHub
repos and Google searches are matched by their IDs. Riskier matches (letter case in the path, mobile
hosts) are only reported. A copy on the bookmarks toolbar and a copy in the library are both kept.

**Status:** used once on a real Chrome export of 21,745 links in December 2026: about 5,000 links
moved, 115 duplicates set aside, no link lost. The dead-link checker has not been tested against
live sites.

## Quick start

```sh
S=skill/bookmark-organizer/scripts/bookmarks.py
python3 $S profile bookmarks.html
python3 $S batches bookmarks.html --out work --cache bookmark_decisions.json
# Claude (or you) writes work/moves/*.json from the batches; see references/audit-brief.md
python3 $S build bookmarks.html --out bookmarks_new.html --moves "work/moves/*.json" \
  --cache bookmark_decisions.json --log change_log.csv --clean-urls
python3 $S verify bookmarks.html bookmarks_new.html
```

With Claude: package `skill/bookmark-organizer` as a `.skill` file and add it, or open this repo in
Claude Code and ask it to follow `skill/bookmark-organizer/SKILL.md` on your export.

Importing adds the new file beside your existing bookmarks. For one clean set, keep the original
export as a backup, delete the current bookmarks, then import.

## Run it locally

Needs Python 3.11 or later (CI uses 3.12) and `make`; nothing to install.

```sh
make verify   # the same check CI runs
make help     # list targets
```

## Testing and quality

```sh
make verify
```

Fourteen unit tests cover URL identity, how links are read from the export (a query such as
`&currency=USD` must not turn into a currency sign), move validation, toolbar fencing, dedupe, pins,
merging and verification. CI ([`tests.yml`](.github/workflows/tests.yml)) runs them on every push and pull
request. Python standard library only; no dependencies.

## Architecture

One standard-library Python script, `bookmarks.py`, holds every mechanical step as a subcommand (`profile`, `batches`, `build`, `verify`, `checklinks`). `SKILL.md` tells Claude when to run each one and keeps the model to a single job: choosing a folder from the list the script allows. The script validates every proposed move before applying it, so a bad proposal is rejected and logged, not applied.


| Feature | File |
|---|---|
| Workflow Claude follows | [`SKILL.md`](skill/bookmark-organizer/SKILL.md) |
| All commands | [`bookmarks.py`](skill/bookmark-organizer/scripts/bookmarks.py) |
| URL identity and link cleanup | `url_key`, `clean_url` in `bookmarks.py` |
| Brief for one review agent | [`audit-brief.md`](skill/bookmark-organizer/references/audit-brief.md) |
| Why it is built this way, and the tools surveyed | [`design-notes.md`](skill/bookmark-organizer/references/design-notes.md) |

## Limitations and what's next

- Sorting quality depends on the reviewing model; read a sample of the change log.
- It works on export files only. It does not write into the browser or its sync.
- Redirects and page content are not used to find duplicates.
- Next: test the dead-link checker on live sites; a small learned classifier trained on the
  decisions file to make very large re-runs cheaper.

## Licence

MIT. See [LICENSE](LICENSE).
