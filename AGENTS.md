# Agent instructions

bookmark-sorter: a Claude skill (`skill/bookmark-organizer/SKILL.md`) and its helper script
(`skill/bookmark-organizer/scripts/bookmarks.py`). [README.md](README.md) has the full picture.

## Checks

```sh
make verify
```

CI (`.github/workflows/tests.yml`) runs the same target on every push and pull request.

## Rules

- **The repo is public.** Never add an email address, phone number, home address, real exports,
  inventories, journals or decision files. `.gitignore` lists the local data files; keep it current.
- **Never deletes.** The tool moves and sets aside; do not add a path that deletes, trashes or
  overwrites the user's data.
- **Standard library only.** No third-party dependencies.
- **Tests:** every fix or feature comes with a unit test next to the script (`test_*.py`).
- **README:** update it in the same change when commands, behaviour, tests or limitations change.
- **Commits and PR titles:** `type(scope): imperative summary`, 72 characters or fewer. Work on a
  branch and open a pull request; do not push to `main` directly.
