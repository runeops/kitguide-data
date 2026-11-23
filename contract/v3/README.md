# Contract v3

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
  A v2 or v1 snapshot is never diffed against: `day_diff` exits 2 naming both
  versions.

Version rule: see `../v1/README.md` ("Waypoint-internal formats").
