# Companion data layer

Read model for a future deterministic Waypoint companion app. There is no UI in this repository.

## Files

- `schema/v3.json` — current versioned schema (`schema_version` 3): v2 plus `weekly_items.lockouts` (T-009). `schema/v2.json` and `schema/v1.json` are earlier contracts. Safe to commit.
- `latest.json` — live export of character data. Gitignored. Written to this folder on the box (`/workspace/waypoint/companion/latest.json`).

## Export

```bash
python3 scripts/export_companion.py
python3 scripts/export_companion.py --db waypoint.db --out companion/latest.json
```

The daily Blizzard pull also writes the export after it commits snapshot rows.

The same database always produces the same JSON: object keys are sorted, arrays have a stable order, and the file has no clock timestamps — only timestamps that already exist on the data (`taken_at`, `first_seen`, `recorded_at`, and so on).

## Coverage

| Key | Contents |
| --- | --- |
| `characters` | Tracked characters. Guildmates are limited to name, ids, region, owner, and class. |
| `latest_snapshots` | Newest non-`journey-summary` snapshot per character. Includes `attunement` (`chain`, `steps_done`, `total`, `last_step`) for Nathan and guildmates. |
| `trends` | Level / ilvl / gold history (guildmates: level and ilvl only). |
| `weekly_items` | `weekly_status` entries plus `watched_items`, and `lockouts`: each Nathan character's newest `raid_lockouts` row (`python3 -m waypoint.lockouts`; a character left out of the newest pull is `stale`) summarized as `no_writer`, `unavailable`, `no_lockout`, or `locked`, with per-character reason and observation time. `unavailable` and `no_writer` never mean zero lockouts. |
| `professions` | Flattened profession rows from the latest snapshot that has them. |
| `guildmate_synergy` | Guildmate class, level, ilvl, last login, Onyxia attunement, professions, and professions shared with Nathan. |

SQL views in `db/schema.sql` (`v_companion_*`) document the same read model.

## Rules

Raw character data and secrets stay out of git. Guildmate records never include gear, achievements, Legacy, statistics, gold, or the full quest list. They may include item level, last login, professions, and Onyxia attunement progress.
