# Wayscribe fixtures (T-007)

Synthetic only. Fake characters `Testa Shaman` (journal) and `Testo Druid`
(character folder without `Wayscribe.lua`), fake GUIDs
(`Player-0000-0000000A`, `-0000000F`), a fake group-mate name, realm folder
`91`, no account folder name, no machine identifiers. Every value is made up.

The Lua shape copies the per-character `WayscribeCharDB` that Wayscribe
0.1.1 (schema 1) saved on the owner's PC, inspected read-only in place on
2026-11-27 (see `contract/v4/README.md` for the documented format):

- `meta.addonVersion` "0.1.1", top-level `schema` = 1.
- `months[YYYYMM].sessions`: array of `{s = start, e = end}` (Unix epoch seconds).
- `months[YYYYMM].days[YYYYMMDD]` (America/Chicago calendar day):
  `records` (typed events: `LEGACY_CHALLENGE` with `data.challenge` / `data.name`
  and `bf = true` when back-filled, `DEATH`, `LEVEL_UP`, ...) and `counters`
  (`skill[skillLine]` = profession skill-ups, `weaponSkill[skillLine]` = weapon
  skill-ups, plus jumps/travel/gold/quests/gather that T-007 does not read).
- `state.professions` / `state.weaponSkills` give skill-line names.
- `players` (other players met) and `WayscribeFootstepsDB` (paths) exist in the
  real file; they are here with fake values to prove they are never output.

Test-only data (not seen live, kept to prove the edges):
- one session with no `e` (an open session: counted, never given a length);
- one session after the report date (2026-11-25) and one in October;
- one session crossing CT midnight (23:30 -> 00:45), split 1800 s / 2700 s.

Inputs:
- `happy/`: Polestar.lua for both characters (so `pc_status` is ok) plus
  `91/Testa-Shaman/SavedVariables/Wayscribe.lua`.
- `schema2/`: the same journal with `schema = 2`, `addonVersion = "0.2.0"`
  (must exit 2 naming both schema versions, nothing written).
- `not_wayscribe/`: a `Wayscribe.lua` without a `WayscribeCharDB` table (exit 2).
- `tracked_characters.json`: the synthetic roster (passed with `--tracked-characters`).

Hand-checked expectations (report date 2026-11-24): 4 closed sessions,
15,300 s played (1,800 + 3,600 + 5,400 + 4,500), 1 open session, 12
skill-ups (1 + 10 + 1). 2026-11-23: 10,800 s, 10 skill-ups, 1 death.
For 2026-11-23: 12,600 s, 11 skill-ups, so the day diff is +2,700 s, +1.
