# daily_snapshot fixtures (T-002 item 1)

Input folders mimic `WTF/Account/<ACCOUNT>/` with only the two files the
script opens: `SavedVariables/Mastercraft.lua` and `SavedVariables/Polestar.lua`.

Provenance: the box has no raw SavedVariables copies (`pc/wtf/` holds empty
folders; the 23 Nov 03:09 CT scan parsed in place on the PC). These files are
written in the exact Lua shape the addons save (from their source under
`/workspace/research/shaman-addons/`) and carry the real values imported on
23 Nov 2026 (`scripts/write_snapshots.py`), the Blizzard API pull for
Rosandale's gear and Azeroth Commerce Authority standing (2,650 / 3,000
Neutral), and nothing else.

Stripped / replaced: account folder name (none), character GUIDs
(`Player-0000-0000000A`..`E`), no battletag, email, token or realm values.

Test-only changes, marked so nobody mistakes them for game data:
- Selorbrook's Mastercraft entry is an older save (level 8, 23:40 CT) than
  Polestar's (level 9, 23:42 CT) to prove the newest save wins.
- Polestar Rosandale xp/money differ slightly and are older, to prove
  Mastercraft wins on a newer save.
- Norordale and Tavrin Hollowfen entries were added to prove they are
  ignored. Since T-003 the characters come from `config/tracked_characters.json`
  (WAYPOINT.md roster): Norordale is now tracked, while Quillmere (Polestar
  only, deleted in game) and Tavrin stay untracked and must not appear;
  Garanley is in the roster but in no fixture save (tracked_character_not_found).
- `malformed/` is the first 1,500 bytes of `full/` Mastercraft.lua (a
  truncated save) and must fail with exit 2.

`expected.json` was produced once, then checked value by value against the
inputs above and the 23 Nov import (Rosandale 47 / 26g 84s 26c, Selorbrook 9 /
11s 65c, Rosanbrook 1 / 0, Quillmere 3 / 40c; Quillmere left the outputs in T-003). Tests set the input files' mtime
to 1795424940 (2026-11-23 03:09 CT) so `modified_ct` is stable.

`gear_real_shape/` (added after the first live PC run failed): Mastercraft gear
exactly as Waypoint read it on the owner's PC, 23 Nov 2026 — keyed by GUID,
`slots` a mixed Lua array (positional `nil` for empty slots, then `[10] =`,
`[15] =`), links in the `|cnIQ1:` quality form. The shirt link is the real
line; the [10]/[15] items (2400 "Test Gloves", 2401 "Test Cloak") are test
values in the same format. Rosanbrook's slot 1 is deliberately not a link to
prove a bad gear scan nulls `gear` with a note and the snapshot still succeeds.

`prices/us-111-2026-11-23.json` (item 2): the real us-111 pass from
`research/writs-cost-per-rep-us111-2026-11-23.csv` (forever-ah, 23 Nov 2026
9:25 AM CT) turned into the prices-file format: writ and item min unit buyout;
median/quantity were not recorded then (null). Crafted Solid Shot's 800c is
for 200 shots, so 4c a unit. `us-110-wrong-house.json` is the same data
relabelled us-110 and must be rejected. Every ranked net in the expected output
equals the research CSV's net_copper.

`day_before/` + `prev_snapshots/` (item 3): `prev_snapshots/2026-11-21.json` is the tool's own
output on `day_before/` (the `full/` Mastercraft save one day earlier, no
Polestar). Real values: gold 914,737c (Mastercraft gold history for 21 Nov) and
Leatherworking 195 (first value seen 22 Nov). Test values: level 46, xp
120,000/124,300, Commerce Authority 2,400, no head item, "Test Old Belt" (item
4999) in the waist, Selorbrook 900c. `prev_snapshots/2026-11-22.json` is a no_data day
that must be skipped.

(The folder is not named history/ because .gitignore ignores every history/ folder.)

`v1_baseline/2026-11-23.json` (review #2): `full/expected.json` as committed in
177c40f, i.e. the schema_version 1 shape of the first live PC run. It must
still validate against `contract/v1/` and must make a v2 diff exit 2 naming
both versions. `prev_snapshots/regen.sh` regenerates `prev_snapshots/`.

`full/` `MastercraftDB.inv` (review #5, writs held): the shape Mastercraft
saves (`Inventory.lua`: `inv[GUID] = {bags={[itemID]=n}, bagsScanned, bank,
bankScanned, mail, mailScanned, bagGear}`). Real values from the 23 Nov
import: scan times (Rosandale bags 22 Nov 8:40 PM, bank 7:09 PM, mail 7:02 PM
empty; Selorbrook bags 11:41 PM, mail 10:04 PM empty, bank never scanned) and
Rosandale's Iron Bar 12 / Heavy Leather 1+161 / Thick Leather 7+66 / Heavy
Hide 28. Test values: one Fine Leather Pants writ (264039) in Rosandale's
bags, two Heavy Leather Ball writs (264038) in the bank, Selorbrook's 2
Refreshing Spring Water (159), and the bag item 4500. The owner held no writs in
the real import. Rosanbrook has no `inv` entry on purpose.
`regen.sh` regenerates every expected output.

Daily snapshot v5 (KGD-aca-standing-favor): `full/SavedVariables/EllesmereUIBags_Alts.lua`
is synthetic (test values, same GUIDs as Mastercraft.lua): Rosandale has Merchant's
Favor `currency[3402] = 40`, Selorbrook a currency table without 3402, Rosanbrook
no currency table (Garanley and Norordale are not in it). Every expected output is
v5 now. `prev_snapshots/2026-11-21.json` and `2026-11-22.json` stay v4 (history,
never regenerated), so `expected-full-2026-11-23.json` is the v5-against-v4 diff
(`supply_factions.*` and `favor` in not_compared); `prev_snapshots/regen.sh` keeps
the v4 commands as comments. The ACA / DSL, API fallback and Favor cases live in
`tests/fixtures/supply_factions/`.

Daily snapshot v6 (KGD-bundle-char-fields-v1): every expected output above is v6 (regenerated with
`regen.sh`, not edited). `full/` Mastercraft.lua already carried `durability` 0.83 and `bagsFree` /
`bagsTotal`; no fixture here has a per-character Polestar.lua, so `attune_guide_steps_raw` and
`instance_runs` are null with the "no per-character Polestar.lua" reason. The 600 Rugged Leather target
left `config/tracked_items.json`, so `tracked_items[].target` is null. `prev_snapshots/2026-11-21.json`
stays v4 history. The v6 field cases live in `tests/fixtures/char_fields/`.
