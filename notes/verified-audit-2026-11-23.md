## Verified addon audit — 2026-11-23 3:15 AM CT (supersedes the earlier Keep / Cut lists below)

> **Later decisions by the owner override this note:** cut totalRP3, Manners, and Attune (use Polestar's attunement guide); keep Quickdraw, Blizzard Skins, and Damage Meters (enable on Rosandale). Guildmate data comes from the public Armory/API roster, not Attune. The current list is the "Final cut list" at the end of `addons.md`.

Method: for every non-core addon, read the installed TOC (Title/Notes/Version) and grepped its Lua for integrations; read the core addon's own code for the feature it might duplicate; read the CurseForge page where noted ("page ✓"). Steward's `config/feature-owners.json` / `docs/OVERLAP.md` / `config/addon-plan.json` were used as a primary input; where the owner's newer instruction (EllesmereUI + Polestar are core, everything else fills gaps) disagrees with that contract, the conflict is flagged. Read-only: nothing on the PC was changed.

### Core facts verified in code (Polestar 0.4.2.2, EllesmereUI 9.9.2)
- **Polestar rare alerts: real.** `Polestar/Rares/Detect.lua` (vignettes, nameplates, target, mouseover), `Rares/Toast.lua` (alert card with Target / Show rare / Set waypoint), `Rares/Pins.lua` (map pins), `Rares.History()`. Its Codex even lists RareScanner as a data source.
- **Polestar spell-training cards: real.** `UI/SpellCards.lua` + `QoL/Spells.lua`: at level-up, "N new spells to train", total cost, where to train, "Show me" arrow (`qol.levelUpSpells`), plus old-rank detection/upgrade on bars (`qol.oldRanks`).
- **Polestar gear upgrade tooltips: real.** `Gear/Tooltip.lua` ("Polestar +12.4% upgrade · Head", Best pick on rewards), `Gear/Bags.lua` (bag arrows on Blizzard, EllesmereUI, Baganator, BagSmith bags; `gear.bagArrows`), `Gear/FLB.lua` (reads ForeverLevelingBiS API v2 when Stat weights = Automatic and `gear.useFlbis` on).
- **Polestar arrow + TomTom stand-in:** `Nav/Arrow.lua`; `Nav/Journey.lua` answers TomTom's `AddWaypoint`/`RemoveWaypoint`/… calls and claims `/way` when TomTom is absent (`nav.answerTomTom`, **off by default**).
- **Polestar defers to EllesmereUI QoL:** `QoL/QoL.lua` COVERED table: sellJunk, autoRepair, repairGuild, fastLoot, skipGossip, hideErrors → EllesmereUIQoL; acceptPartyFriends → EllesmereUIFriends (Polestar's toggle defaults off while the EUI module is enabled).
- **EllesmereUI Forever Essentials has a full fishing module:** `EllesmereUIForeverEssentials_Fishing.lua` — Fishing Key (casts, equips pole, applies lure, Reel In via soft interact, Bobber Indicator), Double-Click cast, Fishing Sounds. All off by default. (Earlier note "EUI has only a fishing key" was wrong.)
- Other EUI Forever Essentials features relevant below: Gathering Skill in Tooltips, Junk Items window, Flight Timer, Uprank, Most Valuable Reward, Map Reveal / Map Travel pins / Zone Levels, Loot Feed with gold-per-hour.

### Verdicts — non-core addons

**Protected (never cut, never replace)**
- **Wayfarer = Emberkeep 0.1.0** (author: the owner; "Emberkeep remembers your nights in Azeroth: the pictures, where you were, who was with you"; built on Rambleon 0.5.0). Not a compass/journal and not a voice pack. Steward contract: owner of "chronicle", `protected: existing local workflow; never automatic reconciliation or replacement`. Live data: `WayfarerDB` 789 KB on Rosandale, 67 KB Selorbrook, 9 KB Quillmere. No core overlap. **Keep — protected.**

**Near-core**
- **Mastercraft 2.0.9-hotfix** (page ✓ https://www.curseforge.com/wow/addons/mastercraft, current 2.1.1). Profession guides 1-300, recipe book, AH costs/profit, item tracker, cooldowns, alts, crafter network. Steward owner of "professions". SavedVariables `MastercraftDB` (4.3 MB): `recipes[<GUID>][<profession>].list[] = {id, name, learned, diff, reagents, output…}` (110 learned / 786 not-yet rows so far, only Cooking/First Aid scanned — open each profession window once per character), `chars[<GUID>].professions{name, skill, max}`, `chars[<GUID>].cooldowns`, money/played/rep/xp, `inv[<GUID>].bags/mail/bagGear` item counts. Cooldown tab tracks Salt Shaker, Mooncloth and all transmutes (`Tabs/Cooldowns.lua`). **This replaces DataStore_Crafts and a separate cooldown tracker — do not add either.** **Keep with settings:** gathering nodes off (`nodesMinimap`, `nodesWorldMap`, `nodesMapButton` → GatherLite owns), Angler fishing bar / one-key cast off (EUI FE Fishing owns), Loot advisor overlays off (LootTriage), mail/bank auto-actions off (Posty), Trade board optional. Leave its Alts page unopened (Bags: Alts owns the alt browser; the data overlap is harmless). Prices: `Prices.lua` uses Auctionator's price when newer — keep Auctionator as the scanner. Network: `Network.lua` sends addon messages on a hidden CHANNEL and WHISPER for Crafters (Steward records the owner authorized guild recipe queries).

**Cut — the core addon does the same job (verified)**
- **TomTom v4.4.1** — dup of Polestar's arrow + TomTom stand-in + `/way`. Set Polestar `nav.answerTomTom` ON after removal so Books on Map, ForeverLevelingBiS, GatherLite and What's Training right-click waypoints land on Polestar's arrow. Loss: Books on Map's "send whole route" needs real TomTom or Shortest Path (its own route tracker still works). ⚠ Conflicts with Steward contract (TomTom = sole arrow).
- **RareScanner 1.60.1.11** (page ✓) — its core job (nearby rare/treasure alert + map icons) is duplicated by Polestar Rares. Unique extras: loot explorer/filters, rare routes, custom NPCs, scan macro — collection-oriented, low value on Forever. 479 KB of sighting history stays in WTF. ⚠ Conflicts with Steward contract (RareScanner = sole scanner, Polestar rares off).
- **BetterFishing v66** (page ✓: single-key cast & hook, double-click cast, enhanced sound) — full dup of EUI Forever Essentials Fishing. Turn EUI FE Fishing Key / Double-Click / Fishing Sounds on. ⚠ Steward contract names Better Fishing as owner.
- **GearQuestForever 1.3.3 + 12 class/ItemStats/Languages packs** — decided: Polestar + ForeverLevelingBiS own upgrades. ⚠ Steward owner was GearQuest.
- **Syndicator 293** — the owner chose EllesmereUI Bags: Alts. ⚠ Conflicts with Steward contract ("inventory search: Syndicator"; Mastercraft rule text also names Syndicator).
- **QuestieTrace 1.13.2** — "Data collection addon for Questie" (Questie lists it only as an optional dep). No icons. 48 KB SV of collected traces.
- **EllesmereUIMythicTimer** — "Mythic+ Tools"; Forever has no M+.
- **Mastercraft_Inbox 2.0.6** — "Craft requests from your crafter page on getmastercraft.com"; load-on-demand; SV is 26 bytes (never used). Cut unless he starts using the website crafter page.
- **Narcissus_BagFilter 1.0.2** — "Bag item search suggest and auto-filter"; EllesmereUI Bags has its own search box. Partial (suggestions are extra), load-on-demand. Disable.

**Keep with settings (gap-fillers; overlap partial, named)**
- **ForeverLevelingBiS v1.4.5** (page ✓, 1.4.7 out) — Polestar's gear data source. Both FLB ("Bag upgrades", `bagMarks`) and Polestar (`gear.bagArrows`) draw arrows on EllesmereUI bags → turn FLB's Bag upgrades OFF (Polestar's arrow already uses FLB's gains). Both add a tooltip score line → keep one (FLB tooltip setting name unverified). DialogueUI: FLB registers `DialogueUIAPI.AddItemEvaluator` (BEST tag) — Polestar has no DialogueUI hook, so keep FLB's.
- **GatherLite 8.4.15** (page ✓) — node-history DB, zone routes, fish catch areas. `openmap.lua` uses `OpenMapAPI` (pins on OpenMap). Keep Polestar "While you're here" gather spots off (`behavior.whileHereGather`, default off) and Mastercraft nodes off. No core equivalent for gather circuits.
- **NodeSight 3.2.1** (page ✓, 4.0.3.4 out) — sparkles on nearby herbs/ore/chests/bobber, Herb/Ore auto-switch, skill in tooltip, Collecting (beta). Page: Blizzard hotfix removed minimap node reading, so Steward's "minimap labels only, sparkles off" leaves it doing almost nothing. Turn sparkles ON (accept its Interact Key CVar changes) and Herb/Ore Switch on a character with both skills; Collecting OFF (GatherLite owns map pins). Skill tooltip duplicates EUI FE "Gathering Skill in Tooltips" → keep one. ⚠ Possible CVar contention with EUI FE Fishing Reel In (both use soft interact) — unverified in game.
- **What's Training? 11.4.9** (page ✓) — spellbook tab of every trainer spell with costs, ignore list, `/wt`; Forever profession tab of recipes. Polestar only announces at level-up. Partial → keep for planning; set its profession tab off (`WT_HideProfessionTab`; Mastercraft owns professions); waypoint provider → Polestar via the TomTom stand-in. Lean option: cut if the level-up card is enough.
- **LootTriage 1.2.1** (page ✓) — loot-window coin on loot worth more than your junk, numbered delete borders in bags; Auctionator API v1 prices (off by default → turn on); supports EllesmereUI bags. Partial overlap with Polestar bag-space junk button (`qol.bagSpace`), EUI FE Junk Items window and Mastercraft loot advisor → turn EUI FE Junk Items and Mastercraft advisor off.
- **CampingKit 1.11.1** (page ✓) — tent launcher for campfire, camp objects, sleeping bag, food/drink/weapon-buff slots; camps others dropped on map. Overlaps: Camp Benefits timer vs Polestar `qol.boostedRest`; Well Fed / weapon timers vs EUI AuraBuffReminders → turn CampingKit's Well Fed + weapon-buff timers/glows off (Steward rule), keep one camp timer.
- **Manners 1.11.40** (page ✓) — reciprocal buff prompt. Turn off its "Myself" self-buff/consumable reminders (EUI AuraBuffReminders owns), chat-request scanning and in-character chat lines.
- **FullManaForever 0.9.15** (page ✓) — lights the right mana potion/rune/gem/spell (Mana Tide for shaman), 5-second-rule mana bar. EUI Resource Bars has no 5SR (grep). Keep; hide its mana bar only if EUI's suffices.
- **Posty_Forever 1.0.11** (page ✓) — Postal port; no EUI mail module. Turn off Express Alt-Click auto-send defaults (Steward).
- **Attune 16001-44** (page ✓) — attunement chains + guild survey. Partial overlap with Polestar `Dungeons/Attune.lua` (this character's progress + walking guide). Keep for guild/alt view (raids Dec 9); use Polestar's guide to walk it.

**Keep (no verified overlap)**
- **ForeverQuestTint 0.7.6** (page ✓) — tints non-vanilla quests; integrates DialogueUI, EUI skin + EUI tracker (`EllesmereUI.RegisterQuestTrackerRow`), Questie !/? tint, DungeonJournal quests tab.
- **Books_on_map_Forever 2.3.3** (page ✓) — 38 library books on map/minimap, list, route, group sharing; pins sit above OpenMap's art.
- **ItemRack Universal 4.58** — equipment sets; Polestar only offers single upgrades. Keep auto event swaps off.
- **BugSack v12.1.9 + !BugGrabber v12.1.1** — error capture/viewer.
- **SpokenContributions 3.12.0** — Steward records the owner asked (15 Nov) to keep every Spoken module incl. contributions. (Earlier "trim" reversed.)
- **Narcissus 1.8.7c** (+Achievements, Barbershop, Database_Item, Database_NPC, GamePad all load-on-demand) — photo mode/paperdoll; Steward owner of "photos". GamePad off unless he uses a controller.
- **totalRP3 3.5.5 + Data** — Steward owner of "roleplay"; a 17 KB profile exists. Usage unverified — ask before removing.

### Core-vs-core overlaps to settle (one owner each)
- Flight timer: EUI FE Flight Timer vs Polestar `trackers.flight`.
- Old spell ranks: EUI FE Uprank (auto-swaps) vs Polestar `qol.oldRanks` (asks).
- Reward marks: EUI FE Most Valuable Reward vs Polestar reward marks / FLB BEST in DialogueUI.
- Map: EUI FE Map Reveal / Map Travel / Zone Levels / Map Fade vs OpenMap (+ Polestar Reveal) → OpenMap owns.
- Quest DBs: QuestieDB + Polestar_QuestDB — `qol.questDB` off if Polestar markers/tooltips are off.

### Not needed any more
DataStore / DataStore_Crafts / AddonFactory / DataStore_Characters and Profession Cooldown Tracker Forever — Mastercraft already saves recipes and cooldowns.

### Still missing
- **DBM-Raids-Vanilla** before raids open Dec 9.
- Not recommended: Shortest Path Forever (Polestar can hand off to it, but it would be a second navigator); HealBot (Steward owner of group frames, not installed; EUI Raid Frames cover it).
