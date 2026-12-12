Tracker: https://github.com/runeops/waypoint/issues/3

# T-003 Track Rosandale's Rugged Leather in the daily snapshot (owner: Ledger) — opened 2026-11-23 12:04 CT
Goal: the daily snapshot reports Rugged Leather (item 8170) held per character, so the report can say `Rugged Leather banked: N / 600` for Arbrook Rosandale (WAYPOINT.md "Tracked goals": the owner banks Rugged Leather for Garanley's Leatherworking 225-300 before Rosandale drops Skinning; goal 600 per the owner 2026-11-23 following Wowhead's route, was 800 from fan routes at 911b254).

Branch: `ledger/t-003-tracked-items`, stacked on `ledger/t-002-item1` (not merged yet; T-003 reuses its MastercraftDB.inv parsing). Worktree /workspace/waypoint-wt/ledger-t003.
Update 2026-11-23 12:14 CT (Waypoint follow-up): T-002 was squash-merged as 58d9567, so the work moved to `ledger/t-003-on-main` (from main c51eb24, cherry-pick of e7ef99d, no rebase; the old branch is kept as is). Added scope 6-7 below; 'partial' totals stay; the live snapshots/2026-11-23.json is left alone (regenerated with v3 at merge/deploy).

## Scope
1. A configurable list of tracked item ids in a checked-in JSON file (config/tracked_items.json), starting with 8170 Rugged Leather, with optional per-character targets (goal 600 for the character whose saved full name is Arbrook Rosandale; was 800 until 75b4d95). Overridable with `--tracked-items PATH`.
2. Per character `tracked_items[]`: item_id, name, bags / bank / mail counts and each place's scan time (`bags_scanned_ct` / `bank_scanned_ct` / `mail_scanned_ct`, the writs block's names), total, target and progress when configured.
3. A place never scanned is unknown, never 0; total is unknown if the bank is unknown, with a note. A bank scan more than 7 days older than the report date (CT) sets `bank_stale: true`.
4. Targets match characters only by saved full name or GUID from the data; a target whose character is not found gives a warning, not a silent skip.
5. Schema v3 (contract/v3 + README note); a v2 (or v1) baseline exits 2 naming both versions. day_diff diffs tracked-item counts. PC zip rebuilt with the config inside; `--check` passes.

6. The tracked-character list moves from the hardcoded `sv_characters.TRACKED` to config/tracked_characters.json (WAYPOINT.md roster: Arbrook Rosandale, Selorbrook, Rosanbrook, Garanley, Norordale; not Quillmere (deleted) or Tavrin Hollowfen), bundled in the zip, `--tracked-characters PATH` overrides; `characters=` stays for tests. A roster character neither addon saved gives a `tracked_character_not_found` warning.
7. Field names match the writs block (scope 2).

8. Sentinel review 2026-11-23 (research/reviews/2026-11-23-T-003.md) fixed on ledger/t-003-on-main as forward commits 577954a (#1, #3-#12), f5cba27 + 590b19d (#13). tracked_items is required in v3 itself (no v4).

## Acceptance criteria
- Synthetic fixtures only (fake names like "Testa Banker", fake GUIDs); no real player names, GUIDs or machine identifiers in new fixtures.
- Unittests for counts, unknown bank, stale bank, target progress, missing target character, v2 baseline rejection, config override.
- Full suite passes in /workspace/venvs/waypoint-test and on system python3; PC subset on Python 3.12.
- Worklog line with the result.

## Merge checklist (safe deploy order, Sentinel 2026-11-23; Waypoint runs it after the owner merges)
1. Re-review only the fix pass (75b4d95..7964302) and the new zip hash `584c21b8cbb38bacfbd9be7ee5f8610496956fc583ca9b005c34041fbe2b9720` (138202 bytes; HEAD 7964302).
2. The owner merges `ledger/t-003-on-main`.
3. On the box, the same day as the merge, before any run dated after 11-23, either:
   - regenerate 11-23 as v3: `python3 -m waypoint.daily_snapshot --date 2026-11-23 --prices /workspace/waypoint/cache/ah/us-111-latest.json` (box input is empty: same no_data content as today, now v3, day_diff first_run), or
   - move `snapshots/2026-11-23.json` into `snapshots/v2-archive/` (subfolders don't match `<date>.json`).
   Nothing is lost either way: the v2 file holds pc_status no_data and 0 characters. Until this step, every v3 run dated 11-24+ exits 2 on the v2 baseline and writes nothing.
4. Copy the new zip to the PC and check `(Get-FileHash … -Algorithm SHA256).Hash.ToLower()` equals the hash above before any PC run. Output of the old v2 zip passed as `--pc-json` exits 2; output of an older v3 zip is accepted with a `pc_config_mismatch` warning.
5. Only then run the PC bundle and the box `--pc-json` step. The first day gives `first_run`; diffs start the day after.
6. Waypoint updates the routine prompt for v3 (tracked_items, warnings) and regenerates nothing else.

## Out of scope
Changing the routine prompt (Waypoint does that), the "don't drop Skinning" reminder wording, any companion UI. (Tracking Garanley/Norordale as characters was added by scope 6.)

## Hard rules
Read-only on the owner's PC (this ticket does not touch it at all); never open credential/config files (auth.json, Config.wtf, config-cache.wtf, .codex, cap_sid, .sandbox-secrets); no secrets or waypoint.db to any CLI or model; no gameplay automation; Forever rulesets, not realms (Normal, Alliance); no merge or history rewrite; push of ledger/t-003-on-main approved by the owner (12:54 CT), Ledger leaves pushing to Waypoint; don't commit to ledger/t-002-item1 or touch the shared checkout beyond this ticket and the worklog.
