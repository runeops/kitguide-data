# Waylaid Crates · Merchant's Favor · Azeroth Commerce Authority (WoW Forever) — 2026-11-23

"Merchant Authority" in the owner's question = the **Azeroth Commerce Authority (ACA)**, Alliance. Horde twin: **Durotar Supply and Logistics (DSL)**. Read-only research; every line cites a live Forever source. `[unverified]` = community/guide claim or addon-author claim not confirmed by Blizzard/Wowhead data.

Sources (fetched 2026-11-23):
- [WH] Wowhead Forever guide, updated 2026-11-19 — https://www.wowhead.com/forever/guide/azeroth-commerce-authority-reputation-professions
- [EGT] Endgame Tools, updated 2026-11-05 (client 1.60.1.71037 + Wowhead) — https://endgametools.com/en/wow-forever/news/wow-forever-merchants-favor
- [GG] games.gg hands-on guide (date not shown) — https://games.gg/world-of-warcraft/guides/wow-forever-waylaid-crates-turn-in-fills-and-merchants-favor/
- [WF] warcraftforever.com item data, client build 1.60.1.71037, observed 2026-11-22 (Warcraft Forever connector) — e.g. https://warcraftforever.com/items/248549/waylaid-crate
- [PS] Polestar 0.4.2.2 files (Polestar_Guides/Guides.lua), released 2026-11-22
- [MC] Mastercraft 2.1.1 files (Forever.lua), released 2026-11-22
- [WAH] Waylaid Auction Helper v1.3.0-forever files (Favor.lua), released 2026-11-19

## How it works, step by step
1. **Get a crate.** Ordinary mobs drop a **Waylaid Crate** (item 248549, green, req. level 10, stacks to 20, "Read the label to identify the shipment") [WF]. Drop range ~level 7–26 and "rare… one to three on the way to 20" [GG, unverified]; Wowhead commenters call drops very rare [WH comments, unverified]. Crates are tradeable, so the AH is the fast source [GG, unverified; consistent with the AH-scanner addons below].
2. **Read the label.** Using it turns it into one of 30 typed crates (Herbs / Ore / Textiles / Curiosities = white; Fabrics / Ingots / Parts = green), tiers Apprentice & Journeyman (lvl 10), Expert (lvl 20), Artisan (lvl 35) [EGT; WF shows e.g. "Waylaid Crate: Expert Ore" req 20, "Artisan Ore" req 35].
3. **Fill it with ONE bundle** from its list (e.g. Apprentice Ore: 20 Copper Ore or 20 Tin Ore; Expert Ore: 10 Gold Ore or 20 Mithril Ore) [EGT, WF]. It becomes a soulbound **Sealed <Tier> Crate**, no vendor value [GG]. Known beta issue: crates don't work with items whose max stack is smaller than the quantity required [EGT quoting Blizzard beta known issues].
4. **Turn in** at the camp: Alliance — **Marcy Baker**, Three Corners, Redridge (~9.6, 70.9); Horde — **Dokimi**, west of Crossroads (~50, 29.2) [WH, EGT]. Turn-in is a quest ("A Sealed Crate").
5. **Merchant's Favor paid** (currency 3402) [EGT]: white 5 / 10 / 15 (Apprentice / Journeyman / Expert), green double 10 / 20 / 30 [WH table, EGT]. Artisan: unknown per EGT (Nov 5); WAH's code assumes 20 / 40 "from the author in game" [WAH, unverified]. Plus a few silver per crate (2s50c white Apprentice … 10s) [GG / foreverchanges via EGT, unverified; Wowhead shows none].
6. **First crate → Shipping Label** quest (98248): one-time 50 Favor + 2,000 rep [EGT via Wowhead]; ~650–660 XP [GG, WH].
7. **Reputation comes from Craftsman's Writs, not crates.** Crates pay no standing [PS note; EGT]. Writs drop as Sealed Craftsman's Writs [EGT, "one guide", unverified], 150 known, daily crafting-order quests for Alchemy, Blacksmithing, Engineering, Leatherworking, Tailoring, paying 75 / 125 / 200 rep [EGT]. A Wowhead commenter reports getting no rep from writs/crates [WH comment, unverified].
8. **Rep thresholds** from Neutral: Honored 9,000, Revered 21,000, Exalted 42,000 [EGT]. Honored → Advertising License (toy quest: Dwarven Tradeskill Signpost); Revered → Packmule Treat companion [EGT "Wowhead adds"; PS: 1,500 Favor, Revered]; Exalted → tabard [EGT].
9. **Spend Favor** at the camp vendors: 312 recipes (Alchemy, BS, Cooking, Enchanting, Engineering, LW, Tailoring; 30–360 Favor each; all of them ≈26,565 Favor) [EGT]. Wowhead lists Friendly/Honored on 180 recipes; the client shows none — "not settled" [EGT]. Profession **Certifications** (account title) [EGT]; MFO's page says skill 300 + 1,000 Favor [MFO page, unverified]. **Pack Kodo** mount 6,000 Favor, level 60 [EGT].
10. **Uncertified Scribe** (Kurvelk Shadowhoof, Barrens per Wowhead): Forger's Quill (reroll a writ, 15 Favor) and Forged Delivery Receipt (empty crate → 50 rep, 15 Favor) [EGT].
11. **Legacy perks**: Performance Bonus — 5/10/15% chance a crate pays double Favor; Diplomat — up to +10% rep [EGT, citing Blizzard's Legacy post].
12. **Caps / timers:** writs are daily [EGT]. No weekly cap or crate limit found in any source → "NOT FOUND", not "none".

## Who benefits (the owner's roster)
- Rosandale (47): can fill Apprentice–Expert crates; Artisan from 35. Profession recipes matter only for alts with the listed crafts. Herbalism/Mining/Skinning output fills white crates directly.
- Gold angle: green crates often cheaper per Favor via crafted mats (Cured Heavy Hide = 15 Favor/item) [EGT]; price-check first. Selling crates on the AH vs filling is an addon-computed decision (below).

## Pack coverage (verified in files)
- **Polestar 0.4.2.2**: "Supply Factions Reputation" guide + one guide per Craftsman's Writ (e.g. "Craftsman's Writ: Elixir of Wisdom"), ACA/DSL camp notes, Packmule Treat guide [PS Guides.lua]. → Navigation/where-to-go covered.
- **Mastercraft 2.1.1**: has a "Supplies" page (Favor currency 3402 + supply reps) but its crate detection matches only the names "Waylaid Supplies" / "Supply Shipment" (`CRATE_WORDS`, Forever.lua) — the SoD-style items. Forever's crates are named "Waylaid Crate" / "Waylaid Crate: <type>" [WF], so **Mastercraft very likely does not see Forever crates** (code-verified mismatch; in-game confirmation pending).
- **Bags: Alts / Auctionator**: counts and prices only; no crate planner.
- → Genuine gap: "which crate + bundle is cheapest per Favor / what can I seal now".

## Addons (all Interface 16001, files read 2026-11-23)
| Rank | Addon | File / date | DLs | What | Overlap / notes |
|---|---|---|---|---|---|
| 1 | **Waylaid Auction Helper** https://www.curseforge.com/wow/addons/waylaid-auction-helper | v1.3.0-forever, 2026-11-19, MIT | 18,077 | AH scan → cheapest crates + bundles for a Favor goal; writ (rep) plan; tracker buy→mail→fill→turn in; counts alts' bags/banks | Low. Own AH scan (no Auctionator dep). Buy button = one click per purchase (`ConfirmCommoditiesPurchase` only inside the click — Buy.lua) → not automation, but it spends gold on your click. |
| 2 | **Merchant's Favor Optimizer** https://www.curseforge.com/wow/addons/merchants-favor-optimizer | 1.1.0, 2026-10-20, GPLv3 | 3,473 | Fill-Now (have/need), goal planner, writs, recipes/Certifications, loot alerts, Send to Auctionator, Tracker Dock | Medium: tooltips + loot alerts add noise; optional TomTom. Last update 1 month ago (stale vs Nov hotfixes). |
| 3 | Waylaid Crate and Writs Helper https://www.curseforge.com/wow/addons/waylaid-crate-helper | 0.8.1, 2026-11-22 | 2,754 | AH side panel, cost/Favor, writ calculator, Auctionator hook | **Same folder name `WaylaidHelper` as #1 — cannot install both.** |
| — | Wayfavor https://www.curseforge.com/wow/addons/wayfavor | not downloaded | — | AH cost per Favor | page only, unverified |

## What Waypoint could track (proposal, not built)
- Merchant's Favor balance (currency 3402) and ACA standing per character: from SavedVariables of WAH (`WaylaidHelperDB`) or MFO (`MFO_DB`) if installed; ACA rep possibly via Blizzard profile API reputations on `profile-forever-us` (unverified that the faction is exposed).
- Shipping Label done: Rosandale's 23 Nov 2026 9:38 AM CT `quests_completed` lists 98248 and 98247 (both named Shipping Label). The owner confirmed it. ACA standing from the same pull is Neutral 2,650 / 3,000 (faction 2586).
- Crates/sealed crates in bags across alts from Bags: Alts SavedVariables (item 248549, sealed 248765–248773 per WAH).
- Daily writ done/not-done reminder (writs are daily).

## Cross-check with the Codex (ChatGPT) fan-out — `fanout-2026-11-23/codex.md`
Codex ran with live web search (log shows the queries), read-only sandbox, no secrets.
**Agree (both found it, same source):** the crate loop; Marcy Baker/Dokimi coordinates; white 5/10/15 and green 10/20/30; Shipping Label 50 Favor + 2,000 rep, ~650–660 XP; writs pay 75/125/200 and cover 5 professions; Honored 9k / Revered 21k / Exalted 42k; Performance Bonus and Diplomat perks; Pack Kodo 6,000 Favor; Artisan payout not confirmed (both flag WAH's 20/40 as an estimate); the stack-size beta bug.
**Codex claims I checked myself and added:**
- Merchant's Favor is **per character** — confirmed on wow-professions.com (date not shown): "Merchant's Favor is per character, so every character has to earn its own."
- Alliance Uncertified Scribe is **Dianne Softstep**; Forged Delivery Receipt needs **Friendly**, Forger's Quill needs **Honored** (15 Favor each) — confirmed on the same page.
- Friendly at 3,000 — consistent with WH's comment showing x/3000 at Neutral; accepted.
**Only Codex claimed it (unverified, not in the plan):** Advertising License costs 1,200 Favor; tabard 200 Favor + 5g; Pack Kodo also needs Exalted + Journeyman Riding (not in the page text I could fetch); a 7.1% Artisan Parts drop from 14 Bloodaxe Evokers (foreverdroprate.com, sample too small); method.gg's note that crates give rep (contradicts EGT/Polestar); a 30-per-day dungeon cap (one forum player).
**Disagreement:** Codex says there's no official source for the dungeon-entry limit. There is one: Blizzard's hotfixes of 2026-11-20 say "Players can now reset and enter each dungeon a maximum of 5 times per hour (was 10)" (https://news.blizzard.com/en-us/article/24315281/wow-forever-hotfixes-november-20-2026). No daily cap is confirmed.
**Other crate addons only Codex listed (not downloaded, unverified):** WaylaidMaster (1.8k DLs), Waylaid Crates – Forever (884), Forever Favor (395), Crate Ledger (63), Forever Writs & Crates (31). Waylaid Auction Helper (18k DLs, files read) stays the pick.

## Cross-check with the Claude fan-out (`fanout-2026-11-23/claude.md`, finished; merged 2026-11-23 9:50 AM CT)
- **Agrees with this note and Codex:** camp NPCs and payouts; Shipping Label 2,000 rep + 50 Favor; writs give rep, not Favor; Nov 9 / 17 / 20 hotfixes.
- **Claude-only, now verified** against [Endgame Tools (updated Nov 5)](https://endgametools.com/en/wow-forever/news/wow-forever-merchants-favor):
  - Advertising License Application: 1,200 Favor, Honored (signpost toy quest; Elaine Compton 10.2, 71.2).
  - Packmule Treat pet: 1,500 Favor, Revered per Wowhead.
  - ACA Tabard: 200 Favor, Exalted.
  - Reins of the Pack Kodo: 6,000 Favor, level 60 (Huey Sunnydale 8.5, 71.9).
- **Claude-only, still unverified:**
  - Pack Kodo needing Exalted + Journeyman Riding, and being account-wide (wowforever.be, undated).
  - Artisan crate payout 20/40 (only an addon changelog).
  - Community reports that crates give no rep after the first, from forum threads on Nov 12 and 14. These match "writs give rep, crates give Favor".
- **Disagreement:** the Horde camp coordinates. Wowhead's guide says Barrens 42, 34; Endgame Tools gives 49.7, 29.5 (Dokimi 50, 29.2). This doesn't matter for Alliance characters.
- **Correction from the writs research:** CrateScope 1.4.1 auto-turns-in sealed crates **by default** (AutoTurnIn.lua, `autoTurnIn = true`). Keep it out, or run `/crates auto` to switch it off.
