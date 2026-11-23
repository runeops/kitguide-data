# Waypoint

Private development repo for Waypoint, Nathan's World of Warcraft: Forever character coach. Advice and tracking only; it never plays the game.

The working agreement for any agent (Claude Code, Codex, or otherwise) is in [WAYPOINT.md](WAYPOINT.md). Read that first.

## Layout

- `WAYPOINT.md` — model-agnostic spec, hard rules, data sources, report format
- `scripts/blizzard_pull.py` — daily Blizzard Profile API pull
- `scripts/write_snapshots.py` — one-shot SavedVariables snapshot import (23 Nov 2026); not a general tool
- `routines/` — saved prompts for the daily report and the official news digest
- `db/schema.sql` — SQLite schema for `waypoint.db` (no row data)
- `addons.md`, `legacy.md`, `notes/` — addon audit and Legacy challenge notes
- `docs/operations.md` — Armory, API, and auction-house research notes
- `pc/` — read-only PC scan notes and the installed-addon list
- `journey/timeline.md` — screenshot-journey highlights (OCR indexes are not in git)
- `tests/` — offline unit tests for the scripts

Live data (`waypoint.db`, `raw/`, `history/`) stays on the bot's box and is gitignored. Forever-Addon-Steward and Addonwell live on Nathan's PC; this repo only points at them.

## Run the Blizzard pull

First time on a fresh checkout, create an empty database from the schema (it never ships with rows):

```bash
sqlite3 waypoint.db < db/schema.sql
```

Exit status is non-zero when no character could be pulled or any pull failed with something other than a 404.

Needs a Blizzard developer client (client-credentials grant). Export the id and secret in the environment; never put them in a file in this repo.

```bash
export BLIZZARD_CLIENT_ID="…"
export BLIZZARD_CLIENT_SECRET="…"
pip install requests   # first time
python3 scripts/blizzard_pull.py
```

Optional: pass character slugs to limit the pull, `--no-db` to skip database writes, or `--date YYYY-MM-DD` to name the raw folder.

Output goes to `raw/blizzard-api/<date>/` (gitignored) and, unless `--no-db` is set, new rows in `waypoint.db` with `source='blizzard-api'`. The script never prints, logs, or stores the secret or the access token.

Characters under level 10 return 404. That is expected on Forever.

## Tests

Offline, no network, no secrets, never touches the live `waypoint.db`:

```bash
python3 -m unittest discover -s tests
```

For a live dry run that cannot write to the database, add `--no-db` (it opens `waypoint.db` read-only, or skips it if missing).

## Companion export

`python3 scripts/export_companion.py` writes a deterministic JSON read model to `companion/latest.json` (gitignored). The schema is `companion/schema/v1.json`. The daily pull writes this file after it commits. See `companion/README.md`.

Guildmates are stored with level, class, professions, last login, item level, and Onyxia attunement progress only. The pull fetches completed quests for them solely to score the Onyxia chain; the rest of the quest list is discarded and is not written to raw files or the database. Attunement quest ids live in `scripts/onyxia_attunement.py` and are currently unverified Forever ids (Classic ids, plus Forever community id 98325 for Blood and Thunder).

