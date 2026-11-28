# Lockout source fixtures (T-009)

No real names, character ids, GUIDs, account ids, tokens, or hostnames.

- `forever_2026-11-27/`: a `raw/blizzard-api/<date>/` folder in the shape the
  daily pull wrote on 2026-11-27 09:29 CT, with names and ids replaced
  (Testa Alpha, Testb Beta, Testc Gamma, Testg Guildmate; ids 1001-1009).
  `encounters_raids.json` really is links-only on Forever: HTTP 200 with
  `_links` and `character`, no `expansions` key. `encounters_dungeons.json`
  is only `_links`, even for a character whose statistics show 15 dungeon
  boss kills. `testb-beta` is a 404 (under level 10 or hidden).
  `testg-guildmate` is a guildmate (the pull never fetches their encounters).
- `raids_with_kills.json`: synthetic. The Retail shape the endpoint would
  have if Forever starts filling it: `expansions[].instances[].modes[]
  .progress.encounters[]` with `completed_count` and `last_kill_timestamp`
  (epoch milliseconds). Kills at 2026-12-17 21:00 and 22:00 CT
  ("Test Raid One") and 2026-12-10 21:00 CT ("Test Raid Two").
- `raids_zero_kills.json`: synthetic. Same shape, every `completed_count` 0.
