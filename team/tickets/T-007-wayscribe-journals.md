Tracker: https://github.com/runeops/waypoint/issues/7

# T-007 Parse per-character Wayscribe journals (DEFERRED until 2026-11-27) (owner: Ledger) — opened 2026-11-23 14:10 CT

Status: **BUILT 2026-11-27, in review** (the owner approved the start 2026-11-27 10:13 CT; branch `ledger/t-007-wayscribe-journals`, tests ead52eb, impl 9113540). Originally deferred: do not start this build before 2026-11-27. The owner asked for the ticket now, but parsing starts only after a few days of Wayscribe data exist. Addon Wayscribe 0.1.1-forever is new; its SavedVariables schema may change.

Goal: the PC bundle, still read-only, parses each character's Wayscribe journal and the daily snapshot reports played time per session and per day, plus skill-ups. This does not provide Legacy point spends; those stay whatever the owner reports.

Path on the PC (placeholders only, never a real account id): `WTF\Account\<ACCOUNT>\91\<Name>\SavedVariables\Wayscribe.lua` under the Forever game folder. The `91` segment is the live per-character folder name as of 2026-11-23. Collect journals through the existing PC bundle (in-place read, JSON on stdout, writes nothing), not a new copy out of the WoW folder.

Branch: when work starts, `ledger/t-007-wayscribe-journals` from then-current main. Worktree under `/workspace/waypoint-wt/` (not the shared main checkout).

## Scope
1. After 2026-11-27, inspect a few days of real `Wayscribe.lua` files on the box (from already-collected PC bundles or a fresh read-only PC run) and document the schema actually present (session/played fields, skill-ups, deaths, Legacy completions if any). If the live schema does not yet contain played time or skill-ups, stop and report that; do not guess.
2. Extend the PC bundle parser to read `Wayscribe.lua` per tracked character, fail loudly on an unknown or changed schema (exit 2, named versions / a parse error), and never invent sessions or skill-ups. Missing file = unknown, not 0.
3. Snapshot output includes played time per session and a per-day total, plus skill-ups, for each character. If that requires new daily-snapshot fields, bump the schema (v4, or v5 if v4 already shipped) and follow the T-003 baseline-rejection / deploy pattern, including a new zip hash and PC copy after the owner merges. Day-over-day diff should cover the new totals.
4. State in the snapshot and docs that Wayscribe does not record Legacy point spends. Do not infer spends from completions or journals.

## Out of scope
Starting before 2026-11-27. Legacy point spend tracking. Writing, moving, or deleting anything in the WoW folder or any SavedVariables file. Changing how the owner installs addons. Importing snapshots into `waypoint.db` (T-005) and the news feed (T-006), except to consume fields T-007 adds once both have merged. Companion UI. Routine prompt wording (Waypoint after merge).

## Acceptance criteria
- Test first; deterministic scripts; synthetic Wayscribe.lua fixtures only (fake character names, no real account folder names, GUIDs, or machine identifiers). Include a fixture for "file missing", "schema not recognized", and a happy-path journal with two sessions on one CT day plus a skill-up.
- Played time and skill-ups match the fixture; missing journal → unknown, not 0; unknown schema → exit 2, no snapshot written (or a documented failure that does not emit partial invented data).
- Full suite passes in `/workspace/venvs/waypoint-test` and on system python3; PC subset on Python 3.12.
- Worklog line with the result, once built.

## Data and safety rules
Read-only on the owner's PC: listing and reading in place only; never write, move, or delete in the WoW folder, especially while WoW or Battle.net is running. Never open credential/config files (`auth.json`, `Config.wtf`, `config-cache.wtf`, `.codex`, `cap_sid`, `.sandbox-secrets`, anything with tokens). Never print, log, or write `BLIZZARD_CLIENT_ID` or `BLIZZARD_CLIENT_SECRET`. Never commit a real Battle.net account folder id; use `<ACCOUNT>` (see `tests/test_no_pc_identifiers_docs.py`). `waypoint.db` is append-only if this ticket writes it at all. Auction prices, if mentioned, are us-111 only. No secrets or `waypoint.db` to any CLI or model. No gameplay automation. Only the owner installs or removes addons, through Addonwell.

## Review
Sentinel cross-model review (Fable + Astra) of the PR, when one exists. Waypoint then sends the owner a card: merge / changes / drop. Only the owner merges. No force-push or history rewrite. Ledger leaves pushing the branch to Waypoint unless the owner has approved a push. Do not hand this ticket to a builder until 2026-11-27 (or later if there is still not a few days of journal data).

## Build notes (Ledger, 2026-11-27)
- Live schema (Wayscribe 0.1.1, `WayscribeCharDB.schema` 1, read-only in place on the PC) has sessions (`months[YYYYMM].sessions` {s, e}) and per-CT-day skill-up counters, so scope 1's stop condition did not apply. Documented in `contract/v4/README.md`.
- Daily snapshot bumped to **v4**: `characters[].wayscribe`, top-level `wayscribe_note`, `day_diff.characters[].wayscribe`. Top-level `sources` unchanged.
- Wayscribe has no lifetime /played: session totals start when Wayscribe was installed (Nov 23). `played_seconds` (Mastercraft /played) is unchanged.
- Merge checklist: `contract/v4/README.md` "Deploy" (archive v3 snapshots to `snapshots/v3-archive/`, copy the new zip and check its hash, then routine prompt).
