# Companion data layer

Read model for a future deterministic Waypoint companion app. There is no UI in this repository.

## Files

- `schema/v1.json` — versioned schema (`schema_version` 1). Safe to commit.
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
| `latest_snapshots` | Newest non-`journey-summary` snapshot per character. |
| `trends` | Level / ilvl / gold history (guildmates: level only). |
| `weekly_items` | `weekly_status` entries plus `watched_items`. |
| `professions` | Flattened profession rows from the latest snapshot that has them. |
| `guildmate_synergy` | Guildmate class, level, professions, and professions shared with Nathan. |

SQL views in `db/schema.sql` (`v_companion_*`) document the same read model.

## Rules

Raw character data and secrets stay out of git. Guildmate records never include gear, achievements, statistics, quests, gold, or item level.
