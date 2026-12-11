# Recipe sources cache (KGD-recipe-sources-v1)

`python3 scripts/recipe_sources_cache.py [--cache cache/questiedb]` (box only, never the PC) writes `<cache>/<pin>/recipe-sources.json` and prints
`recipe sources: N recipes, V vendor rows (QuestieDB <sha7>)`. Private use only: QuestieDB content is all rights reserved, so nothing from it is committed; `cache/` is gitignored.
Pin: `waypoint/questie_recipes.py` PIN (QuestieDB main, 2026-12-10) and LUA_SHA256 (its bundled linux-x64 Lua). Moving either is a reviewed code edit, never a flag.
First run: `git init`, `git fetch --depth 1` of exactly PIN, checkout, `rev-parse` must equal PIN, the Lua sha256 must match, then
`unshare -rn --kill-child <lua> tools/export-forever.lua --include-authored` (no network; it applies src/corrections/Forever). A mismatch or a failed isolated run stops with one fixed error; Lua never runs unisolated.
Children get only PATH, HOME, TMPDIR, LANG, SYSTEMROOT and GIT_TERMINAL_PROMPT=0 (no Blizzard keys); argv lists, no shell, 300 s. With all four combined files present there is no network and no subprocess call, and the bytes are the same.
In the data: every Tailoring (subClass 2) and Enchanting (8) recipe item (class 9) with item_id, spell_id (field 16; null when empty, which is every row at this pin), vendors (NPC, level, zone, first x/y in its own zone, faction A/H/AH/null as given). Spawn tables that mix positional entries with `[zoneId]=` entries are read by their keyed zones only.
Not in the data: drops (v2), required skill, prices, trainer-taught recipes (no item row). Zone names are the enum names title-cased; an unknown id reads `area <id>`. The join and report are v2.
Errors exit 2 with one fixed stderr line, no path. The cache is not locked: run one copy at a time. A depth-1 checkout is about 416 MB per pin; delete an old pin folder by hand.
