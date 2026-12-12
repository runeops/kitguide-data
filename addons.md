# Addon collection audit

## Status after the owner's Addonwell cleanup — 2026-11-23 9:08 AM CT

Source: the collection the owner exported from Addonwell (`pc/addonwell-collection-2026-11-23-0906.json`, 19 addons). It lists only addons Addonwell manages, not the real AddOns folder. The PC was offline, so check the folder next time it's online.
- **Done:** cut GearQuest + packs, TomTom, Syndicator, Attune, BetterFishing and FullManaForever. Updated Mastercraft to 2.1.1 and ForeverLevelingBiS to 1.4.7.
- **DBM is gone entirely** (Core and dungeons too). The owner's answer: he'll add the DBM "WoW Forever" files (Core + Dungeons) and DBM-Raids-Vanilla before Dec 9.
- **Wayscribe:** not added yet. The owner is still adding it.
- **Wayfarer/Emberkeep:** installed outside Addonwell, per the owner. Still protected.
- **EllesmereUI Bags: Alts is missing.** It's a separate addon (by Kiroma, https://www.curseforge.com/wow/addons/ellesmereui-bags-alts, 0.12.0, Forever file), not bundled with EUI, so it still needs installing to replace Syndicator. Wayscribe: https://www.curseforge.com/wow/addons/wayscribe (0.1.1-forever).
- **Optional:** NodeSight 3.2.1, with 4.0.3.4 out.

- **9:19 AM CT update:** the owner added Wayscribe and EllesmereUI Bags: Alts in Addonwell (`pc/addonwell-collection-2026-11-23-0919.json`, 21 addons). Still pending: DBM Forever files + DBM-Raids-Vanilla before Dec 9.


Based on the installed AddOns list saved at `pc/addons-installed-2026-11-23.txt` (read-only, Monday Nov 23, 2026, America/Chicago). Nothing was installed, uninstalled, or changed on the PC.

The owner’s rule: EllesmereUI and Polestar Guides are the most important. Everything else only fills a gap, with as little overlap as possible. He also named as core: Questie (icons only), OpenMap, Spoken, DialogueUI, Dungeon Journal (installed folder: **ForeverDungeonJournal**, ExehnTV’s DungeonJournal), Auctionator, and DBM with dungeon modules.

---

## Verified addon audit — 2026-11-23 3:15 AM CT (supersedes the earlier Keep / Cut lists below)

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
- **Wayfarer = Emberkeep 0.1.0** (author: the owner; "Emberkeep remembers your nights in Azeroth: the pictures, where you were, who was with you"; built on Rambleon 0.5.0). Not a compass/journal and not a voice pack. Steward contract: owner of "chronicle", `protected: existing local workflow; never automatic reconciliation or replacement`. Live data: `WayfarerDB` 789 KB on Rosandale, 67 KB Selorbrook, 9 KB Veilwind. No core overlap. **Keep — protected.**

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

---

## Core (already installed — keep)

| Addon | Role |
|---|---|
| **EllesmereUI** + its interface modules | The UI: frames, bars, nameplates, bags, chat, tracker skin, Forever Essentials |
| **Polestar** + Codex, Guides, Nav, Options, QuestDB, ItemDB, Looks, SkinAPI | Guides, walking arrow, travel planner, profession routes, gear advice, lookup |
| **Questie** + **QuestieDB** | NPC and quest icons on the map and minimap only (trim settings below) |
| **OpenMap** | Seamless world map |
| **Spoken** + voice packs (Quests, Places, Readables, Bosses) | Reads quest text, gossip, places, books and boss stories aloud |
| **DialogueUI** | Replaces the quest/gossip window; officially works with Spoken |
| **ForeverDungeonJournal** | In-game dungeon journal (quests, loot, maps). `/dj` |
| **Auctionator** | Auction house: prices, scan, posting, shopping lists. Polestar can send its materials list to it |
| **DBM-Core**, **DBM-GUI**, **DBM-StatusBarTimers**, **DBM-Party-Forever**, **DBM-Party-Vanilla** | Boss timers. Party-Forever is Forever dungeons; Party-Vanilla covers Uldaman, ZF, Maraudon, etc. |

**Syndicator** is also already installed and should stay. It is not a second bag UI. It is plusmouse’s inventory backend (the same author as Auctionator). It tracks bags, bank, mail, auctions, guild banks, gold and currencies across characters, with `/syns` search and tooltip counts. It can run **without** Baganator, and Baganator is not installed, so it does not fight EllesmereUI Bags.

It writes account-wide data to `WTF/Account/<account>/SavedVariables/Syndicator.lua`. Bank and mail update after those windows are opened, then logout or reload — same caveat as other trackers. **It does not save learned recipes or profession cooldowns.**

~~That settles the earlier alt-inventory question: **do not add EllesmereUI Bags: Alts, DataStore_Containers, DataStore_Mails, or the Altoholic UI.** Syndicator already covers that gap. Waypoint can read the Syndicator SavedVariables once each character has been logged into and has opened bank and mail.~~ **Superseded:** the owner chose EllesmereUI Bags: Alts and cut Syndicator (2026-11-23).

---

## Keep (superseded by the verified audit above — kept for history)

- **Syndicator** — alt bags, bank, mail, gold, auctions. See above. Do not install Baganator on top of it.
- **BugSack** + **!BugGrabber** — tiny error log. No overlap.
- **Posty_Forever** — open / cash all mail in one click (Postal for Forever). Syndicator only records mail; it does not open it.
- **ItemRack** + **ItemRackOptions** — equipment-set swaps. Core does not do this.
- **CampingKit** — Forever camp objects and camp-buff timers. Polestar only tracks Boosted Rest / the sleeping-bag cooldown. Keep if he camps.
- **BetterFishing** — fishing helper. He fishes in Tanaris. EllesmereUI Forever Essentials has only a fishing key. Keep for the farm.
- **NodeSight** — sparkles on nearby herbs, ore, chests and (optionally) skinnable corpses. Useful on the turtle / scorpid farm and later for Root. It changes Interact Key CVars while sparkles are on; turning sparkles off restores them. Leave its “Collecting” map icons off, so it does not also paint node maps.
- **FullManaForever** — mana-potion / 5-second-rule helper. Rosandale is a shaman. EllesmereUI resource bars do not do this.
- **LootTriage** — vendor / disenchant / auction on loot. Not an AH tool; does not replace Auctionator.
- **Manners** — buff nearby players. Small grouping helper. UIForever lists it as “Works with gaps.” Optional, but not an overlap.
- **Attune** — instance attunement / key tracking. Useful later for raids (Dec 9) and some dungeon attunes. Not a boss mod.
- **ForeverQuestTint** — tints quest titles in the log. Light visual; not a quest helper.
- **Books_on_map_Forever** — marks lore books on the map. Spoken reads books; it does not place them on the map. Optional keep.
- **ForeverLevelingBiS** — **keep**, and let Polestar use it as the gear-score source. Polestar’s built-in weights for a level-47 Elemental shaman are half Season of Discovery sims; FLB’s are Forever-specific. Full comparison is in the section at the end. In FLB, pick Elemental as the main spec and add Restoration as an off-spec.

---

## Cut (superseded)

Replaced by **Verified addon audit — 2026-11-23 3:15 AM CT** at the top of this file. The old list wrongly cut Wayfarer (it is Emberkeep), Mastercraft, What's Training and GatherLite, and wrongly kept Better Fishing and Syndicator.

---

## Trim (keep the addon, disable unused modules)

### DBM — disable the retail pack

Keep: `DBM-Core`, `DBM-GUI`, `DBM-StatusBarTimers`, `DBM-Party-Forever`, `DBM-Party-Vanilla`. Optional: `DBM-WorldEvents`, `DBM-VPVEM` (voice pack, only if he wants spoken boss calls).

Disable, they do nothing on Forever:

- `DBM-Midnight`, `DBM-Raids-Midnight`, `DBM-Lairs-Midnight`, `DBM-Party-Midnight`
- `DBM-Delves-Midnight`, `DBM-Delves-WarWithin`, `DBM-Party-WarWithin`
- `DBM-Party-BC`, `DBM-Party-WotLK`, `DBM-Party-Cataclysm`, `DBM-Party-MoP`, `DBM-Party-WoD`, `DBM-Party-Legion`, `DBM-Party-BfA`, `DBM-Party-Shadowlands`, `DBM-Party-Dragonflight`
- `DBM-Brawlers`, `DBM-Challenges`

He does **not** have `DBM-Raids-Vanilla`. Add that before raids open on Dec 9. Do not also install BigWigs.

### EllesmereUI

Disable **EllesmereUIMythicTimer**. Keep Forever Essentials; turn off its map tools that OpenMap now owns (checklist below). Leave other EUI modules on — they are the UI.

### Polestar

Keep Codex, Guides, Nav, Options, QuestDB, ItemDB, Looks, SkinAPI. Disable **Polestar Arcade** unless he plays the mini-game. Disable unused **Skin_\*** packs (keep only the skin he actually uses, or none if he uses the default / EllesmereUI look). Disable unused **locale** packs; keep English only. Guide packs: if Horde or unused-race folders exist as separate addons, disable those; if they are one compiled pack, leave it (unused guides usually stay on disk until opened).

### Questie

Keep Questie + QuestieDB. Disable **QuestieTrace**. Then trim Questie itself to icons (checklist below).

### Spoken

Keep the voice packs he wants to hear (Quests is the important one; Places, Readables and Bosses are optional). Disable **Spoken Contributions** if he does not want to upload lines.

### Narcissus (Achievements, BagFilter, Barbershop, Database_Item, Database_NPC, GamePad)

Optional dressing-room / showcase addon. If he uses it, **disable Narcissus BagFilter** (it overlaps EllesmereUI Bags). Disable GamePad unless he plays on a controller. If he never uses the dressing room, cut the whole stack.

### DialogueUI and Spoken together

These are complementary, not duplicates: DialogueUI is the window, Spoken is the voice. In Spoken, use DialogueUI’s window (or voice + in-window highlighting), not Spoken’s large standalone window as well.

---

## Settings checklist (so one addon owns each feature)

### Questie — icons only (`/questie`)

Keep on: **Enable Icons**, **Enable Map Icons**, **Enable Minimap Icons**, and the “Show icons for…” entries he wants (available quests, objectives, turn-ins).

Turn off:

- Tracker tab: **Enable Tracker** (would replace EllesmereUI’s quest tracker)
- Auto tab: **Auto Accept**, **Auto Complete Quests** (Polestar owns guide auto-accept)
- General > Tooltip Options: **Enable World Tooltips**, **Show quests in NPC tooltips**
- Nameplates (defaults are on): **Enable Nameplate Quest Objectives**, **Enable Target Frame Quest Objectives** (Polestar and EllesmereUI nameplates)
- Map tab: map and minimap **waypoints** (Polestar owns the arrow). Realmfirst’s Nov 2026 settings read calls these the Map-tab waypoint toggles; labels are along the lines of Enable Map / Minimap Waypoints
- General: **Enable Instant Quest Text** (duplicate of Polestar), **Show Map Coordinates**, **Show Minimap Coordinates** (OpenMap / Polestar), **Show custom quest frame icons** (fights DialogueUI)

Questie still loads **QuestieDB** even when trimmed. There is no official Forever icons-only alternative (pfQuest and ClassicCodex have no official 1.60.1 build). That database is the cost of the icons he prefers.

### Polestar — leave the guide, hand icons and the journal to the others

`/polestar options map`:

- Leave **Available quests**, **World map objectives**, **Turn-ins**, **Minimap markers** **off** (they already default off). If he turned them on and found them ugly, that is why.
- Keep **Guide pins on the world map** and **Guide pin on the minimap** on unless he also dislikes the current-step pins and spawn areas. Those are the guide, not Questie’s icon set.
- Leave rares, treasures, dungeon entrances, flight masters, boats, inns and service icons **off**. OpenMap owns travel / entrance pins; Polestar rares would duplicate the alerts he can keep in Polestar’s alert settings, or RareScanner which should be cut.
- **Unexplored areas**: set to **Hidden** (default is “Revealed and tinted”) so OpenMap owns fog / unexplored.
- **Zone level ranges**: off if OpenMap already shows them; otherwise leave on.

`/polestar options discovery`: turn **Dungeon Journal** (`dungeons.enabled`) **off**. ForeverDungeonJournal owns the journal. Keep Polestar’s “pick up / hand in the dungeon quests” guide steps; that is routing, not a journal.

`/polestar options questing` — important with Spoken + DialogueUI:

- **Accept guide quests** and **Turn in guide quests** default **on**, and will skip the dialogue window Spoken and DialogueUI are for. Turn both **off** if he wants to hear and read quests; he can still accept by hand. Hold Shift skips a single automation when they stay on.
- **Skip single-option gossip** and **Pick what the step asks for** also skip dialogue. Turn off for the same reason, or leave on and use Shift.
- **Quest tooltips** can stay on, or go off if he prefers Questie’s (but Questie tooltips should be off in the icons-only trim).
- **Nameplate icons**: leave off (default). EllesmereUI owns nameplates.
- **Quest database** (`qol.questDB`, ~5 MB): can go off if quest markers and Polestar quest tooltips are off, to avoid running two quest databases (QuestieDB + Polestar’s).

Auctionator: leave Polestar’s `/polestar ah` materials list on. It feeds Auctionator; it is not a second auction house.

### OpenMap (`/openmap` or the map menu)

- Keep **Polestar trail dots** on, and **Questie’s quest icons** on.
- OpenMap owns dungeon/raid entrances, boats, flight paths, unexplored / darken, and **Fade while moving**.
- Leave OpenMap’s **Vendors, spirit healers and rares** off unless he wants them; the author still flags that part for performance. Polestar’s Nearby services button can point at a vendor without painting the map.
- **Show places to explore** is Explore-achievement outlines, off by default; 0.8.13 fixed lag with it on. Optional.
- Do not also run Leatrix Maps or Mapster (neither is installed).

### EllesmereUI Forever Essentials (`/eui`)

Turn off the map tools OpenMap now owns: unexplored reveal, fade-while-moving, and pins for transports, instance entrances and flight points. Keep the threat meter, flight timer (or leave it off if Polestar’s flight timer is enough — they overlap), junk window, auto-uprank, and gathering-skill tooltips.

### Spoken + DialogueUI + Polestar

Spoken = voice (not just quest TTS: also gossip, places, books, bosses). DialogueUI = the visual dialogue panel, with a Listen button and word highlighting from Spoken. Use DialogueUI as the display. Do not also use Spoken’s large standalone window. Polestar auto-accept, as above, is the setting that will skip both.

ForeverLevelingBiS **does** hook DialogueUI’s reward buttons, tooltips and item evaluator (installed `DialogueUI.lua`). Whether EllesmereUI’s or Polestar’s own “best reward” / upgrade arrows also show inside that panel is still **unverified**.

### Auctionator and DBM vs the rest

No real overlap to turn off. EllesmereUI has no auction module. Polestar’s AH list is a shopping companion. EllesmereUI’s cooldown manager and damage/threat meters are not boss mods. ForeverDungeonJournal and Polestar’s (disabled) journal are not timers. Do not add BigWigs or TSM.

---

## Performance notes

This collection is not tiny on disk, even after trimming. Honest costs:

- **Questie + QuestieDB**: QuestieDB’s Forever zip is about 8 MB (v1.1.3 was listed at 7.9 MB). The database still loads when Questie is icons-only. QuestieDB’s own docs measured roughly 6–9 MB Lua at rest on another dataset; Forever’s figure is unverified. If Polestar’s quest database stays on, that is a second ~5 MB quest DB.
- **OpenMap** Forever zip is about **199 MB** (map art). The author still flags vendors/rares/Questie-icon performance.
- **Spoken** is tens of MB plus **voice packs of roughly 280–452 MB each**. Required for it to speak.
- **ForeverDungeonJournal** zips have been in the 45–67 MB range.
- Disabling the retail DBM modules, unused Polestar locales/skins/Arcade, QuestieTrace, and Narcissus BagFilter is the cheap memory win.

---

## Still missing (not installed)

1. ~~**DataStore_Crafts** + **AddonFactory** + **DataStore** + **DataStore_Characters**~~ (not needed: Mastercraft saves recipes) — for learned **recipes**, which Syndicator does not save. Install the Altoholic Forever package if that is the easiest way to get them, then **disable every Altoholic_\* UI addon**. Do not add Containers or Mails.
2. ~~**Profession Cooldown Tracker Forever**~~ (not needed: Mastercraft Cooldowns tab) — Salt Shaker, transmutes, Mooncloth. Needed once Mastercraft is cut.
3. **DBM-Raids-Vanilla** — before raids open Dec 9.

Legacy perk spends are still something he will need to tell Waypoint. No installed addon is confirmed to save those in a file Waypoint can read.

After any new install, and so Syndicator is complete: log into each character, open bags, bank, mailbox and each profession window, then log out.

---

## Core overlap reminder (the seven-plus named cores)

EllesmereUI = interface. Polestar = guides and the arrow. Questie = icons only. OpenMap = the world map. Spoken = voice. DialogueUI = dialogue window. ForeverDungeonJournal = dungeon journal. Auctionator = the auction house. DBM = boss timers. Syndicator = alt inventory data, no bag window.

The fights to stop are: Questie tracker vs EllesmereUI tracker; Questie/Polestar auto-accept vs Spoken/DialogueUI; Polestar/EUI map pins vs OpenMap; Polestar journal vs ForeverDungeonJournal; TomTom vs Polestar’s arrow; GearQuestForever vs Polestar + ForeverLevelingBiS; Mastercraft/Wayfarer vs almost everything.

## Correction 2026-11-23 3:06 AM CT
GatherLite is NOT redundant with NodeSight. GatherLite (8.4.15, 14MB) is a node spawn database with map/minimap pins, routes, fishing data and an OpenMap plugin. NodeSight (3.2.1, 0.4MB) shows sparkles on nearby nodes and adds skill requirements to tooltips. Verdict: keep both; turn off GatherLite routes if they overlap Polestar travel.


---

## ForeverLevelingBiS vs Polestar gear advice vs GearQuestForever

Read-only comparison, Monday Nov 23, 2026, America/Chicago. Sources: the addons’ CurseForge/docs pages, and the installed TOC/Lua under `<WOW>\_forever_\Interface\AddOns` on the PC. CopyToBox was refused (path outside the allowed copy root), so the files were read in place with Get-Content. Nothing on the PC was written, moved, or deleted.

### Verdict

**Keep Polestar + ForeverLevelingBiS, and let Polestar use FLB as its data source. Cut GearQuestForever and every GearQuestForever_* pack (all nine class modules, ItemStats, Languages).**

Polestar already speaks FLB’s public API v2 when Gear advice is on, Stat weights is Automatic, and “Use Forever Leveling BiS when installed” is on (`gear.useFlbis` defaults to true in `Polestar/Gear/Gear.lua`). That replaces Polestar’s own SoD-blended weights with FLB’s Forever scores. FLB then also covers BiS lists, off-specs, quest/DialogueUI marks, sources and a wish list. GearQuest duplicates arrows, tooltips and quest marks, and adds its own map pins and walking arrow on top of Polestar and OpenMap, at a much higher memory cost. Polestar has no GearQuest data-source hook.

### What each one actually does

**ForeverLevelingBiS** (installed **v1.4.5**, Interface 16001, author Thunder / Timearc). CurseForge latest is **v1.4.7-forever**, dated Nov 23, 2026.

- Scores items against what you wear. Tooltip gain numbers, and bag upgrade arrows with an explicit hook for **EllesmereUI bags** (also the default bags, Bagnon and Baganator), in `BagMarks.lua`.
- Stat weights from a Forever model (`Data/ModelWeights.lua`, generated 2026-11-16, `source = "model"`). Item effects and set bonuses were measured in **wowsims/forever**, not Season of Discovery. Weights are editable; Pawn import is supported.
- Per-level, per-slot lists from quests, dungeons, crafts, vendors, BoE and (optional) PvP. A dungeon tab names nearby instances and how many upgrades they hold. Wish list and tracker. “Equip best” from bags. Look-ahead for the next few levels.
- Quest-reward picks: a BEST tag in the default quest window, plus off-spec suggestions when the main spec has no upgrade. **DialogueUI is an OptionalDep.** The installed `DialogueUI.lua` hooks DialogueUI’s reward buttons, tooltips and `AddItemEvaluator`.
- Drop and source lines (quest, boss, vendor, craft) from a Forever scraper. `Items.lua` generated **2026-11-21**, **8,303 items**.
- Spec is **manual**. `Player.lua` says: “Forever has no API that reports the talent spec, so it is always picked by the player.” The shaman list is elemental, enhancement, restoration; the default is the first, elemental. Settings allow **up to three off-specs**, each with its own weights and compare-gear, and they show on tooltips and quest marks.
- Right-clicking a quest in FLB can pin the game’s user waypoint, and TomTom if TomTom is installed. That is a small overlap with Polestar; leave walking directions to Polestar.

**Polestar’s built-in gear advice** (no separate BiS database):

- Live scoring versus worn gear: upgrade arrows on tooltips, quest rewards and bags (including EllesmereUI Bags), plus best-reward framing. It does **not** ship static per-level BiS lists, a wish list, or a hunt log of its own.
- Weights live in `Polestar/Gear/SpecData.lua`. For **Elemental Shaman at 47** (the `upTo = 49` band) the label is “Polestar leveling 50% + wowsims SoD phase 2 50%.” The note in the file is blunt: **“Simulated with Season of Discovery runes; Forever has none, so the sim share is directional.”** Restoration shaman is “Polestar leveling” from Classic formulas only, with no sim. This is the weak point of running Polestar alone.
- Automatic (the default) uses `Gear.DetectSpec`: the talent-tree column with the most points, via Forever’s C_Traits / Camelot tree, then older APIs. A spec can also be set by hand. When FLB is in use, Automatic takes **the spec picked in FLB** (`source = "flbis"`), not the talent guess.
- Integration is `Polestar/Gear/FLB.lua`. API v1 only drove bag arrows. v2 (FLB 1.2.9+) supplies GetSpec, GetWeights, ScoreItem and GetGain. Every call is pcall-guarded; if FLB errors, Polestar falls back to its own weights.

**GearQuestForever** (installed **1.3.3**, same as CurseForge that day) plus LoadOnDemand packs.

- A hunt companion: right-click a paper-doll slot, pick a scored upgrade, track it like a quest. Map pins and its own 3D Guide arrow (TomTom-style bearing; there is a `hideGuideArrow` setting). Enchant suggestions from Wowhead Forever.
- Weights are the weakest of the three. `StatWeights.generated.lua` is headed “TBC stat priority / pipeline weights” (used for sub-60 reordering). `ScoringWeights.generated.lua` comes from a pipeline / Google Sheet. There is a real Wowhead Forever tooltip audit (`Data.ForeverAudit.generated.lua`), and the shaman hunt file is labeled Forever levels 10–60. That same file still says **level 70 is left to “hand-curated AtlasLoot Phase 3 data” in `Data.lua`** — leftover from a TBC-era pipeline. Treat the scoring lineage as mixed.
- Per-level hunt lists for all three shaman specs, plus an extra Enhancement Tank. Priest (default Shadow) and Druid (Feral, Bear, Balance, Restoration) are covered. Custom specs use **ItemStats**, which is LoadOnDemand and only loads when a custom spec is scored.
- Upgrade arrows on bags, profession windows and **quest reward buttons** (`Indicator.lua` looks for QuestInfo / QuestReward surfaces).
- Coordinates come from Wowhead Forever, with gaps “filled from the Questie location index.” The instance-quest list is dated **13 Nov 2026**; most other generated files in the install have no date stamp. Wowhead level-60 BiS guide links exist for shaman ele/enh/resto, priest holy/shadow, and druid balance/resto (not Discipline, not Feral/Bear).
- Spec is one at a time: a saved picker, else a most-points talent guess, else the class default (shaman default = elemental). Custom specs exist. It does not score a main spec and off-specs at once the way FLB does.
- All nine class packs are installed, but each TOC is `LoadOnDemand: 1` (“loads when you play or simulate it”). Languages is also LoadOnDemand, and only needed for a non-English client. **Unverified** that unused class packs stay unloaded in a real session.

### Rosandale, Priest and Druid

All three addons support Shaman, Priest and Druid.

For Rosandale at 47, Ele/Resto hybrid, **FLB is the only one that scores a main spec and off-specs together.** Pick Elemental as the main spec and add Restoration as an off-spec. Polestar’s Automatic line will then follow Elemental from FLB; Restoration gains still appear on FLB tooltips and quest marks. Polestar alone would follow whichever talent tree has more points and ignore the other. GearQuest is one spec at a time.

Priest and Druid coverage is for later (Selorbrook and Root are still below the Armory). No live character check was done in this pass.

### Data: Forever-specific, and how fresh

| Source | Forever-specific? | Freshness of the installed copy |
|---|---|---|
| FLB | Yes. Items and quests scraped for Forever; weights and effects from wowsims/forever. | Items/quests/tables generated **2026-11-21**. Model weights **2026-11-16**. Item effects **2026-11-20**. Install is **v1.4.5** (Nov 22). Latest on CurseForge is **v1.4.7** (Nov 23). v1.4.6 (Nov 22) added Brazilian Portuguese, lists of up to 25 items, and removed Bloodvine crafts while Zul’Gurub is closed. **The v1.4.7 changelog was not in the pages fetched** — update via Addonwell when convenient. |
| Polestar built-in | Only partly. Classic formulas mixed with WowSims **Season of Discovery** and Classic Era. The files themselves warn that Forever has no SoD runes and may have retuned the class. | Shipped inside Polestar. Not a live Forever scrape. |
| GearQuest | Forever-audited tooltips and hunt lists, but the weight pipeline still cites TBC / a Google Sheet / AtlasLoot leftovers. | Installed 1.3.3, matching CurseForge that day. InstanceQuests generated Nov 13. Most other generated files in the install are undated. |

An older third-party note that GearQuest’s data was incomplete was **not re-checked** and should not be treated as current.

### Memory and CPU

These numbers are from file sizes, comments in the code, and the authors’ own notes. **Runtime RAM was not measured in a live session.**

- **GearQuest is the heavy one.** The author’s FAQ has said **200–400 MB** of runtime memory with one class pack (they used to quote about 1.3 GB). That figure is unverified here. The main addon already ships large always-loaded tables (Coordinates ~1.6 MB, ForeverAudit ~1.6 MB, MobDrops ~553 KB, Log.lua 782 KB; the folder is about 52 MB on disk). `Core.lua` has a stepped garbage-collect helper. `Guide.lua` comments on “the guide’s memory climb for as long as the arrow stayed on screen.”
- **FLB is much smaller.** `Data/` is about 6.6 MB (Items.lua alone is 1.8 MB). The 1.4.0 notes claimed suffix-stat memory dropped from about 18 MB to 3 MB for a level-60 warrior. The TOC also loads all eight `Names_*.lua` locale dumps (~3.6 MB); non-English files return after a locale check, but they still have to be parsed at load. Minor, not a reason to cut it.
- **Polestar’s own gear code is cheap** (a weights table and tooltip/bag hooks). With FLB installed and Automatic on, Polestar asks FLB instead of using the SoD blend.

### Overlap if all three stay on

Triple tooltips and upgrade arrows on bags and quest rewards. Two or three “best reward” marks, including inside DialogueUI (FLB’s hook is verified; Polestar’s and EllesmereUI’s are not). GearQuest’s pins and Guide arrow fight Polestar’s arrow and OpenMap. FLB’s optional user-waypoint / TomTom pin is a smaller overlap. Running GearQuest next to Polestar + FLB does not improve leveling gear advice.

### What he should do

He makes these changes himself in Addonwell and in-game. Nothing was changed on the PC.

1. Keep Polestar and ForeverLevelingBiS.
2. In Polestar: Gear advice on, Stat weights = Automatic, “Use Forever Leveling BiS when installed” on (the default).
3. In FLB: Talent spec = **Elemental**, Add off spec = **Restoration**. Compare against worn gear. Leave quest marks and bag arrows on.
4. Disable or remove **GearQuestForever**, all **GearQuestForever_*** class packs, **GearQuestForever_ItemStats** and **GearQuestForever_Languages** in Addonwell.
5. Optional: update FLB from 1.4.5 to 1.4.7 in Addonwell. The 1.4.7 changelog was not verified here.
6. Use FLB’s window for lists and sources; leave walking directions to Polestar.

---

## Second-pass cuts — 2026-11-23

Checked 3:20–3:45 AM CT, read-only. Sources: every installed `.toc` (Interface + LoadOnDemand), the code of the modules in question, per-character `WTF/.../91/<char>/AddOns.txt` (what's switched off), SavedVariables sizes, CurseForge pages for DBM-Core, DBM-Dungeons and EllesmereUI. Forever's client is Interface **16001**. An addon whose TOC doesn't list 16001 can't load there.

### Confirmed extra cuts
1. **DBM-WorldEvents.** Its TOC lists 11509, 20506, 30405, 38002, 40402, 50504, 120105 and 120107, with no 16001, so it can't load on Forever. The earlier "optional keep" was wrong.
2. **The 18 retail/other-expansion DBM folders** (Midnight ×4, Delves ×2, Party-BC/WotLK/Cata/MoP/WoD/Legion/BfA/SL/DF/WarWithin, Brawlers, Challenges). None of them lists 16001 and all are LoadOnDemand, so they never load. Removing them only clears clutter, with no speed gain. The DBM-Core and DBM-Dungeons pages each offer a separate **"WoW Forever"** file, and the Dungeons page says each flavor's package is different. Fix: point both at the Forever file in Addonwell. Disable anything left over account-wide.
3. **EllesmereUIFriends.** `EllesmereUI.lua` puts it in `FOREVER_HIDDEN_ADDONS` (with MythicTimer and GroupFinder), so EUI removes it from its module list and options on Forever. It still loads (TOC lists 16001). Polestar `QoL.CoveredBy("acceptPartyFriends")` hands friend-invite auto-accept to it just because it's present (`Compat.AddOnPresent`). So a module you can't configure is holding that job, and cutting it gives the toggle back to Polestar.
4. **EllesmereUIGroupFinder.** On the same EUI Forever-hidden list. Its code hooks retail `PVEFrame` / `LFGListFrame` premade groups and the M+ applications bar. The header says "Nothing hooks in until it's enabled", and on Forever it can't be enabled from EUI options.
5. **FullManaForever.** `AddOns.txt` shows it **disabled on all 6 characters** (Rosandale, Selorbrook, Rosanbrook, Veilwind, Norordale, Tenacra-Skyweaver). It was already optional, and in practice it isn't being used.

### Possible cuts (depends on use)
- **Manners**: off on Rosandale, on for alts. It's 85 MB (73 MB textures). Do you use the buff-back button on alts? If not, cut.
- **EllesmereUIQuickdraw**: off on Rosandale, Norordale and Tenacra, with 0 KB saved settings. Do you use the hold-key action wheel? If not, cut.
- **EllesmereUIBlizzardSkin**: off on 4 of 6 characters (Rosandale, Rosanbrook, Norordale, Tenacra). It skins the Forever character sheet and bag bar. Do you want EUI-styled Blizzard windows? If not, cut.
- **EllesmereUIDamageMeters**: off on Rosandale. It holds EUI's Forever **threat meter** (`_ForeverThreat.lua`). Do you want a threat meter in dungeons? If not, cut.
- **Attune**: off on all 6 characters, but it's the guild-survey source for guildmate tracking and raid attunes after Dec 9. Recommendation: **turn it back on for Rosandale** rather than cut. Ask: keep and enable, or cut and use Polestar's attune guide?

### Looked at, keeping
- **Polestar race/faction guides (Horde, Orc, Tauren, Troll, Scourge, Skyborne…), 10 locales, 9 skins, Arcade, Experimental, Nav_EK/Kalimdor**: all LoadOnDemand, loaded only for a matching race, faction, client language or chosen skin. They cost no memory. Addonwell keeps one package's modules together, so they'd come back on update.
- **EllesmereUILocales**: LoadOnDemand, non-English clients only.
- **Spoken Horde audio (370 MB)**: LoadOnDemand, and the keep-every-Spoken-module rule applies. Disk space only.
- **DBM-VPVEM**: in use (`ChosenVoicePack2 = "VEM"` in DBM-Core saved settings).
- **EUI CooldownManager / DamageMeters**: Forever-aware code (`IS_FOREVER` branches). Not dead.
- **Narcissus Database_Item/NPC, Achievements, Barbershop, GamePad**: LoadOnDemand. Steward owns photos.
- No orphan library folders. Every folder belongs to a known addon.

### Settings-level trims
- In Spoken settings, turn the **Horde quest pack** off if it shows a toggle (`OPT_PACK_HORDE` in `Spoken_Quests/DataModules.lua`). Rosandale, Selorbrook and Rosanbrook are Alliance; Veilwind, Norordale and Tenacra-Skyweaver are unconfirmed, so check first.
- Disable DBM leftovers account-wide (Character Select → AddOns → "All characters").
- Leftover saved data only, no action needed: `HealBot.lua` SV (account + 4 characters) and `!Swatter` / `!ImprovedErrorFrame` entries in AddOns.txt. Those addons aren't installed.

## The owner's decisions on second-pass cuts — 2026-11-23 3:28 AM CT
- Final cut list (all, to be done by the owner in Addonwell): TomTom, RareScanner, BetterFishing, GearQuestForever + packs, Syndicator, QuestieTrace, EllesmereUIMythicTimer, Mastercraft_Inbox, Narcissus_BagFilter, totalRP3, FullManaForever, EllesmereUIFriends, EllesmereUIGroupFinder, DBM-WorldEvents, 18 other-expansion DBM folders (switch DBM-Core/DBM-Dungeons to the "WoW Forever" file), Manners, Attune (use Polestar's attunement guide instead).
- Keep: EllesmereUI Quickdraw, EllesmereUI Blizzard Skins, EllesmereUI Damage Meters (the owner to enable it on Rosandale for the Forever threat meter).
- Settings: turn off Spoken Horde quest audio if a toggle exists.
- Arbrook-Norordale and Tenacra-Skyweaver: ignore (not tracked).
- Guildmate data now comes from the public Armory guild roster, not Attune.

## Shaman totem bar + spell advisor — 2026-11-23
Method: CurseForge pages read 2026-11-23; each candidate's current Forever zip downloaded to the box folder `research/shaman-addons/` and its .toc + Lua read; EllesmereUI v9.9.2 and Polestar 0.4.2.2 zips read the same way. Nothing on the owner's PC touched. All TOCs below say `## Interface: 16001`.

### What EUI / Polestar already do (code-verified)
- **EUI Resource Bars → Totem Bar** (`EUI_ResourceBars_Totem.lua`): restyles/reparents Blizzard's `TotemFrame` (active totems + countdown). Display only: no casting, flyouts or sets. **Off by default** (`totemBar.enabledClasses = nil`, `EUI_ResourceBars_Defaults.lua`).
- **EUI AuraBuff Reminders**: shaman weapon imbues (Windfury/Flametongue/Frostbrand/Rockbiter) and Lightning/Water Shield reminders, plus food/flask reminders (`EllesmereUIAuraBuffReminders.lua` l.61-64, 119, 273-274).
- **EUI Unit Frames → ForeverImbues**: imbue + oil icons on the player buff bar (`EUI_UnitFrames_ForeverImbues.lua`).
- **EUI Action Bars**: proc glows, and an "assisted combat highlight" that only paints when Blizzard's `C_AssistedCombat` exists and CVar `assistedCombatHighlight` is on (`EUI_ActionBars_Glows.lua` l.427-453, 837). Whether Forever has that API: **unverified**. EUI has no rotation engine of its own.
- **EUI Cooldown Manager**: mirrors Blizzard CDM bars (cooldowns/buffs), no next-spell logic.
- **Polestar**: talent builds (`Talents/Builds.lua`), no totem bar, no rotation helper.
- → Gaps: a totem bar you click from (sets, flyouts) and a next-spell advisor. Buff/imbue reminders are **already owned by EUI**.

### Totem bars
| | ForeverTotems 1.5.0 | TotemTimers 20.29-forever | xeR's Forever Totem Timers 1.2.0 | TotemForever 1.1.0 |
|---|---|---|---|---|
| URL | https://www.curseforge.com/wow/addons/forevertotems | https://www.curseforge.com/wow/addons/totemtimers | https://www.curseforge.com/wow/addons/xers-forever-totemtimers | https://www.curseforge.com/wow/addons/totem-timers-forever |
| File date / DLs | 2026-11-21 / 28.9k | 2026-11-23 / 2.27M (all flavors) | 2026-11-22 / 1.1k | 2026-11-22 / 625 |
| Size | 5.9k Lua lines, 284 KB | 37k lines, 8.5 MB (Masque, LibEditMode, GamePad) | 9.2k lines, 1.5 MB | 4.1k lines, 176 KB |
| Forever hidden data | `IsSecret` guards (116 uses) | `issecretvalue`/`HasSecretValues` | `issecretvalue` | `C_Secrets`/`issecretvalue`; learns durations out of combat |
| Touches Blizzard totem UI | No | Optional hide of `MultiCastActionBarFrame` | **Hides `TotemFrame` by default** (`hideBlizzardTotems = true`) | Optional `TotemFrame` hide |
| Creates macros | No | Yes (`CreateMacro`) | No | Optional synced macros |
| Extras that overlap EUI | weapon-imbue + shield buttons/sounds | imbue timers, cooldown bars, Flame Shock bar | imbue/shield tracking | expiry warnings |
All four cast only from your own click/keybind (SecureActionButton). None casts on its own.

**Pick: ForeverTotems.** Forever-only, light, leaves Blizzard's `TotemFrame` alone (so it can't fight EUI), has element flyouts, 6 saved sets and Call of the Elements/Ancestors/Spirits. **Runner-up: TotemTimers Forever.** The long-running original, updated today, but 30× heavier and it duplicates EUI's cooldown and imbue displays.
Settings to avoid overlap: keep **EUI Totem Bar off** for Shaman (the default). In ForeverTotems, turn off weapon-enhancement expiry and shield-removal sounds and leave imbue/shield reminders to EUI AuraBuff Reminders. Keep the buttons if you want them. Don't run xeR's alongside EUI's Totem Bar.

### Spell advisors
| | Sonah Forever 1.2.9 | RotationHelper [Forever] 1.9.6 | ForeCast 1.1.5 |
|---|---|---|---|
| URL | https://www.curseforge.com/wow/addons/sonah-forever | https://www.curseforge.com/wow/addons/rotationhelper-forever | https://www.curseforge.com/wow/addons/forecast |
| File date / DLs | 2026-11-21 / 28.3k | 2026-11-22 / 2.2k | 2026-11-23 / 12.7k |
| Size | 63.8k Lua lines, 8.3 MB (heaviest) | 15.3k lines, 57 MB (mostly textures) | 9.8k lines, 720 KB |
| EUI action bars | **Named support**: `EABButton` in `UI/ActionBars.lua` l.380 | Generic frame scan (finds buttons with `.action`; EUI sets a mirror) → likely works, **unverified in game** | Generic scan via `action` attribute → likely works, **unverified** |
| Forever shaman data | Code notes dated Nov 2–17: Lava Burst removed, Lightning Mastery, Riptide, Call of Thunder, Maelstrom, Rage of the Farseer, Water Shield as Resto talent (`Classes/Shaman.lua`) | Lightning Mastery, Riptide, Maelstrom, Chain Heal; no Call of Thunder/Farseer | Still lists **Lava Burst** (`Classes/Shaman.lua` l.51, 87). Its shaman data looks older |
| Resto / healing | Yes (Resto spec + heals) | Healer role | Healer kit |
| Sends addon messages | **Yes**: version/GearScore/ilvl to group+guild (off: Settings › Parsing › Sonah Users); Group Sync of interrupts (off: Settings › Combat) | No | Yes (party coordination) |
| CVars | Only "Lua errors on/off" buttons | None | None |
"Click the icons to cast" (ForeCast) and Sonah's/RH's glows are all click-to-cast or display only. No candidate presses anything by itself.

**Pick: Sonah Forever.** It's the only one that names EllesmereUI's bars in code, it has the most current Forever shaman changes, it covers Elemental and Resto, and its talent guide is a bonus. **Runner-up: RotationHelper [Forever].** Lighter on CPU, no network chatter, colour-coded interrupt/dispel/defensive glows. EUI bar glow is unverified until tested in game.
Settings to avoid overlap: in Sonah turn **off "Suggest buffs & pets"** (`showReminders`) and **"Buff reminder text"** (`showBuffReminder`), because EUI AuraBuff Reminders owns imbues and shields. Leave Blizzard's Assisted Highlight off so EUI doesn't paint a second "next spell" glow. If DBM's interrupt/"kick" alerts feel doubled, turn off Sonah **Group Sync**. Optional for privacy: Settings › Parsing › Sonah Users off.
Community (unverified): an Oct 19 Reddit tester said Sonah kept recommending Rockbiter/Flametongue and never suggested Fire Nova for Enhancement (https://www.reddit.com/r/wowaddons/comments/1x8qqhx/ , 2026-10-19; versions have moved on since). wowcalc rates TotemTimers 8/10, "verified working" Oct 29 (https://wowcalc.net/en/forever/wiki/addons/totemtimers).
For Selorbrook (priest): Sonah covers Holy/Disc/Shadow too. Spellwake (priest-only) was not checked here.

## Gap scan — feature categories not covered yet — 2026-11-23
Checked against EUI v9.9.2, Polestar 0.4.2.2, Mastercraft 2.1.1, Wayscribe 0.1.1 files and DBM/ItemRack/Questie/What's Training pages. **Already covered, so not gaps:** threat meter (EUI `DamageMeters_ForeverThreat.lua`), damage/heal meter (EUI Damage Meters), raid frames + click-cast (EUI `EUI_RaidFrames_ClickCast.lua`), nameplates + interrupt cast-bar tint (EUI `EllesmereUI_Kick.lua`), consumable/food/flask reminders (EUI AuraBuff Reminders), cooldowns (EUI CDM), boss timers (DBM, planned), fire-resistance gear sets (ItemRack), professions 1-300 / AH profit / cooldowns (Mastercraft), trainer planning (What's Training, Polestar), leveling routes (Polestar, Questie), dungeon entry limit tracker (Polestar `Maps/Instances.lua`, see Forever systems below), Legacy completions log (Wayscribe `Trackers/LegacyChallenges.lua`), alt inventory (Bags: Alts).
Ranked by usefulness for dungeons, Dec 9 raids, leveling and professions:
1. **Rotation / next-spell advice** (combat leveling + dungeons): Sonah Forever, see above. Overlap: medium (buff reminders), fixed with the settings above.
2. **Clickable totem bar**: ForeverTotems, see above. Overlap: low.
3. **Group finder filters** (dungeons): LFG Forever https://www.curseforge.com/wow/addons/lfg-forever (2.5.0, 2026-11-22, TOC 16001, 987k DLs). Filters Blizzard's Group Finder by role, class and level, rates players, manages whispers. Overlap: low. **EUI's own Group Finder module is switched off on Forever** (`EllesmereUI.FOREVER_HIDDEN_ADDONS` = MythicTimer, Friends, GroupFinder, `EllesmereUI.lua` l.836). Its whisper tools only send when you use them (`SendChatMessage` in `core/main.lua`, `listpanel.lua`).
4. **Waylaid Crate / Merchant's Favor planner** (professions + gold): Waylaid Auction Helper https://www.curseforge.com/wow/addons/waylaid-auction-helper (v1.3.0-forever, 2026-11-19, TOC 16001, 18k DLs). Overlap: low. Mastercraft's Supplies page only matches "Waylaid Supplies"/"Supply Shipment" names, not Forever's "Waylaid Crate" items (see `research/waylaid-crates-merchant-authority.md`).
5. **Legacy perk planner / challenge browser**: Your Legacy https://www.curseforge.com/wow/addons/your-legacy (1.3.0, 2026-11-14, TOC 16001, 359 DLs, MIT; read-only, never spends points). Overlap: low with Wayscribe (log only) and Polestar (Legacy guides). Value is modest because Blizzard's own Legacy panel exists. Optional.
Optional extra: **WhoRolled** https://www.curseforge.com/wow/addons/whorolled (v1.0.0, 2026-11-21, TOC 16001, 57 DLs) for persistent raid loot-roll history. Blizzard's session loot-roll window already exists (EUI QoL can hide `GroupLootHistoryFrame`), and this addon is very new.
Side finding: because EUI Friends is also off on Forever, the earlier note "acceptPartyFriends → EllesmereUIFriends" only applies on retail. On Forever, Polestar's own toggle is the only one.
Not recommended: Alts Forever (https://www.curseforge.com/wow/addons/alts-forever) overlaps Bags: Alts. Gargul/RCLootCouncil only matter if his raid uses master loot or loot council (https://wowforeveraddons.com/articles/raid-loot-addons-wow-forever, 2026-11-23).

## Forever-only systems: pack coverage — 2026-11-23
| Rank | System (source) | Covered by his pack? | Addon if not | Overlap |
|---|---|---|---|---|
| 1 | **Waylaid Crates / Merchant's Favor / ACA** (WH guide 2026-11-19) | Partly: Polestar guides it; Mastercraft misses Forever crate names | Waylaid Auction Helper | low |
| 2 | **Craftsman's Writs** (daily rep orders, EGT 2026-11-05) | Yes for walking: Polestar has a guide per writ. No cost planner | Same addon (Reputation tab) | low |
| 3 | **Dungeon entry limit**: "reset and enter each dungeon a maximum of 5 times per hour (was 10)" (Blizzard hotfixes 2026-11-20, https://news.blizzard.com/en-us/article/24315281/wow-forever-hotfixes-november-20-2026) | Yes: Polestar instance tracker. But its default is Classic's pooled 5/hour per account (comment says "Forever may differ; both numbers are settings") | none needed. Check the Polestar cap setting | — |
| 4 | **Legacy system** (65 points, 16 per character, rewards at 15/25/40/55; Blizzard 2026-10-29 http://worldofwarcraft.blizzard.com/en-us/news/24315643; wiki https://warcraft.wiki.gg/wiki/World_of_Warcraft:_Forever) | Partly: Polestar Legacy guides, Wayscribe logs completions | Your Legacy (optional) | low |
| 5 | **Pix Xizzix weeklies "In Demand"** (level 60, Booty Bay; Tarnished Undermine Reals from 55+ bosses; wiki) | Yes: Polestar Codex has Pix Xizzix + In Demand quests (`Polestar_Codex/Dungeons1.lua`, `Lookup/Sources.lua`) | — | — |
| 6 | **Field of Honor** season journey (10 weekly quests; weeks 4/7/10 = Legacy points; hearthproof.com/systems/pvp, client data) | Yes: Polestar guide "PvP: Field of Honor" | — | — |
| 7 | **Blackwater (neutral) AH**: 15% cut, Gadgetzan/Booty Bay/Everlook (conquestcapped.com 2026-11-16; wowfah.com 2026-11-21) | Auctionator works at any AH. No cross-faction price compare addon checked | none recommended | — |
| 8 | **Skyborne / Zephras Isle; new zones, 9 new dungeons** (Blizzard 2026-10-29) | Yes: Polestar Skyborne guides, ForeverDungeonJournal | — | — |
| 9 | **Hidden in-combat addon data / no combat log** (Wayscribe page: "on Forever, addons can't read the combat log") | Every pick above handles secret values in code | — | — |

## Waylaid Crates / Merchant's Favor (Azeroth Commerce Authority) — 2026-11-23
Full note with sources: `research/waylaid-crates-merchant-authority.md`.
- Loop: mob-dropped **Waylaid Crate** → read the label (30 typed crates) → fill with one bundle → Sealed Crate → **Marcy Baker**, Three Corners, Redridge → **Merchant's Favor** (white 5/10/15, green 10/20/30 for Apprentice/Journeyman/Expert; Artisan payout unconfirmed).
- Reputation comes only from **Craftsman's Writs** (daily, 75/125/200), plus the one-time Shipping Label (50 Favor, 2,000 rep).
- Favor buys 312 recipes, Certifications, the Packmule Treat (Revered), a toy license (Honored), a tabard (Exalted) and the Pack Kodo (6,000 Favor, level 60).
- Pack: Polestar guides the camp and each writ. **Mastercraft's crate scan doesn't match Forever's crate names** (code). Add **Waylaid Auction Helper** for the cost/Favor plan. Don't install it together with "Waylaid Crate and Writs Helper", because they use the same `WaylaidHelper` folder.
- Fan-out cross-check (2026-11-23): Codex and Claude both agreed on the core loop and payouts. Claude's extra shop claims (license 1,200, pet 1,500, tabard 200, Pack Kodo 6,000) are verified against Endgame Tools. The Pack Kodo's Exalted + Riding requirement is still unverified. Details are in the research note.


## Craftsman's Writs: optimal writs + daily route (2026-11-23)
Full note: `research/writs-waylaid-crafting.md`. Pricing: `research/writs-cost-per-rep-us110-2026-11-23.csv`.
- **Pick: Craftman's Helper 1.11.1** (CurseForge pid 1800165, TOC 16001, files read).
  - What it does: AH Buy Writs table ranked by rep per gold, with pouch cashback; "cheapest way to next standing"; Diplomat; a time-ordered daily route over flights, boats and the tram; alts and bank; recipe marks.
  - Nothing automatic: no buy, accept or taxi calls. Starting a writ is your click.
  - Needs Auctionator for prices. Its arrow uses TomTom or the map pin, which Polestar picks up.
- **Runner-up: WritPath 1.17.1** (pid 1810530). Cheapest/Fastest plans, its own AH scan, guided route with hearth and teleports.
  - **Auto accept + hand-in is ON by default:** run `/writs accept` to switch it off.
  - Also run `/writs share` to stop it sending travel data to groupmates.
  - Auto-fly is off by default. Install Craftman's Helper or WritPath, not both.
- **Optional: Forever Favor 1.0.3** (pid 1816874). The only one that is skill-aware, with craft vs buy using your profession skill. Worth it once Selorbrook's Tailoring is up.
- **Out: CrateScope 1.4.1.** It auto-turns-in sealed crates by default, and right-click buys several crates at once.
- **No overlap with the pack:**
  - Polestar_QuestDB has all 150 writ quests: turn-in markers after you accept, with no pricing or route.
  - Mastercraft has no writ logic.
  - Waylaid Auction Helper ranks writs but doesn't route.


## Addonwell feature-plan seed

The machine-readable feature plan used by `scripts/addonwell_export.py` is `contract/v1/seed/feature-catalog.json`. It follows the owners in this file. Only features whose owner is in the newest `pc/addonwell-collection-*.json` are emitted as plan proposals; planned but not-yet-installed addons (DBM core, DBM Dungeons, DBM-Raids-Vanilla, ForeverTotems, Sonah Forever, Waylaid Auction Helper, LFG Forever) go to `waypoint-suggestions`. Wayfarer / Emberkeep is listed as protected and is never proposed for change after that first seed.
