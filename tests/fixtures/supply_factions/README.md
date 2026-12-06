# supply_factions fixtures (KGD-aca-standing-favor, daily snapshot v5)

Synthetic only: made-up characters (Fixa Ledger / Tallow / Quill / Moss), GUIDs
`Player-0000-0000F001`..`F004`, no account, Windows or realm names, no secrets.
Shapes follow the addons' saves as found on the PC on 2026-12-05 (discovery,
redacted) and the Blizzard API `reputations.json` layout.

- `SavedVariables/Mastercraft.lua`: Ledger (Alliance) has a header row (`h`,
  skipped) and an Azeroth Commerce Authority row (2586, s 5, v/lo/hi 4400 /
  3000 / 9000, `rep.t`); Tallow (Horde) a Durotar Supply and Logistics row
  (2587); Quill a rep scan without either faction; Moss no rep scan.
- `SavedVariables/EllesmereUIBags_Alts.lua`: Ledger `currency[3402] = 75`,
  Tallow a currency table without 3402, Quill no currency table; Moss is not
  in the file. `currencyMeta` holds kind flags, not a balance.
- `SavedVariables/Syndicator.lua`: a stale-looking value (999) that must never
  be opened or reported.
- `blizzard_reps/<slug>/reputations.json` (a dated raw pull folder in
  miniature): Ledger says Honored 9500 for 2586 (Mastercraft must win) and has
  2587 Neutral 100 (fills the null); Quill has 2586 tier 4 / Friendly (tier is
  never mapped) and a 2587 row whose `raw` is a string (skipped); Tallow's file
  is truncated JSON (a warning, left null).
- `tracked_characters.json`: the four characters above.
