# Contract v5

- `daily-snapshot.schema.json`: `waypoint-daily-snapshot`, schema_version 5 (KGD-aca-standing-favor, 5 Dec 2026). Changes from v4 (`../v4/daily-snapshot.schema.json`):
  - `characters[].commerce_authority` is gone. `characters[].supply_factions` (required) has exactly `"2586"` (Azeroth Commerce Authority) and `"2587"` (Durotar Supply and Logistics), each null (reason in `missing["supply_factions.<id>"]`: unknown, never 0) or `{faction_id, name, level_name, value, lo, hi, source, scanned_at, time_basis}`; `value` / `lo` / `hi` are absolute reputation.
  - Mastercraft first: the `rep.f` row (`s` through the 8 standings, `v` / `lo` / `hi`, saved name `n`; header rows skipped), `scanned_at` = `rep.t` (time_basis `scan`; `unknown` without it). Then, box only, `daily_snapshot --blizzard-dir <dated raw pull>` (`--input` and `--pc-json` runs) fills only a null faction from `<DIR>/<slug>/reputations.json`: `level_name` = `standing.name`, `value` = `raw`, `lo` = `raw - value`, `hi` = `lo + max` (the API tier is never mapped), `scanned_at` = the file's mtime (time_basis `file_mtime`). No file: the reason gets "; no Blizzard API reputations file"; an unusable row: "; not usable in ..."; unreadable JSON: a `blizzard_reputations_unreadable` warning, left null.
  - `characters[].favor` (required): Merchant's Favor `{currency_id 3402, balance, source "EllesmereUIBags_Alts", scanned_at, time_basis "last_login", time_note}`, `EllesmereUIBagsAltsDB.chars[...].currency[3402]` as saved, the entry matched by saved full name with the Mastercraft GUID cross-check; `scanned_at` is the entry's `lastSeen`, the character's last login time, not a currency scan time (the addon keeps no per-currency time; `time_note` is a const saying so). Null with a distinct `missing.favor` reason for: no file, not in the file, an unparsable file, a different character with the same name, a value that is not a whole number >= 0; no `[3402]` entry (no currency table, or the key absent) is exactly `not saved by EllesmereUI yet (log in on that character)` (Lead ruling 2026-12-05 23:24 CT). `Syndicator.lua` is never opened; GUIDs are never output.
  - `SavedVariables/EllesmereUIBags_Alts.lua` is opened by exact name for Favor only. Top-level `sources` keeps its v4 meaning (Mastercraft / Polestar, so T-005's `taken_at` is unchanged), and Ellesmere alone gives `no_data`.
  - `day_diff.characters[]`: `supply_factions` per id (`level_name` from/to, `value` from/to/delta; null when unchanged or not compared) and `favor` (balance from/to/delta). Against a v4 day `supply_factions.2586`, `supply_factions.2587` and `favor` are in `not_compared`.
  - `ah_writs.to_next_standing` plans from the character's side faction (2586 Alliance, 2587 Horde): `hi - value` below Exalted; shape unchanged.
  v4 and v3 snapshots are read as history (validated against their own schema, never rewritten). `--pc-json` reads v5 only: v4 PC output exits 2 naming both versions.

Version rule: see `../v1/README.md` ("Waypoint-internal formats").

## Deploy (after merge)

1. The box's `--pc-json` reads v5 only: the daily routine's PC path exits 2 until Nathan runs the new zip (check its sha256 in `dist-pc/README.md` first; it is on no allowlist).
2. The routine adds `--blizzard-dir /workspace/waypoint/raw/blizzard-api/<date>` for the API fallback (routine text is outside this repo).
3. v4 days in `snapshots/` need no move: the first v5 day diffs against the last v4 day with the new fields in `not_compared`.
