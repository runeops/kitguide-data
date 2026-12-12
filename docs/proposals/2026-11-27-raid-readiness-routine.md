# Proposed change: raid readiness in the daily report (T-008; needs the owner's OK)

Branch `ledger/t-008-raid-readiness-pace`. Nothing here is applied: the routine
prompt changes only after the owner merges. No PC zip change.

## Routine `wow-forever-daily-report`: add after the inventory step

```
Raid readiness (after daily_snapshot, import_snapshot and inventory):
- PC online: list the AddOns folder names, read-only (names only; nothing is opened,
  copied or written on the PC):
  Get-ChildItem -LiteralPath "<WOW>\_forever_\Interface\AddOns" -Directory -Name
  Save that output on the box as cache/pc/addons-installed-<date>.txt.
  It must be exactly that output: one folder name per line (any other line, e.g. a
  captured error, exits 2), and Polestar, EllesmereUI or Questie must be in it.
- Always:
  cd /workspace/waypoint && python3 -m waypoint.raid_readiness --date <date> --print-lines \
      [--addons-list cache/pc/addons-installed-<date>.txt] \
      [--collection pc/addonwell-collection-<newest>.json]
  Exit 0 ok (writes snapshots/raid-readiness/<date>.json); 2 bad input, nothing written.
- Paste the printed lines as they are. Do not turn "unknown" into "not started" or
  "absent", and do not claim DBM raid coverage from presence.
```

## What it reads (all read-only)

- Level history: `snapshots/<date>.json` (v3 or v4) dated by each character's
  `last_seen_ct`, plus `waypoint.db` level rows opened with `mode=ro`
  (The owner's characters; savedvariables, pc-snapshot, blizzard-api, armory; no
  summary or chat rows). `--no-db` skips the DB.
- Drakefire Amulet: newest `snapshots/inventory/<date>.json` with pc_status ok.
- DBM: the saved folder list and/or the Addonwell collection. The collection can
  only show presence (it lists only Addonwell-managed addons).

## Dec 8–9 check (the owner)

Open DBM and read whether the Forever raids are listed. Until then raid-module
coverage stays `unknown`.
