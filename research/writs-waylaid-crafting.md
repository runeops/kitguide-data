# Craftsman's Writs + Waylaid crafting: optimal writs, cost per rep, daily route (2026-11-23, CT)

Builds on `waylaid-crates-merchant-authority.md`. Every claim below has a live, dated Forever source or was read from addon files on the box.
Data files: `writs-data-craftmanshelper-1.11.1.json` (all 150 writs and 75 customers, from the addon's Data/), `writs-cost-per-rep-us111-2026-11-23.csv` (US Normal Alliance AH pricing, house `us-111`, snapshot 23 Nov 2026 9:25 AM CT). The earlier `writs-cost-per-rep-us110-2026-11-23.csv` is the unverified-house pass (us-110 is US PvP Alliance) and is kept only for comparison.
Fan-out: `fanout-2026-11-23/writs/codex.md` (merged below after checking). Claude writs run: see "Fan-out cross-check".

## 1. Mechanics (sources)
- **Where writs come from.** Sealed Journeyman's (262888), Expert's (262889) and Artisan's (262890) Writs drop from mobs in the world and, since the Nov 9 hotfix, in dungeons. Opening one gives a random named order of the same tier. Sealed and named writs both need level 10, can be traded and sold on the AH, and sealed ones stack. Sources: [Blizzard hotfixes, Nov 9](https://worldofwarcraft.blizzard.com/en-us/news/24315281); [conquestcapped, Nov 15](https://conquestcapped.com/guides/wow-forever/wow-forever-craftsmans-writs/); [Wowhead writ guide, Nov 15](https://www.wowhead.com/forever/guide/professions/craftsmans-writs-overview-recipes-rewards).
- **150 named orders** across Alchemy 30, Blacksmithing 29, Engineering 32, Leatherworking 30 and Tailoring 31. By tier: Journeyman 45, Expert 60, Artisan 45. The writ items are 264011–264160 and the quests are 94004 / 94212–94360.
  - Source: Craftman's Helper Data/Writs.lua, generated from Wowhead and QuestieDB on Nov 12.
  - Polestar_QuestDB has the same 150 quests. conquestcapped says "44 Journeyman" (vs 45 here).
  - No profession is needed: you can buy the finished item.
- **Rewards.** 75 / 125 / 200 rep (Journeyman / Expert / Artisan) with your side's supply faction (ACA for Alliance, DSL for Horde), plus a coin pouch. Writs give no Merchant's Favor. Diplomat adds 2% per rank, up to +10%, rounded down.
  - Coin pouch items 284584/5/6. Wowhead's average contents, as shipped in Craftman's Helper: Journeyman 34.9s, Expert 75.1s, Artisan 1g 51.8s.
  - conquestcapped instead gives Journeyman 22–45s, Expert 50–90s, Artisan "about 75s". The Artisan figure is disputed.
- **Daily limit.** Each named order can be completed once per daily reset. Spare copies don't expire; they wait until the next day. There is no weekly cap. Sources: Wowhead; conquestcapped. Craftman's Helper Reputation.lua: "each can be turned in once a day".
  - **Disputed: one writ per customer per day.** conquestcapped says different orders share no limit and reports one player doing 35 different writs in a day (2,600+ rep). WritPath's author ([Reddit, Nov 18](https://www.reddit.com/r/wowforever/comments/1xzpcam/); [WritPath page](https://www.curseforge.com/wow/addons/writpath)) says each customer takes one writ a day, and WritPath never plans two for the same customer.
- **Turning in.** Use the named writ to start the quest. Then carry both the writ and the item, in your bags (not the bank), to the named customer anywhere in the world. Some customers show no "?"; right-click them anyway. Sources: conquestcapped; Wowhead.
- **Faction locks (unverified).** Polestar's QuestieDB copy marks five orders with a race mask:
  - Horde only: Elixir of Wisdom, Lesser Mana Potion, Elixir of Lesser Agility, Dark Leather Tunic.
  - Alliance only: Practice Lock.
  - Craftman's Helper lists those customers as "AH" (both factions). Check one in game before buying.
- **Rep ladder.** From Neutral: Friendly 3,000, Honored 9,000, Revered 21,000, Exalted 42,000.
  - The first crate's Shipping Label quest (98248 / 98247, both named Shipping Label) gives 2,000 rep and 50 Favor, worth about 26 Journeyman writs. **Rosandale already completed it** (the owner, and the 23 Nov 2026 9:38 AM CT API pull: both quest ids in `quests_completed`; ACA Neutral 2,650 / 3,000, faction 2586). **Selorbrook and Rosanbrook should still do it on day one after level 10**, before buying writs.
  - Sources: conquestcapped; [Endgame Tools, updated Nov 5](https://endgametools.com/en/wow-forever/news/wow-forever-merchants-favor).
- **Uncertified Scribe.** Alliance: Dianne Softstep, Redridge (9.1, 76.5). Horde: Kurvelk Shadowhoof (49.8, 30.0).
  - **Forger's Quill** (15 Favor, Honored): rerolls a named writ into a random one of the same tier.
  - **Forged Delivery Receipt** (15 Favor, Friendly): turns an empty Waylaid Crate into a Notarized Shipping Container worth 50 rep and 1s at Marcy Baker. Reported as having no daily limit.
  - Friendly → Honored by receipts alone takes 120 receipts (1,800 Favor).
  - Sources: Wowhead ACA guide (Nov 19); conquestcapped; Endgame Tools.
- **Hotfixes.** Nov 17: the Golden Scale Gauntlets writ now points to the right NPC. Nov 20: dungeons are limited to 5 resets per hour (this affects farming writ drops). Source: Blizzard hotfixes. Community also reports some hand-ins giving 0 rep; Blizzard's podcast ep. 8 (Nov 19, ~10:34) called it a possible bug, and no fix is confirmed.
- **Reputation-gated shop** (Endgame Tools, verified, which confirms the earlier Claude crates claims):
  - Advertising License Application: 1,200 Favor, Honored (a signpost toy quest).
  - Packmule Treat pet: 1,500 Favor, Revered per Wowhead.
  - Tabard: 200 Favor, Exalted.
  - Reins of the Pack Kodo: 6,000 Favor, level 60. Its Exalted + Journeyman Riding requirement is only on wowforever.be (unverified).

## 2. Cost per rep (Forever AH / forever-ah.com, house us-111 "US Normal Alliance", snapshot Nov 23 9:25 AM CT)
House mapping is in `WAYPOINT.md`: the owner's Normal Alliance house is `us-111`, not `us-110` (that's US PvP Alliance). Method is unchanged: named writ lowest unit buyout + requested item × count − average pouch, divided by rep. The connector / forever-ah shopping API prices whole auctions; per-unit = cost ÷ units. 144 of 150 were priced (6 Artisan items weren't listed). Craft-vs-buy copper in the CSV's `craft_copper_rosandale` column is still the earlier us-110 reagent pass and was not re-priced.

Sealed writs on us-111: Journeyman 35s 34c, Expert 20s, Artisan 30s. Sealed Expert writs are still cheaper than Journeyman ones because the items they ask for cost more.

Median net copper per rep after the pouch, vs the earlier us-110 pass:

| Tier | us-111 (Normal) | us-110 (PvP, earlier) | Profitable on us-111 |
|---|---|---|---|
| Journeyman | 35.3c/rep | 40.6c/rep | none |
| Expert | 28.4c/rep | 25.4c/rep | 4 |
| Artisan | 117.7c/rep | 89c/rep | none (using Wowhead's pouch average) |

Overall on us-111:
- Buying the 76 cheapest writs (9,150 rep, covering Neutral → Honored) costs **about 19g 16s net**, vs about 13g for 9,000 rep on us-110.
- Summing every priced writ is **about 18,675 rep for about 398g net**. That all-in figure is not useful: a handful of thin Artisan listings (Tranquil Mechanical Yeti at 100g, Heavy Scorpid Helm at 50g, and similar) dominate it. Use the cheapest-N set or the medians instead.
- **Gold isn't the bottleneck. Travel time and the once-a-day limit are.**

Cheapest net writs on us-111 right now (negative = the pouch pays more than the cost):
- Lesser Invisibility Potion (E, Centaur Pariah, Desolace 50.4, 86.7) −7s 68c
- Mithril Frag Bomb (E, Bullets Bigblast, Swamp of Sorrows 70.1, 41.7) −5s 16c
- Thick Leather Ammo Pouch (E, Nergal, Un'Goro Crater 43.2, 7.8) −2s 7c
- Solid Sharpening Stone (E, Master Smith Burninate, Searing Gorge 38.8, 28.5) +7s 89c
- Fire Protection Potion (E, Durganon, Searing Gorge 41.0, 58.4) +8s 39c
- Elixir of Agility (E, Juo, Hinterlands 80.1, 55.4) +11s 39c
- Frost Protection Potion (E, Lotwil Veriatus, Badlands 25.9, 44.9) +12s 53c

### Rosandale: 350 rep to Friendly (so he can use receipts)
From the 9:38 AM CT API pull he is Neutral 2,650 / 3,000 with ACA, with the Shipping Label already done and no Diplomat perk. He needs **350 rep**. Three Expert writs give 375.

The cheapest three on us-111 are a **15s credit** (net −14s 91c after the average pouches): Lesser Invisibility Potion (Centaur Pariah, Desolace), Mithril Frag Bomb (Bullets Bigblast, Swamp of Sorrows), and Thick Leather Ammo Pouch (Nergal, Un'Goro). That is the cheapest gold, but it is a long run across Kalimdor and the Swamp.

A tighter Eastern Kingdoms set for the same 375 rep is about **11s net**: Mithril Frag Bomb (Swamp 70.1, 41.7), Solid Sharpening Stone (Thorium Point 38.8, 28.5), and Fire Protection Potion (Durganon, Searing Gorge 41.0, 58.4). Two of those are next to the Thorium Point flight master. Prefer this unless he is already out west.

He clicks each AH purchase himself. Skip the Archmage Xylem Potion of Demonslaying writ (reported bugged, Nov 21).

### Per character
- **Rosandale** (LW 197; Skinning 286 / Cooking 300 / Fishing 251 / First Aid 225 aren't writ professions).
  - 18 LW writ recipes are at or below skill 197 (recipe skills from Mastercraft RecipeData.lua). Leather prices on us-111: Heavy 2s 99c, Thick 7s 15c (us-110 had Heavy 2.2s, Thick 6.2s).
  - Crafting beats buying on a handful:
    - Comfortable Leather Hat: craft 67s vs buy 1.02g
    - Barbaric Gloves: craft 16s vs buy 30s
    - Wild Leather Shoulders: craft 75s vs 98s
    - Pilferer's Gloves: craft 23s vs 32s
    - Herbalist's Gloves: 45c/rep crafted (Murache, Ashenvale)
  - For the rest, buying is the same or cheaper: Heavy Quiver, Guardian Cloak, Big Voodoo Mask and Dusky Bracers are cheaper bought.
  - Several of these recipes are world-drop or vendor recipes he may not know. Mastercraft's saved recipe list can confirm this in game.
  - Leather he skins himself makes crafting nearly free, and the savings are a few silver per writ. **Practical answer: buy the cheapest writ + item pairs whatever the profession, and craft LW only where it saves 10s or more.**
- **Selorbrook** (Herbalism, Enchanting/Tailoring planned): Tailoring has 31 writs (Journeyman ones at skill 70+). Until then, the buy route is the same as Rosandale's. Rep is per character, so each character needs its own Shipping Label.
- **Rosanbrook** (Mining/Skinning planned): gatherers only, so buy route. Bars feed green Ingots crates (Favor), not writs.
- **Blackwater / Horde:** the owner's Normal Blackwater house is `us-117` (Horde `us-114`). Spreads between houses are still large; do not use PvP (`us-110`) or RP houses for his prices.


### Receipts vs writs (from Friendly onward)
A Forged Delivery Receipt (15 Favor) plus any empty crate gives 50 rep and 1s at camp, with no travel. Rosandale cannot use this until Friendly (350 more ACA rep).

Favor cost today on us-111 (crate + cheapest fill ÷ Favor, before the crate's hand-in silver), from Waylaid Auction Helper crate/bundle ids:

| Crate + fill | Favor | Cost per Favor |
|---|---|---|
| Journeyman Parts (24s crate + 4 Bronze Framework 28s 84c) | 20 | 2s 64c |
| Journeyman Ingots (4s 24c crate + 10 Silver Bar 50s) | 20 | 2s 71c |
| Apprentice Herbs (10s crate + 20 Silverleaf 3s 60c) | 5 | 2s 72c |
| Expert Parts (4s crate + 8 Iron Strut 78s 88c) | 30 | 2s 76c |
| Journeyman Textiles (10s crate + 20 Medium Leather 18s 40c) | 10 | 2s 84c |

The cheapest Favor is Journeyman Parts at 2s 64c each. One receipt (15 Favor − the 1s the receipt pays) then costs **38s 60c for 50 rep, or 77.2c/rep**. Counting the crate's own hand-in silver, that falls to about 31s / 62.2c/rep. Median writs on this house are 28–35c/rep. **Writs are still cheaper in gold after Friendly; receipts are better per minute** because everything is handed in at camp. Recheck crate prices each day. Crates he loots himself are free Favor.

## 3. Addons (all Interface 16001; pages read and files downloaded to /workspace/research/shaman-addons/)

| Addon | Optimal writs by AH | Skill/craft aware | Daily route | Acts by itself? |
|---|---|---|---|---|
| **Craftman's Helper** 1.11.1 (pid 1800165, 14k dl, Nov 23) | Yes: Buy Writs table, rep per gold, pouch cashback, **"cheapest way to next standing"** solver (Rep.Cheapest over 3 tiers), Diplomat | No. Item price only; recipe marks at the trainer and profession window | Yes: Held-Karp/2-opt ordering on travel seconds (flights, boats, tram, crossings, hearth). 109/150 turn-ins known, others learned in game | **No.** No buy, accept or taxi APIs. Starting a writ is your click on a secure item button; TomTom or map pin, which Polestar's arrow picks up |
| **WritPath** 1.17.1 (pid 1810530, 2.9k dl, Nov 23) | Yes, own AH scan; Cheapest/Fastest plan to a rep or Favor target | No | Yes: guided arrow, hearth, Astral Recall, teleports, live re-plan, "estimate vs your real time" log | **Auto accept + hand-in is ON by default** (Planner.lua QUEST_DETAIL/QUEST_COMPLETE → AcceptQuest/CompleteQuest/GetQuestReward). Turn it off with `/writs accept`. Auto-fly is opt-in, off by default. Buying is one purchase per click (auto-confirms only if the quote matches). Shares learned roads with group/friends (`/writs share` to turn off) |
| **Forever Favor** 1.0.3 (pid 1816874, 531 dl, Nov 23) | Yes: cheapest writs, prices on map pins | **Yes:** reads profession skill (GetProfessionInfo), craft vs buy, "which you can do with your skill" | No (nearest turn-ins only) | Purchases only from a click (Shopping.lua). Force Craft is one press per step |
| Forever Courier 1.10.2 | AH Writs tab, cost per rep incl. pouch | n/c | courier list | Buys only from a click, with a click guard |
| WritRoute 1.1.6 | via Auctionator | checks skill/recipes | bank → vendor → AH → gather → craft → deliver | Auto-fly option, off by default (Options.lua). Only hooks AH confirms, doesn't buy |
| CrateScope 1.4.1 | crates only | – | – | **Auto turn-in of sealed crates ON by default** (AutoTurnIn.lua), and right-click buys several crates. **Out** |
| WaylaidMaster 1.0.10, Forever Writs & Crates 1.2.0, MFO 1.1.0, WCH | page-level only (Codex); not file-checked. Forever Writs & Crates has optional auto accept/hand-in | | | |

Overlap with the owner's pack:
- Polestar_QuestDB knows the 150 writ quests: objective tracking and turn-in markers once a quest is accepted, but no pricing or route.
- Mastercraft has no writ logic.
- Waylaid Auction Helper (planned) ranks writs by cost per rep but has no route.
- Craftman's Helper and WritPath overlap each other. **Install one.**

**Pick: Craftman's Helper.** It's the only one that covers AH-optimal writs, cheapest path to the next standing, and a time-ordered daily route with nothing automatic. It needs Auctionator (or TSM/SnapPrice) for prices.
- Runner-up: WritPath, with `/writs accept` and `/writs share` turned off.
- Add Forever Favor only if Selorbrook's Tailoring makes craft-vs-buy matter.
- Gap in all of them: none combines skill-aware craft cost and routing.

## 4. Sample daily route: Rosandale (Alliance, level 47, Ironforge start)
EK north loop on Alliance flight paths. Customer coordinates are from Craftman's Helper TurnIns.lua; flight masters are from its FlightMasters.lua. Rep is base (Rosandale has no Diplomat); net is after the average pouch at us-111 prices.

1. **Ironforge AH.** Buy about 25 named writs + items (one click each).
2. **Fly to Menethil** (Wetlands). Kixxle (50.2, 37.7) takes 5 orders: Solid Shot ×200, Red Whelp Gloves, Spider Silk Slippers, Green Iron Boots, Water Breathing. 375 rep, about 2.5g net (the most expensive stop; drop Green Iron Boots and Water Breathing first).
3. **Ride to Arathi** (Thandol Span), Refuge Pointe FP (45.7, 46.1):
   - Muggol Breezebeard (48.7, 55.8): Golden Rod, Elixir of Wisdom (*possibly Horde-only*).
   - Alyce (34.0, 23.3): Explosive Sheep, Fine Leather Pants (**craft: 14s**), Blue Overalls.
   - 375 rep, about 1.5g.
4. **Hillsbrad** (Southshore FP):
   - Kris Legace (80.1, 38.9): Pilferer's Gloves (**craft**).
   - Gorgrash (80.0, 48.5): Practice Lock, Heavy Bronze Mace.
   - Webbed Mudsnout Gnoll (62.4, 69.2): Free Action Potion.
   - About 300 rep, 1.2g.
5. **Alterac Mountains:**
   - Alan Sneeks (30.6, 61.0): Pearl-Handled Dagger, Ornate Spyglass, Lesser Wizard's Robe.
   - Sos'mol (38.4, 61.1): Ogre's Strength, Heavy Leather Ball (**craft: 5s**).
   - Optional: Bath'rah (80.5, 66.9), Phoenix Pants.
   - 450 rep, 1.3g.
6. **Fly to Aerie Peak** (Hinterlands FP 11.1, 46.1). Rhapsody Shindigger (26.9, 48.5): Mechanical Repair Kit (pouch pays 10s more than it costs). Juo (80.1, 55.4) is optional and far.
7. **Fly to Thorium Point** (Searing Gorge FP 37.9, 30.9). Three customers next to the flight master:
   - Burninate (38.8, 28.5): Solid Sharpening Stone.
   - Evonice (38.4, 27.7): Nightscape Shoulders (LW 185, craft ≈ buy).
   - Lolo (37.7, 26.6): Red Mageweave Pants.
   - Durganon (41.0, 58.4): Fire Protection Potion.
   - 500 rep, about 1g.
8. **Hearth.**

Total on us-111: **24 writs, 2,050 rep, 8g 10s net** (the earlier us-110 pass on this same loop was about 25 writs, about 2,250 rep, about 7.5g; the count difference is the optional Bath'rah / Phoenix Pants stop, which was not in this 24). No Diplomat on Rosandale.
- The time estimate (likely 60–90 min) is not measured. Craftman's Helper and WritPath compute it from real flight times.
- If one-customer-per-day turns out to be true, Kixxle/Alyce/Sneeks pay 1 writ each and the loop drops to about 1,000 rep. Then add the south loop:
  - Badlands: Lotwil (25.9, 44.9) and Steel Plate Helm (44.4, 11.4), both net-negative.
  - Swamp of Sorrows: Bullets Bigblast (70.1, 41.7).
  - There's no Alliance flight path in either zone; ride in from Thorium Point or Lakeshire.
- Rosandale has already turned in the Shipping Label. Selorbrook and Rosanbrook should still do their first Waylaid Crate at Marcy Baker (Redridge 9.5, 71) for the 2,000-rep quest once they hit level 10.

## 5. What Waypoint could build (proposal only, not built)
A deterministic `waypoint writs plan` script, read-only, which outputs a plan and a page:
- **Inputs:**
  - Writs + customers + flight masters from Craftman's Helper Data (GPL data from QuestieDB; keep the attribution).
  - Recipe skill + reagents from Mastercraft RecipeData.lua.
  - Skills from waypoint.db snapshots (Blizzard API).
  - Prices from the forever-ah connector: 3 + 3 `price_shopping_list` batches of 50 + reagents ≈ 7 calls, cached in `ah_prices`.
  - Today's done list, by hand or from SavedVariables if Craftman's Helper stores it.
- **Score per writ:** net = writ + min(buy, craft if skill ≥ s and the recipe is known) − pouch avg (with a conservative Artisan setting). Report c/rep and rep/min, where minutes come from a travel-time matrix (FlightLengths.lua + crossings).
- **Solve:** choose a set (knapsack on rep vs gold cap) then order it (Held-Karp ≤10 stops, 2-opt above). Respect one per order per day, plus an optional one-per-customer switch until that's settled.
- **Output:** a shopping list (he clicks each purchase in game) and an ordered route with NPC coordinates and flight hops. It never buys, clicks or moves anything.
- **Honest assessment:** Craftman's Helper already does about 85% of this in game. Waypoint's added value is cross-house price comparison, the craft-vs-buy view across alts, and a morning "today's best 25" page.

## 6. Still unverified
- Whether one writ per customer per day applies (conflicting sources).
- The Artisan pouch average (75s vs 1.52g).
- The five race-masked writs.
- The 0-rep hand-in bug status.
- Whether wowfah's house-to-ruleset labels stay confirmed (current mapping: Normal Alliance `us-111`, Blackwater `us-117`; see WAYPOINT.md).
- Route minutes.
- Whether Rosandale knows the world-drop LW recipes.
- The 41 turn-ins Craftman's Helper doesn't know yet.
- Codex-listed addons not checked in files: WaylaidMaster, Forever Writs & Crates.

## Fan-out cross-check (Codex writs run, 9:38–9:42 AM CT)
- **Agreements (checked):** tiers 75/125/200 + pouch, no Favor; level 10, tradeable; Nov 9 dungeon drops; once per named order per reset; writ + item in bags; Quill/Receipt 15 Favor at Dianne Softstep (9.1, 76.5); receipt = 50 rep; Shipping Label 2,000 rep + 50 Favor; Diplomat 2–10%; Performance Bonus 5/10/15%; Friendly→Honored = 120 receipts / 1,800 Favor.
- **Codex claims I verified from files:** WritPath has auto accept/hand-in and one purchase per click; Forever Favor reads profession skill and does craft vs buy.
- **Disagreements:**
  - Same-customer limit: Codex flagged it correctly as disputed.
  - Codex gives skill 135/140 for Herbalist's Gloves / Dark Leather Shoulders (conquestcapped). Mastercraft's learn skill is 110/115. These are probably different measures (orange vs learn). Both are under 197, so this doesn't matter for Rosandale.
  - Codex gives the pouch for Artisan as "price conservatively" (agrees).
- **Codex-only, not checked:** WaylaidMaster and Forever Writs & Crates features; the Wowhead route suggestions (Duskwood→STV, Arathi→Hillsbrad); the "Sealed Apprentice's Writ" in client data.
- **Codex missed:** Craftman's Helper (the best fit) and CrateScope's default auto turn-in.
- **Claude writs run** (finished 9:49 AM CT, `fanout-2026-11-23/writs/claude.md`):
  - **Agrees** with this note and Codex on tiers, pouches, the once-per-order daily limit, delivery rules, Quill/Receipt, Diplomat, hotfixes and the 0-rep bug (Nov 19 podcast).
  - **Disagreements:**
    - Per-tier skill numbers. Warcraftmaps, wow.gg and conquestcapped disagree on most rows. Claude flags this itself, and it matches my Mastercraft vs conquestcapped mismatch. **Check the recipe in game before buying a writ to craft.**
    - Daily-limit readings. Mamytwink reads it as "one writ of each rank per day", WritPath says one per customer, and conquestcapped / wow-professions say once per order. **The Craftman's Helper code follows once per order.** Still unsettled.
    - Profession counts. Warcraftmaps counts from the game files: Alch 28 / BS 29 / Eng 29 / LW 29 / Tail 31, plus 4 orders with no recipe. Craftman's Helper's Wowhead-based list has 30/29/32/30/31. Both total 150.
  - **Claude-only, partly checked:**
    - (Forum report, not fetched by me.) The Archmage Xylem Potion of Demonslaying writ is bugged and can't be completed (forum, Nov 21). That one is in Craftman's Helper's list, so skip it.
    - The receipt route (Wowhead Shadovvsun) is priced above.
  - **Claude-only, not checked:** WaylaidCost (78k downloads; per Claude it has no route and "never buys"); MFO and Waylaid Forever skill checks (page level); Sealed writ AH prices on Horde (goldcap 25–27s), which roughly match my us-110 pulls; the forum claim of Neutral→Honored "in an hour, ~60g" via 180 crates + 120 receipts; Reyko's route STV→Duskwood→Deadwind→Swamp→Riverglade.
