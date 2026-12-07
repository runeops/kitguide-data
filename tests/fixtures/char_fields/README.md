# char_fields fixtures (KGD-bundle-char-fields-v1, daily snapshot v6)

Synthetic only: fake characters (Testa Shaman, Testo Druid), fake GUIDs (`Player-0000-0000C0F1`, `...C0F2`),
realm folder `91`. Shapes follow the addon sources on the box: Mastercraft 2.1.1 Data.lua (`durability`,
`bagsFree`, `bagsTotal`) and Polestar 0.4.2.2 (`PolestarCharDB.dungeonAttune` from Dungeons/Attune.lua,
`instanceRuns` from Maps/Instances.lua). Testa has both files (one closed and one open run, three
attunement lists, one of them a saved empty list); Testo has no durability, no bag counts and no
per-character Polestar.lua. tests/test_bundle_char_fields.py edits copies in a temp dir.
