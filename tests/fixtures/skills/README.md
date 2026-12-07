# skills fixtures (KGD-profession-history-exchange-v1, skills/v1)

Synthetic only: made-up characters (Skilla Hide / Weave / Untracked / Ghost), GUIDs
`Player-0000-0000D101`..`D105`, a made-up guild value `Testers`, no account, Windows or
realm names, no secrets. Shapes follow Mastercraft's save: `chars[GUID].professions[] =
{name, icon, skill, max}`, `chars[GUID].updated`, and `history[GUID]["YYYY-MM-DD"] =
{g = copper, s = {[profession] = {first, last}}}` (positional pair, Lead 2026-12-07 08:24 CT).

- `SavedVariables/Mastercraft.lua`:
  - Hide: two professions (integer icons) saved out of name order; three history days saved
    out of date order: 12-03 gold only, 12-04 gold and skills (Skinning first = last),
    12-05 skills only (Leatherworking 255 -> 300). Has a guild value: never output.
  - Weave: one profession with a string icon and no `max`; no history table.
  - Untracked: saved, with history, but not in the roster: never output.
  - Two older saves under tracked names, both with a `Mining` profession that must never be output
    (mastercraft_chars' newest-scan rule; scan stamps from `inv` and `gear`):
    - `Skilla HIDE` (D104, the same name as Hide but for case, with history): its scan is older than
      Hide's, though `HIDE` sorts before `Hide`.
    - `Skilla Weave` again (D105): `bagsScanned = 1e999` (parses as infinity: counts as no stamp, never
      an OverflowError) and `mailScanned` equal to Weave's gear scan, a tie: the first by name, then key
      (D102), whatever the file order.
- `tracked_characters.json`: Weave, Hide, Ghost (Ghost is not in Mastercraft), in that order.

`contract/v1/examples/profession-skills.json` is the builder's output for these two files at
generated_at `2026-12-07T15:00:00Z`.
