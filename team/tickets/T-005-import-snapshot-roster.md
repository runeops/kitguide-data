Tracker: https://github.com/runeops/waypoint/issues/5

# T-005 Import the daily PC snapshot into waypoint.db and seed Garanley and Norordale (owner: Ledger) — opened 2026-11-23 14:10 CT

Goal: each day's v3 PC snapshot (`snapshots/<date>.json`) is imported into `waypoint.db` as append-only snapshot rows, and Arbrook Garanley and Arbrook Norordale are seeded in `characters` so `scripts/blizzard_pull.py` includes them. A 404 for a character under level 10 is expected, not a failure. Prefer one roster source of truth: consider making `blizzard_pull` read `config/tracked_characters.json`.

Why: the 2026-11-23 integration audit found the DB a day behind the PC. Wayscribe/addon data on the PC already showed Rosanbrook past level 1, but `characters`/`snapshots` still had the older pull, because nothing loads `snapshots/<date>.json` back into the DB. `characters` as of 2026-11-23 2:08 PM CT has Rosandale, Selorbrook, Rosanbrook, deleted Quillmere, and guildmates — not Garanley or Norordale. `blizzard_pull.default_targets` selects every US row in `characters`, so those two alts are never pulled. `config/tracked_characters.json` (T-003) already lists all five of the owner's current roster (Rosandale, Selorbrook, Rosanbrook, Garanley, Norordale; not Quillmere or Tavrin Hollowfen).

Branch: `ledger/t-005-import-snapshot-roster` from current main. Worktree under `/workspace/waypoint-wt/` (not the shared main checkout).

## Scope
1. A deterministic importer, e.g. `python3 -m waypoint.import_snapshot --date YYYY-MM-DD` (or a `scripts/` entrypoint), reads `snapshots/<date>.json`, validates it as daily-snapshot v3, and appends one `snapshots` row per character (`source` e.g. `daily-snapshot` or `pc-snapshot`; `taken_at` derived from the snapshot date in America/Chicago; `level`, `ilvl`, `gold_copper`, `professions_json`, `gear_json`, and the rest in `extra_json` including `tracked_items` and `played_seconds`). Idempotent: a second run for the same date + source + character refuses to write duplicate rows and exits 0 or a documented non-zero without mutating existing rows (same spirit as `scripts/write_snapshots.py`).
2. `pc_status=no_data` or an empty `characters` array writes no character snapshot rows and does not invent values; exit clearly (and still allow the seed in scope 3 to run if those rows are missing).
3. Seed `characters` if missing: Arbrook Garanley (Skyborne Hunter, Alliance, owner the owner) and Arbrook Norordale (Human Paladin, Alliance, owner the owner), matching WAYPOINT.md. Do not insert Tavrin Hollowfen. Do not re-create or "undelete" Quillmere; the existing history row stays, unused as a pull target if the roster is the source of truth.
4. `scripts/blizzard_pull.py` includes the two seeded alts on a default run. Under level 10 (or privacy-hidden) returns 404; record that briefly and continue, no error. Consider reading `config/tracked_characters.json` (with `--tracked-characters PATH` for tests) for the owner's roster so the pull and the PC snapshot share one list. If you do that: still pull guildmates (`owner='guildmate'` and/or the guild roster) as today; a character in `characters` but not in the roster and not a guildmate (Quillmere) is not a default target. Do not delete character or snapshot history.
5. `--no-db` behavior of `blizzard_pull` is unchanged. Schema of `snapshots/<date>.json` is not bumped unless import truly cannot work from v3 as written.

## Out of scope
Changing the daily report routine prompt (Waypoint does that after merge). Parsing Wayscribe journals (T-007, deferred). Fetching auction prices (T-004). Rewriting or deleting existing `characters` / `snapshots` / `journey_summaries` rows. Writing anything on the owner's PC. Starting a live Blizzard pull as part of this ticket's tests.

## Acceptance criteria
- Test first; deterministic scripts; unit tests use a temp DB and synthetic v3 snapshot fixtures only (fake names like "Testa Banker", fake GUIDs; no real player names, GUIDs, or machine identifiers).
- Tests: import writes append-only rows with the expected fields; a second import of the same date does not duplicate or modify rows; `no_data` / empty characters writes no snapshot rows; seed inserts Garanley and Norordale once and is a no-op if they already exist; `default_targets` (or the tracked-characters equivalent) includes them and excludes a deleted-character history row; a mocked 404 for an under-10 target is treated as expected (not a failure) and does not write a fake level.
- Full suite passes in `/workspace/venvs/waypoint-test` and on system python3.
- Worklog line with the result.

## Data and safety rules
Read-only on the owner's PC (import reads `snapshots/<date>.json` already on the box, never the WoW folder). Never open credential/config files (`auth.json`, `Config.wtf`, `config-cache.wtf`, `.codex`, `cap_sid`, `.sandbox-secrets`). Never print, log, or write `BLIZZARD_CLIENT_ID` or `BLIZZARD_CLIENT_SECRET`, or the access token (`blizzard_pull` already follows this; tests must not weaken it). `waypoint.db` is append-only: no UPDATE/DELETE of snapshot or character history; seed is INSERT-if-missing only. Prices, if touched at all, are us-111 only (this ticket should not write `ah_prices`). No secrets or `waypoint.db` to any CLI or model. No gameplay automation. Forever rulesets, not realms (character path `{first}-{surname}`). Guildmate data stays public-only.

## Review
Sentinel cross-model review (Fable + Astra) of the PR. Waypoint then sends the owner a card: merge / changes / drop. Only the owner merges. No force-push or history rewrite. Ledger leaves pushing the branch to Waypoint unless the owner has approved a push.
