# Contract v3

- `daily-snapshot.schema.json`: `waypoint-daily-snapshot`, schema_version 3 (T-003).
  Changes from v2 (`../v2/daily-snapshot.schema.json`):
  - `characters[].tracked_items`: counts of the items in the tracked-items
    config (`../v1/tracked-items.schema.json`, default `config/tracked_items.json`)
    from Mastercraft's saved bag/bank/mail scans, with scan times,
    `bank_stale`, and target progress. Never-scanned places are null and listed
    in `unknown`, never 0.
  - top-level `tracked_items_config` (file, sha256, item ids) and `warnings`
    (e.g. a target whose character is not in the saved data).
  - `day_diff.characters[].tracked_items` (bag/bank/mail/total from -> to).
  A v2 or v1 snapshot is never diffed against: `day_diff` exits 2 naming both
  versions.

Version rule: see `../v1/README.md` ("Waypoint-internal formats").
