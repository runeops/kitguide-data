# Companion data layer

Read model for a future deterministic Waypoint companion app. The only UI here is `preview.html`, a static offline preview for the manual `latest.json` trial (T-010).

## Files

- `schema/v3.json` — current versioned schema (`schema_version` 3): v2 plus `weekly_items.lockouts` (T-009). `schema/v2.json` and `schema/v1.json` are earlier contracts. Safe to commit.
- `latest.json` — live export of character data. Gitignored. Written to this folder on the box (`/workspace/waypoint/companion/latest.json`).
- `preview.html` — self-contained offline previewer for a v2 or v3 `latest.json`. Safe to commit. It contains only synthetic sample data.

## Offline preview (`preview.html`)

1. Copy `preview.html` and a fresh `latest.json` to the PC. Any folder works.
2. Double-click `preview.html`. It opens in the default browser from `file://`.
3. Click **Open latest.json**, or drop the file onto the page. **Load sample (synthetic)** shows the layout with made-up characters.

It needs no network, install, or build step. A Content-Security-Policy tag blocks every connection, font, and image. The page reads the chosen file in memory and never saves, uploads, or writes anything (no WoW folder access). A wrong `schema_version`, a missing required key, or invalid JSON shows an error banner instead of a page.

**Schema versions.** The preview reads `schema_version` 2 and 3 and rejects anything else (1, 99, `"3"`, missing). v3 (T-009) is v2 plus `weekly_items.lockouts`. A v3 file without a well-formed `lockouts` object (a `status` of `no_writer`, `unavailable`, `no_lockout`, or `locked`, and a `characters` array) is rejected, not guessed. Lockouts are informational and never a Top-3 priority. They appear in a **Raid lockouts** card and in each character's row:

- `no_writer` shows as "No lockout writer". No observation was ever written, so this does not mean zero lockouts.
- `unavailable` shows as "Lockouts unavailable" with the reason. The source could not say, so this does not mean zero lockouts either.
- `no_lockout` shows as "No lockouts". The source answered and showed no kill since the reset.
- `locked` lists the instances and the boss kills.

`raid_lockouts` rows in `weekly_items.entries` are left out of the generic weekly list. A test checks that `scripts/export_companion.py`'s `SCHEMA_VERSION` is one the preview accepts.

**Data age** is now minus the newest `taken_at` in `latest_snapshots` and `trends`. The export has no clock timestamp. A naive `YYYY-MM-DD HH:MM:SS` (no zone) is read as the PC's local time, because `scripts/blizzard_pull.py` writes CT wall-clock time and the owner's PC is on CT. A `taken_at` with `Z` or a `±HH:MM` offset keeps its exact zone. A naive time carries no offset, so on the two daylight saving change nights the age can be off by up to 1 hour: a spring-forward time that never happened (for example `2026-03-08 02:30`) is read as 03:30 CDT, and a repeated fall-back time (`2026-11-01 01:30`) is read as its first, CDT occurrence. Fractional seconds are truncated to milliseconds. The badge is fresh under 6h, aging under 24h, and stale after that. **Top 3 priorities** come from the file only, in this order: stale data, open weekly items in the newest reset week, a profession at its rank cap, a character close to 60 by level pace, then a profession near its cap. A weekly item counts as open only when its newest row (latest `recorded_at`, then highest `id`) has an explicit open status (`open`, `pending`, `todo`, `incomplete`, `not_started`, `due`, `available`). `unknown`, empty, and unrecognized statuses show as unknown and are never a priority. Missing values show as `—` or `unknown`, never as 0. "None recorded" for weeklies means no `weekly_status` rows exist for that character; it does not mean zero lockouts.

Tests: `tests/test_companion_preview.py` (static checks, Node logic/render via `tests/companion_preview_harness.js`, and a headless Chrome `file://` render with DNS mapped to nowhere when `google-chrome` is installed).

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
| `latest_snapshots` | Newest non-`journey-summary` snapshot per character. Includes `attunement` for the owner and guildmates: `status` `unknown` with a `reason` and the raw `unverified_match` count while any Forever quest id in the chain is unverified (T-008; never a "0 of 16"), or `not_started` / `in_progress` / `complete` with `steps_done` / `total` once every id is verified. Stored rows keep the raw count. |
| `trends` | Level / ilvl / gold history (guildmates: level and ilvl only). |
| `weekly_items` | `weekly_status` entries plus `watched_items`, and `lockouts`: each the owner character's newest `raid_lockouts` row (`python3 -m waypoint.lockouts`; a character left out of the newest pull is `stale`) summarized as `no_writer`, `unavailable`, `no_lockout`, or `locked`, with per-character reason and observation time. `unavailable` and `no_writer` never mean zero lockouts. |
| `professions` | Flattened profession rows from the latest snapshot that has them. |
| `guildmate_synergy` | Guildmate class, level, ilvl, last login, Onyxia attunement, professions, and professions shared with the owner. |

SQL views in `db/schema.sql` (`v_companion_*`) document the same read model.

## Rules

Raw character data and secrets stay out of git. Guildmate records never include gear, achievements, Legacy, statistics, gold, or the full quest list. They may include item level, last login, professions, and Onyxia attunement progress.
