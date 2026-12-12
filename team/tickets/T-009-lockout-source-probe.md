Tracker: (Waypoint opens the GitHub issue)

# T-009 Lockout source probe for `weekly_items` (owner: Ledger) — opened 2026-11-27 13:30 CT

Goal: before raids open on Dec 9, 2026, `weekly_items` must say which of these is true for each of the owner's characters: a raid lockout, no lockout, no writer has run, or the source is unavailable. Today `weekly_items.entries` is empty, so "no writer" and "no lockout" look the same (roadmap, "Lockout source check").

Branch: `ledger/t-009-lockout-source-probe` from `origin/main` (`e9fe2e7`). Worktree `/workspace/waypoint-wt/ledger-t009`.

## Probe findings (2026-11-27, read-only)

Observation: the daily Blizzard pull of 2026-11-27 09:29:30 CT (`raw/blizzard-api/2026-11-27/`, same result every day Nov 23–27). That pull already fetches `encounters`, `encounters/dungeons`, and `encounters/raids` for the owner's characters with an app token (`profile-forever-us`). No new API call was made for this ticket. The Blizzard client id and secret were not in this session's environment, and nothing went looking for them.

| Path (`/profile/wow/character/{slug}/…`) | HTTP | Body |
| --- | --- | --- |
| `encounters` | 200 | `_links`, `character`, plus links to `dungeons` and `raids` |
| `encounters/dungeons` | 200 | only `_links` (not even `character`) |
| `encounters/raids` | 200 | `_links` and `character`; **no `expansions` key** |
| any of them, under level 10 or hidden | 404 | — |

- Rosandale (level 49) has `Total 5-player dungeons entered` 30, 15 named dungeon boss kills, and `Total 10-player raids entered` 2 in `achievements/statistics`. Even so, `encounters/dungeons` is empty for him. On Forever this endpoint family answers but does not record completions yet. An empty `encounters/raids` therefore proves nothing about lockouts.
- Community sources agree. The `@pinta365/blizzard-api` Forever types (JSR, 0.8.7) say that `expansions` is absent when a character has completed no raids, "so far that is every character, even at 60". wowdb.dev's Forever API page (checked 2026-11-23) lists the encounters paths as "Works" and `/data/wow/journal-instance/index` as "Empty". The api.ulminia.net monitor shows the three paths `ok`, which means they answer, not that they hold data.
- `encounters/raids` is a completion record (`completed_count`, `last_kill_timestamp` per boss), not an instance save. Even when it fills, it only shows a lockout if a kill falls after the current weekly reset. Forever's US raid reset day and hour are not in an official source (Dec 9 is a Wednesday; roadmap).
- Other sources checked: no installed addon saves raid lockouts (`waypoint/sv_characters.py`; Polestar reads `GetSavedInstanceInfo` live only). The Warcraft Forever MCP docs cover talents, items, recipes, and catalogs, with no lockouts. Wayscribe (T-007) records sessions and skill-ups, not saves. The owner's PC was not inspected for this ticket.

Conclusion: no verified Forever lockout source exists today. The writer records every character as `unavailable` (`links_only`) until the endpoint returns `expansions`. Real `locked` and `no_lockout` rows have to wait for an observation after raids open.

## Scope
1. `python3 -m waypoint.lockouts --raw raw/blizzard-api/<date> [--db waypoint.db] [--reset-start "YYYY-MM-DD HH:MM"] [--json]`: offline and deterministic. It reads a pull folder's `summary.json` and each the owner character's `encounters_raids.json`. It never reads guildmates. It makes no network calls and handles no tokens.
2. Per-character status:
   - `unavailable` + reason: `not_fetched`, `file_missing`, `character_not_found` (profile 404), `http_<code>` (including a 404 on `encounters/raids` alone), `unparseable`, `links_only` (200 without `expansions`, the Forever behavior today), `malformed` (wrong types; a missing or empty `expansions` / `instances` / `modes` / `encounters` list; a kill without a valid epoch-ms timestamp; a timestamp outside 2020–2100 or after the pull), or `reset_schedule_unknown` (kills exist but no `--reset-start` was given; the kills are still listed).
   - `no_lockout`: a complete `expansions` tree (at least one encounter) with no kill (`no_kills_recorded`), or no kill on or after `--reset-start` (`no_kill_since_reset`).
   - `locked`: there are kills on or after `--reset-start`. Each lockout carries instance, mode, encounter names, and the last kill in CT.
   - `--reset-start` must be a real, unambiguous CT time (not in the spring-forward gap or the repeated fall-back hour), and the pull must be inside that reset week: `reset_start <= pulled_at_ct < reset_start + 7 days`, else exit 2. `pulled_at_ct` must be a real `YYYY-MM-DD HH:MM:SS`.
3. With `--db`: append one `weekly_status` row per the owner character with `item='raid_lockouts'`. `reset_week` is the reset date or `unknown`. `recorded_at` is the pull's `pulled_at_ct`. `detail` is sorted JSON with `writer`, `source`, `observed_at_ct`, `reason`, `http_status`, `kills_total`, and `lockouts`. The write is one `BEGIN IMMEDIATE` with `INSERT … WHERE NOT EXISTS (character_id, item, recorded_at, reset_week)`, so a plain re-run appends nothing, while re-running the same pull with a corrected `--reset-start` appends the corrected row (the export takes the newest row per character). Characters are matched only to `owner='the owner'`, region `us` rows. A slug with no such row, or more than one, is warned about and not written (never seeded). `--db` goes through the same credential-path refusal as `--raw` before sqlite opens it. The database is never created and has no schema change.
4. Companion export schema v3 (`companion/schema/v3.json`) is v2 plus a required `weekly_items.lockouts` with `status` (`no_writer` | `unavailable` | `no_lockout` | `locked`), `writer`, `source`, `observed_at_ct`, `reset_week`, and `characters[]`. Each of the owner's characters' newest row counts (`recorded_at`, then id). A character missing from the newest observation (a partial pull) is `unavailable` / `stale`, so it cannot be hidden. A row that is not a well-formed `waypoint.lockouts` record (writer, string reason consistent with the status, lockout items of the v3 shape, `locked` with lockouts, `no_lockout` without) is `unavailable` / `bad_detail` (`bad_status` for an unknown status), and `writer` / `source` come only from well-formed rows. The top-level status follows `locked` > `unavailable` > `no_lockout`, so `no_lockout` appears only when every character in that observation is `no_lockout`. With no `raid_lockouts` rows the status is `no_writer`.
5. Exit codes: 0 ok; 2 input failure (missing or bad folder or summary, a slug that is not `a-z0-9` with single hyphens, a bad or out-of-week `--reset-start`, a credential-looking `--raw` or `--db` path); 3 database append failed (missing, locked, or no `weekly_status`), nothing appended.

## Out of scope
New API calls in `blizzard_pull.py` (it already fetches `encounters/raids`). Guessing a reset day or hour. Inferring lockouts from `achievements/statistics` boss-kill counters (possible follow-up: `last_updated_timestamp` shows a kill, not a save). Wiring into the daily routine (Waypoint's job after merge). Daily snapshot contract changes (T-008 covers raid readiness). Companion UI.

## Acceptance criteria
- Tests first, sanitized fixtures only: a recorded links-only shape and synthetic shapes with kills and with zero kills. Temp databases only. No network.
- `links_only`, 404, HTTP errors, unparseable bodies, malformed bodies, and kills without a reset schedule are never `no_lockout`.
- `no_writer` / `unavailable` / `no_lockout` / `locked` are distinct in `weekly_items.lockouts.status`, and the export validates against `companion/schema/v3.json`.
- Full suite passes in `/workspace/venvs/waypoint-test`, on system python3, and in the Python 3.12 PC subset. The PC bundle is unchanged (`build_pc_bundle.py --check`).

## Data and safety rules
The owner's PC is not touched. Never open credential or config files (`auth.json`, `Config.wtf`, `config-cache.wtf`, `.codex`, `cap_sid`, `.sandbox-secrets`). Never print, log, or write `BLIZZARD_CLIENT_ID`, `BLIZZARD_CLIENT_SECRET`, or a token (this module uses none of them). No real account ids, GUIDs, or hostnames in fixtures. `waypoint.db` is append-only and is never passed to a CLI or model. Guildmates: never read or stored by this module. No gameplay automation.

## Rollout notes for Waypoint (after merge)
- Daily, after `scripts/blizzard_pull.py`: `python3 -m waypoint.lockouts --raw raw/blizzard-api/$(date +%F) --db waypoint.db`, then re-run `scripts/export_companion.py` (the pull's own export runs before this writer). A non-zero exit doesn't block the report; say "lockouts unavailable".
- Report `unavailable (links_only)` as "lockout source not available on Forever yet". Never report "0 lockouts".
- Once the first raid week has a cited reset day and hour, pass `--reset-start` and re-check the first observation in which `expansions` appears.

## Follow-ups from Sentinel's review (2026-11-27, not in this ticket)
- m6: `blizzard_pull.py` records status 200 but only saves a body that parsed, and reuses the dated folder, so a same-day re-pull with a bad body could leave the earlier file under the later `pulled_at_ct`. Producer-side fix (save or delete on every fetch).
- m9: `raid_lockouts` details will hold boss names and kill times once Forever fills the endpoint. The 30-day cleanup does not condense `weekly_status`; decide retention before raids open on Dec 9. `latest.json` also grows by one entry per character per day (no week filter).
- m10: `WAYPOINT.md` (companion schema v1) and `docs/roadmap.md` ("a v2 file") are Waypoint's to update.

## Review
Sentinel cross-model review (Fable + Astra) of the PR. Waypoint then sends the owner a card: merge / changes / drop. Only the owner merges. No force-push or history rewrite. Ledger leaves pushing the branch to Waypoint.
