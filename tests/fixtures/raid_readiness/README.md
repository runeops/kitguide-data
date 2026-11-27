# raid_readiness fixtures (T-008)

Synthetic only: fake characters (Testa Shaman, Testo Druid), no account ids,
GUIDs or machine identifiers.

- `addons-installed-2026-11-26.txt`: a read-only AddOns folder listing, one
  folder name per line (the shape `Get-ChildItem -Directory -Name` prints).
  It has `DBM-Core` and `DBM-Party-Forever`, not `DBM-Raids-Vanilla`.
- `addons-installed-legacy-2026-11-20.txt`: the older space-separated list
  style with `(+ ...)` notes (as in `pc/addons-installed-*.txt`). Refused (exit 2):
  only one folder name per line counts as a listing (Sentinel 2026-11-27).
- `addonwell-collection-2026-11-27-0900.json`: an Addonwell collection export
  (format `addonwell-collection` v1) listing Deadly Boss Mods and DBM Forever &
  Vanilla by CurseForge URL, but not DBM Dungeons.

Daily snapshots, inventory files and the temp `waypoint.db` are built inside
`tests/test_raid_readiness.py`.
