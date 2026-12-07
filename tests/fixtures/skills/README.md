# skills fixtures (KGD-profession-history-exchange-v1, skills/v1)

Synthetic only: made-up characters (Skilla Hide / Weave / Untracked / Ghost), GUIDs
`Player-0000-0000D101`..`D103`, a made-up guild value `Testers`, no account, Windows or
realm names, no secrets. Shapes follow Mastercraft's save: `chars[GUID].professions[] =
{name, icon, skill, max}`, `chars[GUID].updated`, and `history[GUID]["YYYY-MM-DD"] =
{g = copper, s = {[profession] = {first, last}}}` (positional pair, Lead 2026-12-07 08:24 CT).

- `SavedVariables/Mastercraft.lua`:
  - Hide: two professions (integer icons) saved out of name order; three history days saved
    out of date order: 12-03 gold only, 12-04 gold and skills (Skinning first = last),
    12-05 skills only (Leatherworking 255 -> 300). Has a guild value: never output.
  - Weave: one profession with a string icon and no `max`; no history table.
  - Untracked: saved, with history, but not in the roster: never output.
- `tracked_characters.json`: Weave, Hide, Ghost (Ghost is not in Mastercraft), in that order.

`contract/v1/examples/profession-skills.json` is the builder's output for these two files at
generated_at `2026-12-07T15:00:00Z`.
