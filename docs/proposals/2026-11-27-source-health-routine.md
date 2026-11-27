# Proposal: source-health block in the daily report (T-011)

For Waypoint to wire after Nathan merges T-011. Nothing here runs by itself.

1. On the PC (read-only), run the body of `scripts/pc/source-health-collect.ps1` with `$WowAccount`
   set to `<WOW>\_forever_\WTF\Account\<ACCOUNT>` (read on the PC, never written into the repo).
   It prints one JSON document (`waypoint-source-health-pc` v1). Save it on the box as
   `/workspace/waypoint/cache/pc/source-health-<date>.json`.
2. After the daily snapshot and addon report are built on the box:

```sh
python3 -m waypoint.source_health --date <date> \
    --pc-json /workspace/waypoint/cache/pc/source-health-<date>.json --fetch-catalog \
    --snapshot /workspace/waypoint/snapshots/<date>.json --history /workspace/waypoint/snapshots \
    --addons-json /workspace/waypoint/snapshots/addons/<date>.json \
    --out /workspace/waypoint/snapshots/source-health --print-lines
```

3. Put the first line and every `ERROR` / `WARN` line at the top of the report. `INFO` lines are optional.
4. Exit 2 (malformed input, failed catalog fetch, refused path) means no source-health block: say
   "source health unavailable (exit 2)" in the report and keep the rest. If the catalog fetch is the
   problem, rerun without `--fetch-catalog` (catalog and builds then read `unknown`).
5. When a parser line says `unverified after update`, check that parser against the new release, then set
   its `verified_version` / `verified_on` in `config/source_health.json` in a reviewed PR.

Real run on 2026-11-27 (box, read-only PC digest): WARN, 4 warnings — Auctionator unreadable (not UTF-8),
CraftmansHelper 1.11.1 → 1.14.0 (writ data is from 1.11.1), and `config/gear.json` /
`data/gear/items-forever.json` pinned at 1.60.1.71091 vs catalog 1.60.1.71139. PC client build 71139
matches the catalog. 2026-11-23..26 show as 4 `no_data` days.
