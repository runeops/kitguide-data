# Proposal: addon integration lines in the daily report (do not apply yet)

The owner approved building these six read-only integrations on 2026-11-25
(12:49 CT). This file is the routine / WAYPOINT.md text only. Do not edit
`routines/wow-forever-daily-report.md` or `WAYPOINT.md` until he OKs it.
Do not copy the zip to his PC until he OKs that too.

Stacked on PR #1 (`ledger/inventory-gear-upgrades`). New format
`waypoint-addon-integrations` v1, PC flag `--addons`. Daily snapshot v3 is
unchanged.

## After the inventory / gear-upgrade steps (routine)

Add a new step, after the inventory scan and before (or beside) the gear
upgrade lines:

1. On the PC, same zip, same read-only `--input` folder:

   ```powershell
   & "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -B "$env:USERPROFILE\Waypoint\engine\waypoint-pc.zip" --addons --input "<WOW>\_forever_\WTF\Account\<ACCOUNT>"
   ```

   Save stdout on the box as `/workspace/waypoint/cache/pc/addons-<date>.json`.

2. On the box:

   ```sh
   python3 -m waypoint.addon_integrations --date <date> \
     --pc-json /workspace/waypoint/cache/pc/addons-<date>.json \
     --inventory-json /workspace/waypoint/cache/pc/inventory-<date>.json \
     --prices /workspace/waypoint/cache/ah/us-111-latest.json \
     --print-lines
   ```

   Append those lines to the daily report. Missing or unreadable addons are
   notes, never a failed report.

Offline days: running `--addons` is optional. If it ran, keep the lines;
otherwise skip them (do not invent counts).

## What the lines cover

- ForeverLevelingBiS: picked spec, off-specs, wish-list hunt line (AH price +
  bag/bank/mail counts). Flag when the picked spec differs from the planned
  main (Rosandale: Elemental main + Restoration off-spec; he has not locked a
  final spec). Never copy FLB weight tables or item data (license).
- Auctionator: PvE Alliance 21-day history as a labeled fallback / cross-check
  to forever-ah (us-111), with the last scan day in CT. Do not write these
  prices into waypoint.db.
- Questie: completed-quest and journey counts for the owner's roster only.
  Quillmere is retired (deleted, replaced by Garanley) and is skipped.
- Wayscribe: Legacy challenges done and mount counts. Do not ingest its gear
  store, gold, or Wayfarer/Emberkeep.
- Craftman's Helper: held writs and Merchant's Favor standing.
- Polestar: last guide (short name) per character.

Always include: "Gear scores: Waypoint hybrid weights are estimates. In-game
arrows follow FLB's picked spec."

## WAYPOINT.md (addon integrations bullet)

Add a short bullet under the daily pipeline / addons section:

> Daily report also reads, read-only, ForeverLevelingBiS (spec, off-specs,
> wish-list ids only; never its weight tables), Auctionator (PvE Alliance
> price history as a fallback / cross-check to forever-ah), Questie (completed
> quests; Quillmere skipped), Wayscribe (Legacy done and mounts; not gear or
> Wayfarer), Craftman's Helper (writs and Merchant's Favor), and Polestar
> (guide progress). Each source is optional.

## Still needs the owner's OK

- Merge of this PR (and/or PR #1).
- Applying the routine and WAYPOINT.md text above.
- Copying the new `dist-pc/waypoint-pc.zip` to his PC for a real read-only run.
- Rosandale's final spec (main / dual / off-tank). Gear weights stay as they
  are until he picks.
