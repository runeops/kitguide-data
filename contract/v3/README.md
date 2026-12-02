# Contract v3

Superseded by `../v4/` (schema_version 4, T-007 Wayscribe journals); kept for reference.

- `daily-snapshot.schema.json`: `waypoint-daily-snapshot`, schema_version 3 (T-003).
  Changes from v2 (`../v2/daily-snapshot.schema.json`):
  - `characters[].tracked_items`: counts of the items in the tracked-items
    config (`../v1/tracked-items.schema.json`, default `config/tracked_items.json`)
    from Mastercraft's saved bags/bank/mail scans, with scan times
    (`bags_scanned_ct` etc., the same names as the writs block),
    `bank_stale`, and target progress. Never-scanned places are null and listed
    in `unknown`, never 0.
  - top-level `tracked_characters_config` (file, sha256, full names): the
    characters reported now come from `config/tracked_characters.json`
    (`../v1/tracked-characters.schema.json`, WAYPOINT.md roster;
    `--tracked-characters` overrides) instead of a list in the code.
  - top-level `tracked_items_config` (file, sha256, item ids) and `warnings`
    (a tracked character neither addon saved, or a target whose character is
    not in the saved data).
  - `day_diff.characters[].tracked_items` (bags/bank/mail/total from -> to).
  - Sentinel review fixes (before merge, so still v3, no v4):
    - `characters[].tracked_items` is required (null with a `missing` reason
      only for a character Mastercraft never saved; a Mastercraft character
      without an inventory scan gets all-unknown rows, so a goal shows as
      `unknown / N`).
    - `target.text` (max 160) adds `(partial: no mail scan; bank scan >7 days
      old)` when they apply; item names max 60, goals max 1000000; a target
      needs exactly one of character/guid in the schema too.
    - day_diff tracked rows carry `total_status` from/to; `total.delta` is null
      unless both totals are known with the same status (partial vs ok is not
      comparable). `tracked_items_one_day` lists items in only one day's
      snapshot. An unknown -> known count is listed but does not set `changed`.
    - warning codes `target_duplicate` (two targets match one character and
      item; the first wins) and `pc_config_mismatch` (--pc-json output used a
      roster or tracked-items config other than the box's: re-copy the zip).
    - Polestar entries are keyed by their saved full `name` (older entries are
      keyed "Name-Realm" but carry it), else by the raw key for exact lookup
      only. Two entries with one name: the newest `seen` wins (ties: lowest
      key), with a `polestar_name_collision` warning.
  A v2 or v1 snapshot is never diffed against: `day_diff` exits 2 naming both
  versions.

## Reading older snapshots

The box still reads v3 files (the days before T-007, `snapshots/2026-11-23`
.. `2026-12-01`): `day_diff` uses a v3 previous day as history (`wayscribe`
lands in `not_compared`), `import_snapshot` imports a v3 day (its rows record
`schema_version` 3 in `extra_json`), and `leather_prices` reports from one.
Each is validated against this folder's schema (`waypoint/daily_compat.py`).
A v3 file is never rewritten or upgraded; only v4 is written, and `--pc-json`
still refuses v3 PC output.

Version rule: see `../v1/README.md` ("Waypoint-internal formats").
