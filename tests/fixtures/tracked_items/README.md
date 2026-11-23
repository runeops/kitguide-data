# tracked_items fixtures (T-003)

Synthetic only: fake characters (Testa Banker, Testo Stale, Testi Nobank,
Testu Noinv, Testy Extra), fake GUIDs `Player-0000-0000F001`..`F005`, made-up
counts. Written in the shape Mastercraft saves (`MastercraftDB.chars`,
`MastercraftDB.inv[GUID] = {bags, bagsScanned, bank, bankScanned, mail,
mailScanned}`; source: Mastercraft `Inventory.lua`).

- Field names follow the writs block: `bags` / `bank` / `mail`,
  `bags_scanned_ct` / `bank_scanned_ct` / `mail_scanned_ct`.
- Testa Banker: bags 40 / bank 500 / mail 20 Rugged Leather (8170), all
  scanned; target 800 by saved name -> 560 / 800.
- Testo Stale: bank scanned 2026-11-15 09:00 CT (8 days before 23 Nov ->
  bank_stale), mail never scanned (partial total 65); target 50 by GUID.
- Testi Nobank: bank never scanned -> bank and total unknown.
- Testu Noinv: no inventory entry -> all-unknown tracked_items rows (a goal
  stays visible as `unknown / N`).
- Testy Extra: in the data but not a tracked character -> warning.
- `tracked_items.json`: targets incl. "Missing Person" (not in the data ->
  warning) and a second item, Thick Leather (4304), without targets.
- `tracked_characters.json`: synthetic roster for `--tracked-characters`;
  "Testn Ever" is in no save (tracked_character_not_found warning).
- `v2_baseline/2026-11-22.json`: the real schema_version 2 output of the T-002
  code (ledger/t-002-item1 @ 03c1494) on this input with these characters
  (`modified_ct` pinned to 21:00 CT); v3 must refuse to diff against it.
