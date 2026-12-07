# Contract v6

- `daily-snapshot.schema.json`: `waypoint-daily-snapshot`, schema_version 6 (KGD-bundle-char-fields-v1, 7 Dec 2026). The first commit is an unchanged copy of `../v5/daily-snapshot.schema.json`; diff v5 against v6 to review. New required `characters[]` fields, each null with its own `missing.<field>` reason (unknown: never 0, never `[]`):
  - `durability_min` `{fraction, source "Mastercraft", scanned_at, time_basis "character_updated"}`: `MastercraftDB.chars[...].durability`, the lowest equipped-slot cur/max (0..1) as saved. Absent (Mastercraft saves none when nothing wears out), not a number 0..1 (bool, text, NaN, inf), or not in Mastercraft: null.
  - `bags` `{free, total, ...}`: `bagsFree` / `bagsTotal`, strict ints with 0 <= free <= total, total >= 1; one of them absent: null, never half a block.
  - `attune_guide_steps_raw` `{status "unverified", source "Polestar", scanned_at, time_basis "file_mtime", entries[{attunement, stops[]}]}`: `PolestarCharDB.dungeonAttune` from the character's own `<realm>/<Name>-<Surname>/SavedVariables/Polestar.lua`, raw. Polestar's saved to-do list from its last guide build, not progress: no done, remaining, step or percent is derived. Entries sorted by attunement (key text `[A-Za-z0-9_.:-]`, 1..80); stops raw in saved order (1..40 of the same characters; a saved empty list is `[]`); at most 32 entries and 64 stops, else the whole field is null.
  - `instance_runs` `{source "Polestar", scanned_at, time_basis "file_mtime", runs[{name, entered, entered_ct, left, left_ct, level, xp}]}`: `PolestarCharDB.instanceRuns` in saved order (Polestar keeps 30; at most 64 read). `entered` / `left` are server epochs in [1, 2**32), `left` null while a run is open, `level` 1..255 or null, `xp` (experience gained in the run) >= 0 or null; name 1..80 with no control character (C0, DEL or C1). Any run that does not fit nulls the whole field. id, kind, since, time, zone, reset and resumed are never output.
  - The per-character Polestar.lua is found by the `wayscribe.find_journals` walk (tracked folders only, a regular file, never a symlink, through `guarded_fs`); a denied path goes to the stderr skipped line with scan `polestar`. A file that will not parse or has no `PolestarCharDB` table nulls only those two fields and adds one `polestar_char_unreadable` warning (exit 0).
  - Not added: rested, zone and updated (v5 `rested_xp`, `zone`, `last_seen_ct` already read them); recipes (cut, Lead 7 Dec 2026).
  - `day_diff` never compares the four new fields; against a v5 or older day they are listed in `not_compared`.
  v5, v4 and v3 snapshots are read as history (validated against their own schema, never rewritten). `--pc-json` reads v6 only: v5 PC output exits 2 naming both versions.
  Not vendored: `contract/vendor-set.json` lists v6 under `not_vendored` and relabels v5 "superseded, read as history", as the v4 to v5 bump did (Lead, 7 Dec 2026 2:16 PM CT). Without that entry `contract_digest.py check` reports v6 UNCLASSIFIED. `files` and the digest pin are unchanged.

Version rule: see `../v1/README.md` ("Waypoint-internal formats").

## Deploy (after merge)

The box's `--pc-json` reads v6 only: the routine's PC path exits 2 until the player runs the new zip (its sha256 is in `dist-pc/README.md`; it must be added to the PC hash allowlist first). The cooldowns exchange (`scripts/cooldowns_export.py`) then needs a v6 day. v5 days need no move.
