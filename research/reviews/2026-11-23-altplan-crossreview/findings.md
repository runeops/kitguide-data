# Alt plan cross-review: merged findings (23 Nov 2026, CT)

Reviewers (independent, same brief `prompt.md`, read-only, live web): Claude `claude -p --model fable` -> `claude-fable.md`; Codex `codex --search exec -m gpt-6.2-astra` -> `codex-astra.md` (+ `codex-astra.log`). Invocations: `invocations.txt`. No secrets, waypoint.db, or auth files were passed; the bundle held the Page source, a WAYPOINT.md roster excerpt, research notes and validator outputs.
Every verdict below was re-checked by Waypoint against the cited source (fetched 12:15-12:25 CT) or the warcraft-forever MCP before the Page was edited.

## Disputed claims and verdicts

| # | Plan claim | Reviewers | Verdict | Source checked |
|---|---|---|---|---|
| 1 | Selorbrook: "Tailoring can reach 300 at any level", "3 points at L9" | Both: WRONG | **WRONG.** Journeyman needs level 10, Expert 20, for every craft. Artisan Tailoring: foreverspec (7 Nov, build 70790) says no gate; wow-professions and Method say 35. Earliest points: 150 at L10, 225 at L20, 300 at L35 (maybe earlier if the exemption is real). | https://www.wow-professions.com/forever/tailoring-trainers ("It requires Tailoring 200 and level 35"); https://foreverspec.com/professions/profession-changes/ |
| 2 | Rosandale earns "9"; Bottom line 9+6+3+1 | Both: arithmetic error | **WRONG.** Rosandale has 8 left (LW 225, 300 + 6). 1 earned + 8 + 6 + 3 = 18. | Internal arithmetic |
| 3 | "18 + 15 = 33 account total" | Both: roster subtotal only | **Clarified.** 65 challenges exist (Classes 27, Tradeskills 18, PvP 12, Adventure 2, Dungeons 3, Raids 3). Spend cap 16, from earned points only; account has ~5 now. | https://news.blizzard.com/en-us/article/24307383/get-to-know-the-world-of-warcraft-forever-legacy-system |
| 4 | Transmutes "shared 47h cooldown" | Both: WRONG | **WRONG.** Arcanite 47h, essence transmutes 23h, Iron->Gold / Mithril->Truesilver 1h. Shared timer unconfirmed. | https://timesaver.gg/blog/wow-forever-profession-cooldowns-gold (12 Nov) |
| 5 | Salt Shaker "once he reaches 300" | Codex: WRONG | **WRONG.** Use requires LW 250 (timesaver); MCP recipe 19567 yellow 270. | timesaver (above); warcraft-forever MCP search_records "Salt Shaker" |
| 6 | "Every 60: Dedicated Study 23h" | Codex: WRONG | **WRONG.** 23h is right, but Rosanbrook's 60 build (000053__030002003) doesn't buy it. | Live decode with warcraftforever legacy SDK |
| 7 | Waylaid Crates take gathered bundles | Both: incomplete | **WRONG (incomplete).** Crates take gathered or crafted bundles (bars, bolts, cured hides, Engineering parts). | https://classicwowforever.com/professions/ (27 Oct) |
| 8 | Node rule "first to finish takes the node" | Both: too simple | **Corrected.** Herbs: one gather. Ore veins: multiple taps, other players can take one. Player posts only. Irrelevant between the owner's own characters. | https://us.forums.blizzard.com/en/wow/t/possible-mining-bug/2364425 (27 Sep, beta) |
| 9 | Melee weaving | Claude: UNVERIFIED (beta bug); Codex: playstyle documented, reset UNVERIFIED | **UNVERIFIED (unchanged).** Beta bug #14: melee resets Auto Shot timer, still open, last confirmed 16 Oct. No patch note found. | https://github.com/ClassicWoWCommunity/forever-bugs/issues/14 |
| 10 | Rugged only from level 45+ beasts | Both: UNVERIFIED | **UNVERIFIED.** All guides reuse Classic data (45-60 / 50-60). | Reviewer sources; no Forever loot table found |
| 11 | ~800 Rugged for 225-300 | Both: route estimate | **CONFIRMED as estimate, but route-dependent:** elitistgaming 808, wowsod 778, Wowhead 593 (25+120+24+160+264), wow-professions 698-974, timesaver ~390 (Chimera/Frostsaber). | https://www.wowhead.com/forever/profession-leveling-guides/leatherworking ; https://www.wow-professions.com/forever/leatherworking-leveling-guide ; https://timesaver.gg/tools/wow-forever/professions/leatherworking |
| 12 | Garanley swap timing (40 vs ~20) | Codex: keep 40; Claude: ~33-35 (opinion) | **40 holds; 20 is not supported.** Stalker's Mail Boots (first Forever mail he can wear): LW 200 (orange 205), requires level 40, BoP. Swapping at 20 gains no wearable gear. ~35 is a defensible opinion. | https://foreverchanges.pro/item/252562/stalkers-mail-boots |
| 13 | Gathering rank gates | Claude: sources disagree | **Disputed** (no gate / 10-25 / 5-10-20-35). Added to the Page as unverified. | Reviewer sources |

## Confirmed
- Legacy: 1 point at 150/225/300 for the 6 crafts only, account-wide, 16-point cap (Blizzard article above).
- Points kept after unlearning: UNVERIFIED by both (fan site says kept; no Blizzard statement).
- Rank gates J10/E20/A35 for crafts (wow-professions, foreverspec, classicwowforever).
- High Order Skyborne: Walk on Air, Wind Blessed (2% haste), Elemental Insight (5% vs Elementals), Read Leyline; no profession racial (https://foreverwow.com/racials/). Not Night Elf-tier per Conquest Capped sims, but ~1% for Survival.
- Mooncloth 95h (Tailoring 230), Salt Shaker 71h, Dedicated Study 23h, writ professions (Alc/BS/Eng/LW/Tail; no Enchanting).
- Talent strings: all 10 re-validated via warcraft-forever MCP validate_talent_build (12:12 CT): valid, complete, splits as shown (hunter rev 2, shaman 5, priest 2, paladin 3, druid 4).
- Legacy strings: all 10 decoded live (rev 3, 16 points each, prerequisites met).
- Perk effects: Working Overtime +20%, Bountiful Harvest Scarce-only 100%, Performance Bonus needs BH 5 (client data in legacy.json + reviewers).

## Fact update from the owner (12:21 CT)
Rosanbrook now: Well Rested 5 (`_05_`, valid). Leveling target changed from `000051_055_` (had Bountiful Harvest) to `05_055001_` = Well Rested 5, Talented 5, Working Overtime 5, Thrill 1 (valid, complete, 16). The Working Overtime/Thrill fill is Waypoint's suggestion, not the owner's decision. BH 5 + Performance Bonus 3 stay at 60 (`000053__030002003`, still valid).

## Page changes
Ore wording (rows, coverage, gaps); Rosandale 8 / bottom line; Selorbrook gates and steps; Tailoring gate text; account-total text with earned-points note; transmute and cooldown lines; Salt Shaker 250; Dedicated Study scope; crate wording; Rugged beast-level caveat; Rugged route range row and callout; first-mail fact; new "When to swap" row; guesses (unlearning, Tailoring, gathering gates, Rugged levels, nodes, weaving); talent re-check note; 7 new sources; Rosanbrook Legacy row.

## WAYPOINT.md
No decided fact was wrong, so it's unchanged. The 800 Rugged target is still a valid upper-middle estimate.
