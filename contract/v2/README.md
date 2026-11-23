# Contract v2

Formats whose `schema_version` is 2. Everything else is still in `../v1/`.

- `daily-snapshot.schema.json`: `waypoint-daily-snapshot`, schema_version 2.
  Changes from v1 (`../v1/daily-snapshot.schema.json`, the shape of the first
  live PC run on 23 Nov 2026): characters carry `display_name` and `writs` (Craftsman's Writ items held,
  from Mastercraft's saved bag/bank/mail counts, `MastercraftDB.inv`); `ah_writs`
  and `day_diff` are objects, not null. A v1 snapshot is never diffed against:
  `day_diff` exits 2 naming both versions.

Version rule: see `../v1/README.md` ("Waypoint-internal formats").

Superseded by `../v3/` (schema_version 3, T-003 tracked items); kept for reference.
