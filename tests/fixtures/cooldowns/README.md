# cooldowns fixtures (KGD-profession-cooldowns, daily snapshot v5)

Synthetic only: made-up characters (Fixa Anvil / Shaker / Empty / Bare /
Broken / Drift / Ghost), GUIDs `Player-0000-0000C001`..`C005`, no account,
Windows or realm names, no secrets. Shapes follow Mastercraft's save
(`chars[GUID].cooldowns[spellId | "item<itemId>"] = {at, told, dur}` and
`cdKnown[key] = {prof, name, item?, dur?}`) as found on the PC on 2026-12-05
(discovery, redacted). The tests use CAST = 1795500000.

- `SavedVariables/Mastercraft.lua`:
  - Anvil: the Lead oracle, `[17187]` at CAST + 169200 with dur 169200; `[11479]`
    (own timer) earlier; `[17559]` at the same time as 17187 (sorted by name);
    `"item99999"` is not in `cdKnown` (skipped, as Mastercraft deletes it on load).
  - Shaker (no `updated`, so `scanned_at` is null): `"item15846"` Salt Shaker
    (cdKnown `prof = "Engineering"`, never read as the character's profession);
    `[18560]` Mooncloth `at = 0` (ready now, no dur); `[17560]` with an `at` in
    the past and no cdKnown entry (name `spell 17560`).
  - Empty: `cooldowns = {}`. Bare: no `cooldowns` table. Broken: `at = "soon"`
    (the whole field is null, "unreadable").
  - `cdKnown[17187].dur` is set: it is never used (only the saved `dur` is).
- `SavedVariables/Polestar.lua`: Drift is in Polestar only (not in Mastercraft).
  Ghost is in neither file.
- `SavedVariables/Syndicator.lua`: must never be opened.
- `tracked_characters.json`: the seven characters above.
