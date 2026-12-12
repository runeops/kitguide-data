# Proposed changes: inventory + gear upgrades in the daily report (needs the owner's OK)

Branch `ledger/inventory-gear-upgrades`. Section 0 (wago.tools) is approved and
applied in config/gear.json. Nothing else below is applied yet: the routine prompt
and WAYPOINT.md change only with the owner's OK (WAYPOINT.md Hard rules). The new PC zip also needs his OK before it is copied to the PC.

## 0. New network source: APPROVED (the owner, card, 2026-11-25 12:26 CT)

`python3 -m waypoint.itemdb --build-cache` downloads 5 Forever client tables from
**wago.tools** (`https://wago.tools/db2/<Table>/csv?build=<build>&useHotfixes=1`), once per
client build. The owner approved it on a card on 2026-11-25 at 12:26 CT ("Yes, approve
wago.tools"). `config/gear.json` now has `client_tables_download.approved: true`, and
`approved_by` records who approved it and when. Set it back to `false` to stop the download;
only a literal `true` enables it. The warcraft-forever connector names the same URLs as its
own source.

Without the cache there are no AH candidates, class masks or item sets. Owned items, the
connector export and goal lines still work, and the report says so in a note.

## 1. Routine `wow-forever-daily-report`: add after the daily snapshot / import steps

```
Inventory and gear (after import_snapshot):
- PC online: run the zip a second time with --inventory, read-only, JSON to stdout:
  & "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -B "$env:USERPROFILE\Waypoint\engine\waypoint-pc.zip" --inventory --input "<WOW>\_forever_\WTF\Account\<ACCOUNT>"
  Save the output on the box as cache/pc/inventory-<date>.json, then:
  cd /workspace/waypoint && python3 -m waypoint.inventory --date <date> --pc-json cache/pc/inventory-<date>.json
  (exit 0 ok; 2 bad input, nothing written; 3 file written but the DB append failed - not fatal.
  A stderr WARNING "different content at an existing scan time" means the row was not updated.)
- PC offline: skip the PC step (or import the offline output: it never replaces that day's
  good scan). gear_upgrades uses the newest inventory file on or before the date whose
  pc_status is "ok" and prints its date.
- Always: python3 -m waypoint.gear_upgrades --date <date> --fetch-ah --lines
  It never fails because the AH is down (it adds a note and uses the previous gear price cache).
  It uses Blizzard API gear (level 10+, at most 7 days old), else the inventory's addon gear scan. Forever data only:
  the warcraft-forever connector export, then Forever client data.
  Gains are estimates (marked "est."). Weapon DPS, armor, trinkets and relics are not scored.
  Weapons are never suggested for Garanley/Norordale (score_weapons false) and are labeled
  "stats only" for the others.
- Once per client build (approved, section 0): python3 -m waypoint.itemdb --build-cache.
  When warcraft-forever discover_data shows a new build, change config/gear.json client_build first.
- Optional, for suggested items whose stats_source is "computed" (in reports/gear/<date>.json):
  python3 -m waypoint.itemdb --missing <ids>, fetch those with the warcraft-forever connector
  (get_records, items, up to 50 ids), save the answer, then
  python3 -m waypoint.itemdb --merge-connector <file>, and rerun gear_upgrades. The merge
  refuses an answer from a different build than config/gear.json.
  (Scope of the 25 Nov check: computed stats matched the connector on all 161 exported items,
  comparing the stat ids both sources carry; effect stats are dropped by both.)
- Never store guildmate gear. Never buy anything: these are suggestions for the owner.
```

In the PC hash check line, replace the accepted hashes with the new zip's sha256 (see
dist-pc/README.md; this PR's rebuilt zip). The old 762f24c2… zip still works for the daily
snapshot, but it has no `--inventory`.

Report format, inside "one compact line per character":

```
Each character line ends with its gear line from gear_upgrades --lines:
- the best 1-3 upgrades, as "Slot: Item (+gain est., AH price | in your bags/bank/mail | reward
  source)"; or
- "no upgrades found (checked ...)", "upgrades not checked (...)" or "gear unknown".
Show "[Slot: stats unknown]" as printed.
Goal lines from config/tracked_items.json follow, e.g. Rosandale's "Rugged Leather banked: N / 600
(bags, bank, mail; bank scan <date>; inventory <date>)". Never drop the qualifiers:
- "at least N" when mail was never scanned
- "bank scan >7 days old"
- "addons disagree: ... (newer: ...)"
A swap that "loses <set> N-pc bonus" is always listed after the swaps that keep every set bonus;
keep that note when you show it. Keep "[gear as of <date>]" / "[AH prices from <date>]" and any
"Gear notes:" line (AH not checked, no Forever item data).
```

The routine's character list is stale: it still names Quillmere and says to ignore Norordale.
Update it too. WAYPOINT.md's roster already overrides it.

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
   (waypoint/itemdb.py, downloaded from wago.tools once per build after the owner's OK).
   Armor/weapon proficiency also comes from Forever client data (SkillRaceClassInfo) and
   Blizzard's Forever class deep dives. What is still assumed: the skill is trained at the level
   it opens, and Shaman dual wield stays off (config/gear.json proficiency_note).
```

Layout, add:

```
- `waypoint/inventory.py`, `waypoint/itemdb.py`, `waypoint/gear_upgrades.py` — full inventory,
  Forever item data, per-slot upgrades (`config/gear.json` holds the estimated stat weights)
```

Hard rules, Blizzard API secrets bullet: in the 30-day sentence, after "delete `raw/blizzard-api/<date>/` folders older than 30 days", add:

```
and `reports/gear/<date>.json` files older than 30 days (they hold API-derived equipped gear;
scripts/blizzard_pull.py cleanup does both)
```
