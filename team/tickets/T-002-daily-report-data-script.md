Tracker: https://github.com/runeops/waypoint/issues/2

# T-002 Script the daily report's data gathering (owner: Ledger) — opened 2026-11-23 10:28 CT
Goal: the wow-forever-daily-report routine should run one command that produces a validated JSON snapshot; the model only writes the short summary.

## Scope (in priority order)
1. SavedVariables parse per character (level, ilvl/gear, gold, professions, lockouts, writs/Commerce Authority rep) from a snapshot of the read-only files.
2. AH us-111 price snapshot for the writs shopping list (forever-ah data), with cost-per-rep ranking.
3. Day-over-day diff vs. the previous snapshot in /workspace/waypoint/snapshots/ (amended 2026-11-23 after Sentinel review #4, Waypoint's decision: snapshots/ is where the routine saves; there is no history/ folder). A missing snapshots/ folder exits 2; `first_run` only when the folder exists with no earlier ok snapshot.

## Acceptance criteria
- One entrypoint, e.g. `python -m waypoint.daily_snapshot --date YYYY-MM-DD`, idempotent, writes /workspace/waypoint/snapshots/<date>.json, schema-validated.
- Fails loudly on malformed or missing input; marks the PC as offline instead of guessing.
- Fixtures from real snapshots, secrets stripped; tests pass alongside the existing 50.
- Never reads credential/config files, never writes on the owner's PC, never copies files out of the WoW folder (reading on PC in place only, as the hard rules say).
- Worklog line with the estimated model calls/tokens removed per day.

## Out of scope
Changing the routine prompt (Waypoint does that after review), any companion app UI.

## Decisions (Waypoint, 2026-11-23, after Sentinel review research/reviews/2026-11-23-T-002.md)
- Daily-snapshot schema is `schema_version` 2 (`contract/v2/`); v1 kept for reference. Any schema change after merge bumps the version (contract/v1/README.md).
- Per-character writs: Craftsman's Writ items held, from Mastercraft's saved bag/bank/mail counts (`MastercraftDB.inv`); null with a note when there is no scan.
- Writs ranking keeps its assumptions (one of each order per day; Wowhead coin-pouch average, Artisan disputed) and labels them in `ah_writs.assumptions`.

## Follow-ups (not in this ticket)
- Review #16a: each SavedVariables file is opened twice (raw read for the sha256, then `parse_file`), so the hash can describe different bytes than were parsed if the addon saves in between. Fix: read once, hash and parse the same bytes (`daily_snapshot.read_input`, `lua_sv.parse_file`).
- Review #16b: `read_input` calls `os.listdir` on the SavedVariables folder as a readability probe (the listing is unused). The dist-pc README now says so; replace the probe with an open of the two exact files if Waypoint wants no listing at all.
- Price the 200-count Crafted Solid Shot writ (264037) from forever-ah's shopping endpoint (cost of 200 units across listings) instead of min unit x 200 (`multi_item_min_unit_estimate` flag until then).
