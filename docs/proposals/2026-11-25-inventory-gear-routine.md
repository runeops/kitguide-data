# Proposed changes: inventory + gear upgrades in the daily report (needs Nathan's OK)

Branch `ledger/inventory-gear-upgrades`. Nothing below is applied yet: the
routine prompt and WAYPOINT.md change only with Nathan's OK (WAYPOINT.md Hard
rules). The new PC zip also needs his OK before it is copied to the PC.

## 1. Routine `wow-forever-daily-report`: add after the daily snapshot / import steps

```
Inventory and gear (after import_snapshot):
- PC online: run the zip a second time with --inventory, read-only, JSON to stdout:
  & "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -B "$env:USERPROFILE\Waypoint\engine\waypoint-pc.zip" --inventory --input "<WOW>\_forever_\WTF\Account\<ACCOUNT>"
  Save the output on the box as cache/pc/inventory-<date>.json, then:
  cd /workspace/waypoint && python3 -m waypoint.inventory --date <date> --pc-json cache/pc/inventory-<date>.json
  (exit 0 ok; 2 bad input, nothing written; 3 file written but the DB append failed)
- Always (PC online or not): python3 -m waypoint.gear_upgrades --date <date> --fetch-ah --lines
  It uses the newest inventory file on or before <date> (say its date when it is not today) and the
  Blizzard API gear from step 1. Forever data only (warcraft-forever connector export, then Forever
  client data); stat weights are estimates; weapon DPS, armor, trinkets and relics are not scored.
- If gear_upgrades lists equipped or suggested items whose stats_source is "computed", fetch them with
  the warcraft-forever connector (get_records, items, up to 50 ids) and store the answer with
  python3 -m waypoint.itemdb --merge-connector <file>; then rerun gear_upgrades. (Optional: computed
  values matched the connector on 161/161 items, 25 Nov 2026.)
- Never store guildmate gear. Never suggest buying anything: these are suggestions for Nathan.
```

Replace the PC hash check line's accepted hashes with the new zip's sha256:
`37c29a0266ca55e70c4e7539dd2f64274f45bfb0f7819846a62ffd0508363336` (dist-pc/README.md;
the old 762f24c2… zip still works for the daily snapshot but has no --inventory).

Report format, inside "one compact line per character":

```
Each character line ends with its gear line from gear_upgrades --lines: the best 1-3 upgrades
("Slot: Item (+gain, AH price | in your bags/bank/mail | reward source)"), or "no upgrades found" /
"gear unknown". Runestorm's line carries "Rugged Leather banked: N / 600 (bags, bank, mail; inventory
<date>)"; when Mastercraft and EllesmereUIBags_Alts disagree on Rugged Leather, say so in one clause.
A swap that "loses <set> N-pc bonus" is never a top pick; mention it only if nothing else is listed.
```

Also update the routine's stale character list (it still names Veilwind and says to ignore
Oathforge); WAYPOINT.md's roster already overrides it.

## 2. WAYPOINT.md

Data sources, item 3 (SavedVariables), replace the EllesmereUIBags_Alts bullet:

```
   - EllesmereUIBags_Alts (EllesmereUIBagsAltsDB) — bags, bank, mail, auctions and equipped gear;
     cross-check for Mastercraft's counts and the only auctions source (waypoint/inventory.py)
```

Tracked goals, Rugged Leather paragraph, replace the "Data note" sentences with:

```
Data: `python3 -m waypoint.inventory` reads Mastercraft's full per-item bag/bank/mail counts
(cross-checked with EllesmereUIBags_Alts) and `waypoint.gear_upgrades` prints the line. With no
inventory scan on the box (PC offline since the last one), report it as unknown, not 0.
```

Add under Data sources, item 7 (References):

```
   Gear upgrades use Forever item data only: the warcraft-forever connector (exported to
   data/gear/items-forever.json), then the Forever client tables it is built from
   (waypoint/itemdb.py). Classic data only as a labeled fallback, never in the scripts.
```

Layout, add:

```
- `waypoint/inventory.py`, `waypoint/itemdb.py`, `waypoint/gear_upgrades.py` — full inventory,
  Forever item data, per-slot upgrades (`config/gear.json` holds the estimated stat weights)
```
