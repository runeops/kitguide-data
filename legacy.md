# WoW Forever Legacy System — research notes

Researched 23 Nov 2026 (America/Chicago) for Waypoint planning around the owner's Alliance US roster:

- **Arbrook Rosanbrook** — Night Elf Druid, level 1
- **Arbrook Selorbrook** — Gnome Priest, level 9; Enchanting + Tailoring planned (main profession pair)
- **Arbrook Rosandale** — class and level unknown; holds cloth and gold to fund Selorbrook

The owner said Legacy is an important part of the setup. This file is the working brief. Claims are tagged **Official**, **Client** (community sites or connectors reading the live/beta client), **Community**, or **Unverified**.

## How to read the sources

**Official (use first)**

- [Get to Know the World of Warcraft: Forever Legacy System](https://news.blizzard.com/en-us/article/24307383/get-to-know-the-world-of-warcraft-forever-legacy-system) — the main design article
- [World of Warcraft: Forever Deep Dive Panel Recap](https://news.blizzard.com/en-us/article/24303313/world-of-warcraft-forever-deep-dive-panel-recap)
- [WoW: Forever—What's New and What Feels Familiar](https://news.blizzard.com/en-us/article/24315821/wow-foreverwhats-new-and-what-feels-familiar)
- [How PvP Progression in World of Warcraft: Forever Works](https://news.blizzard.com/en-us/article/24303316/how-pvp-progression-in-world-of-warcraft-forever-works)
- [New Player's Starter Guide](https://worldofwarcraft.blizzard.com/en-us/news/24315280)
- [WoW: Forever Hotfixes](https://news.blizzard.com/en-us/article/24315281/wow-forever-hotfixes-november-20-2026) (living page; entries dated)

**Client extracts (strong for ranks, gates, tooltips; not official rulings)**

- [ForeverDB: Legacy system explained](https://foreverdb.net/article/legacy-system-explained) and [practical guide](https://foreverdb.net/guide/legacy-system) (client builds through 1.60.1.71037)
- [wowfdb.com Legacy perk calculator](https://wowfdb.com/legacy/) (same build 1.60.1.71037)
- Everloot local dump `/workspace/forever-research/everloot/web/src/data/game-data/legacy-perks.json` (build 1.60.1.70959, labeled "found in game files, unconfirmed")
- user-warcraft-forever `search_records` for the Dedicated Study spell (dataset from build 1.60.1.71037)
- [Hardcore Helper Legacy guide](https://www.hardcorehelper.com/forever/guides/legacy-system) (updated 27 Oct 2026, "live game client")

**Community / local notes (use with care)**

- Local companion notes: `forever-essentiels.md`, `metiers-forever.md` (French; some perk numbers marked probable)
- [warcraft.wiki.gg Legacy System](https://warcraft.wiki.gg/wiki/Legacy_System) — useful overview, but its tree tables look incomplete (Unknown nodes, rank counts that disagree with later client extracts). Prefer ForeverDB / wowfdb / Everloot / Hardcore Helper for ranks.
- Mail and bank writeups: [WarcraftMaps bank alt](https://warcraftmaps.com/guides/bank-alt), [Destructoid storage](https://www.destructoid.com/how-do-bank-and-storage-work-in-wow-forever/). Same-account mail timing is not settled.

Warcraft Forever's published docs (`search_docs` → `legacy`) cover only the embeddable perk calculator API, not gameplay rules. Everloot `answer_sources` did not return Forever Legacy gameplay evidence (it hit 2023 Warcraft Wiki lore instead). WoW Forever KB (`gblaku.github.io`) had no usable Legacy hits in this pass.

---

## 1. What Legacy is

**Official.** Legacy is Forever's account-wide *horizontal* progression system. It rewards exploring classes, professions, dungeons, raids, PvP and the world, rather than adding combat power. Blizzard designed it so alts are encouraged but not required: every advantage a character can use can be earned on a single character.

It has three parts:

1. **Legacy Challenges** — achievement-like, one-time goals (65 at launch). Each completed challenge grants **1 Legacy Point**.
2. **Legacy Perks** — three talent trees (Professions, Adventure, Resourcefulness). Each character spends the account's points independently, up to a launch cap of **16 points per character**.
3. **Legacy Rewards** — a cosmetic / toy track that advances with the account's total points (four rewards at launch; more planned per content update).

Open the window with the shield icon on the menu, or the default hotkey **Y**. (**Official.**)

The system is meant to grow: new challenges, new perks in existing trees, later new trees, and a higher spending cap. (**Official**, Deep Dive and Legacy article.)

There is **no official heirloom gear** tied to Legacy. The closest "heirloom-like" effects are perks such as Well Rested (faster / larger rested XP) and Working Overtime (easier profession skill-ups). Those are spent per character, not worn as items.

---

## 2. How it unlocks

**Official.** The system opens as soon as the account earns its first Legacy Point. The three stated ways:

- Reach **level 25** on a character (the usual path)
- Reach **150 skill** in a **non-gathering primary** tradeskill
- **Explore the entire world map** on one character

The owner's characters are levels 1 and 9, so the account almost certainly does not have Legacy yet unless an unseen character already did one of the above. (**Guess**, pending an in-game check.)

> **Superseded (2026-11-23):** the sentence above was written before Rosandale was counted. Rosandale (Shaman main) is level 47, and the Nov 21 screenshots show Legacy at 4/65 with 0 points available. Legacy is unlocked on the account. Advice below that assumes it is locked, or plans to rush Selorbrook to unlock it, no longer applies. Individual point spends are still unverified.

---

## 3. What is shared across characters — and what is not

### Shared (account-wide)

| Thing | Scope | Source |
| --- | --- | --- |
| Legacy Points and completed Challenges | Battle.net account, all **non-Hardcore** characters | **Official** |
| Ability to spend those points (each character has its own 16-point budget) | Every non-Hardcore character, independently | **Official** |
| Cosmetic Legacy Rewards (toy, pet, tabard, mount) | Account; "accumulate on your entire account" | **Official** for the rewards existing; **Client** for thresholds and the claim NPC (see §6) |
| Points across Normal, PvP, Roleplay, and Roleplay-PvP | Stated as Battle.net account-wide for non-Hardcore | **Official** ("all your non-Hardcore characters"); **Community** (ForeverDB, Hardcore Helper) explicitly includes those four rulesets |

Hardcore (not launched yet) is the exception. See §7.

### Not shared

| Thing | Notes | Source |
| --- | --- | --- |
| Gold | Per character. Moving it requires mail (or a guild bank). No official account-wide gold pool. | **Community** (WarcraftMaps, storage guides). **Official** starter guide tells you to "store materials you want to keep in a bank" but does not describe an account bank. |
| Bank tabs, bags, backpack | Per character. **Unverified** whether an account bank is enabled; community guidance is to plan around mail and a bank alt. | **Community** |
| Cloth, reagents, crafted items | Per character until mailed or auctioned | **Community**; follows from gold/bank not being shared |
| Professions and skill levels | Per character. Challenges for a given profession threshold are earned **once per account**, not once per character. | **Official** (challenge list is "for each" profession, one point each); **Client** (ForeverDB: two characters with the same profession do not double the points) |
| Perk allocations | Each character spends separately and can specialize differently | **Official** |
| Heirloom-like items | None found in official Legacy coverage | **Official** (omission); **Community** (WarcraftMaps: no heirloom gear / account-bound items in the client) |

Blizzard's math for "alts are optional": one character can earn up to **29 points** alone (3 from its class levels, up to 6 from two crafting professions, 12 from PvP, 2 from Adventure, 6 from dungeons and raids). That is already more than the 16-point spend cap. (**Official.**) Extra alts still matter for the *cosmetic track* (up to 65 points) and for *class/profession diversity*.

---

## 4. Legacy Challenges

**Official** unless noted. These work like achievements, not like a weekly checklist. Each is completed **once per account**. They do **not** reset on Tuesday. Waypoint daily reports should not treat "Legacy challenges" as a weekly chore, except the three Field of Honor journey milestones below.

**65 challenges = 65 points at launch**, in six categories.

### Classes — 27 points

For **each of the nine classes**, reach level **25**, **45**, and **60** (3 points per class). A second Priest does not grant another Novice/Experienced/Master Priest point. (**Official**; class names and "first time" wording **Client**, ForeverDB.)

The owner already has two different class tracks in play: **Druid** (Rosanbrook) and **Priest** (Selorbrook). That is 6 possible points if both reach 60. Rosandale's class is the open question: a third class adds 3 more; a second Priest or Druid adds none.

### Tradeskills — 18 points

For **each of the six non-gathering primary professions**, reach skill **150**, **225**, and **300**.

The six, per **Client** (wiki, ForeverDB) matching the official count of 18: Alchemy, Blacksmithing, Enchanting, Engineering, Leatherworking, Tailoring.

**Mining, Herbalism, Skinning, Cooking, First Aid, and Fishing do not award challenge points.** (**Official** says "non-gathering primary"; secondaries confirmed **Client**.)

Selorbrook's planned Enchanting + Tailoring pair can earn up to **6 account points** if he is first to those thresholds. Putting the same two professions on Rosandale would not add more challenge points.

### Player vs. Player — 12 points

- Honor ranks **3, 7, 10, 13, and 14** (5 points)
- **Exalted** with each battleground reputation (4 points)
- Complete the Field of Honor season-journey quest for **weeks 4, 7, and 10** (3 points)

**Official** (Legacy article and PvP article): those three journey tasks grant a Legacy Point, and because they are tied to Legacy they **remain available in future seasons**. They are seasonal milestones, not a repeating weekly Legacy reset.

### Adventure — 2 points

- Explore the entire world map **on the same character**
- Complete the Lord Valthalak dungeon-set questline

### Dungeons — 3 points

Defeat the final boss in all dungeons in three level bands: 15–25, 26–45, and 46–60. **Client** sources name the lists (Novice / Experienced / Master Spelunker). Official hotfixes (undated entry on the living hotfix page, among early-November fixes): "Defeating Balnazzar should now correctly count toward the Legacy Challenge Master Spelunker."

Dungeon entries are limited to **5 per hour** as of the 20 Nov 2026 hotfix (**Official**; was 10). That affects how fast dungeon-band challenges can be farmed, not whether they reset.

### Raids — 3 points

- Defeat Onyxia
- Defeat all **13** Hyjal Summit bosses
- Defeat all **8** Barrow Deeps bosses

Raids are not open yet. They unlock on **9 Dec 2026** for level 60s and are planned to reset weekly (**Official**, Blizzard raid overview, 20 Oct 2026, https://worldofwarcraft.blizzard.com/en-us/news/24303009):
- **Barrow Deeps** — 10 players, 8 bosses. Under Mount Hyjal; entrances also connect through Winterspring and Blackmaw Hold.
- **Hyjal Summit** — 20 players, 13 bosses. Summit of Mount Hyjal near Nordrassil.
- **Onyxia's Lair** — 40 players, one encounter. Dustwallow Marsh. Each raider must have the **Drakefire Amulet** in their inventory (it does not need to be equipped). Alliance and Horde each have a faction-specific attunement chain ending in Upper Blackrock Spire.

---

## 5. Spending points: perk trees

**Official** for the 16-point cap, the three tree names, and the prose description of each perk. **Client** for ranks, percent values, column gates, and most tooltips (ForeverDB, wowfdb, Hardcore Helper, Everloot files, warcraft-forever spell record). Those numbers agreed across the client extracts; the wiki.gg tree table does not, and should not be used for ranks.

Rules that matter for planning:

- Each rank costs **1 Legacy Point**. Cap **16** per character at launch. (**Official** cap; **Client** for 1 point per rank.)
- A tree's middle column opens after **5 points spent in that tree**; the right-hand (column 3) perk opens after **10**. (**Client.**) Implication of the official 16 cap: **a character can afford only one column-3 perk** (10 in the tree + 1 for the perk = 11; a second column-3 would need 22).
- Some perks also sit behind an arrow to a neighboring perk (**Client**, with a caveat: ForeverDB is not sure how many ranks of the prerequisite are required and assumes all of them). Documented arrows:
  - Dedicated Study ← Bartering
  - Performance Bonus ← Bountiful Harvest
  - Talented ← Well Rested
  - Frequent Flier ← Field Guide
  - Reagent Economy ← The Quick and the Dead
  - Permanence ← Gourmand
- Changing a spend: the client UI has Apply / Undo / Reset ("unlearn all of your legacy perks?"). ForeverDB does not know if a reset costs gold. wowfdb says a class trainer can reset them. **Unverified** which is current, and whether it costs gold. Official is silent.

### Professions

| Perk | Ranks | Gate | Effect at max (Client) | Official description |
| --- | --- | --- | --- | --- |
| Working Overtime | 5 | none | +4/8/12/16/20% chance to gain a skill point in any primary, secondary, or class tradeskill (incl. Lockpicking) | Increases chance to gain a skill point in all tradeskills, including class-specific ones |
| Bountiful Harvest | 5 | none | +20/40/60/80/100% more likely to discover Scarce materials from Mining, Herbalism, Skinning | Helps you find additional Scarce resources when gathering |
| Master Chef | 5 | 5 in tree | 10–50% chance cooking produces an extra result | Chance for cooking recipes to produce additional results |
| Bartering | 2 | 5 in tree | 5%/10% off the gold price of items from all vendors | Reduces the gold price of items purchased from vendors |
| Performance Bonus | 3 | 5 in tree, and Bountiful Harvest | 5/10/15% chance to get 100% increased Merchant's Favor on ACA / Durotar Supply crate turn-ins | Sometimes gain increased Merchant's Favor from those factions |
| Luremaster | 2 | 5 in tree | 25%/50% chance to catch an extra fish while a lure is active | Chance to fish up extra fish |
| Dedicated Study | 1 | 10 in tree, and Bartering | Active ability: 25 sec cast, **23 hour** cooldown; +1 skill in your lowest primary or secondary tradeskill; or 2–4 random Elemental Essence if both primaries and all three secondaries are at 300 | **Official:** "a daily cooldown." **Client** tooltip and warcraft-forever spell record: 23 hour cooldown, 25 sec cast |

Bartering's tooltip covers vendor *item* prices. It does not mention training, flights, or repairs; ForeverDB says do not count on those. **Community**, not officially narrowed.

Working Overtime does nothing once professions are capped, so it is a leveling-the-profession perk to consider swapping off later (**Community** advice, ForeverDB).

### Adventure

| Perk | Ranks | Gate | Effect at max (Client) |
| --- | --- | --- | --- |
| Well Rested | 5 | none | Rested XP accumulates 4–20% faster; rested cap increased 4–20% |
| Thrill of Adventure | 5 | none | On a non-trivial killing blow, gain 1–5% max health and mana over 10 sec. Ineffective in dungeons, raids, and battlegrounds |
| High Alert | 2 | 5 in tree | Stealth detection as if 1–2 levels higher. Ineffective in battlegrounds |
| Talented | 1 choice of 5 | 5 in tree, and Well Rested | Talent points start at level 9, 8, 7, 6, or 5 instead of 10; still capped at 51 total points. **Official:** "up to 5 levels lower than normal." You do not end with more talents at 60 |
| Field Guide | 3 | 5 in tree | 8/17/25% shorter cooldown on placing camp features (official: the cooldown is 1 hour) |
| Field Medicine | 2 | 5 in tree | Recently Bandaged shortened by 5/10 sec. Ineffective in dungeons, raids, battlegrounds |
| Frequent Flier | 1 | 10 in tree, and Field Guide | 50% cheaper flight paths, flight mount 20% faster |

### Resourcefulness

| Perk | Ranks | Gate | Effect at max (Client) |
| --- | --- | --- | --- |
| Gourmand | 3 | none | Food buffs last 33/67/100% longer |
| The Quick and the Dead | 2 | none | 5%/10% faster while dead; helpful spells cost no resources for 1/2 min after resurrect or until combat. **Official hotfix:** now correctly reduces the mana cost of a Priest's Divine Spirit. Earlier hotfix also fixed it sometimes not working |
| Reinforce | 5 | none | 8–40% less durability loss on death |
| For Great Honor | 5 | 5 in tree | 2–10% more Honor Points |
| Permanence | 2 | 5 in tree, and Gourmand | Party/raid long-duration class buffs and camp rest benefits last 50/100% longer |
| Diplomat | 5 | 5 in tree | 2–10% more reputation |
| Reagent Economy | 1 | 10 in tree, and The Quick and the Dead | Class abilities no longer require reagents purchasable from vendors. Soul shards are not vendor reagents (**Client**, wowfdb) |

**Official vs client disagreement on Reagent Economy:** the official article also says "tier 1 camping features to require no materials to craft." Client tooltips fetched by ForeverDB and Hardcore Helper only mention vendor reagents. Until confirmed in-game, count on the reagent half; treat the camping half as **unverified**. **Official hotfix (17 Nov 2026):** "Reagent Economy should no longer randomly stop working."

Each tree also has two locked "future update" nodes in the client. (**Client.**)

---

## 6. Cosmetic Legacy Rewards

**Official** names four launch rewards, with more planned per content update. Official does **not** publish the point thresholds or the claim NPC.

**Client** (ForeverDB, wowfdb, wiki.gg, local companion notes):

| Account points | Reward |
| --- | --- |
| 15 | Holstered Replica Ironforge Air Rifle (toy; shootout that can stun other players and keep score) |
| 25 | Spectral Bear Cub (pet) |
| 40 | Spectral Bear Tabard |
| 55 | Reins of the Spectral Bear (mount) |

ForeverDB: claim from **Innkeeper Wiley in Ratchet**, both factions. The client's track goes up to 90, but only these four rewards exist and only 65 points exist at launch. Local companion notes already flagged the 15/25/40/55 thresholds as **probable** and worth an in-game check; the Spectral Bear mount at 55 is widely repeated.

These cosmetics have no combat power. (**Community** / Hardcore Helper; consistent with official "toys and cosmetic items.")

---

## 7. Hardcore (not in play yet)

**Official.** Hardcore is not available at launch. When it is:

- Challenges completed in **non-Hardcore** rulesets **do not** show up in Hardcore
- A challenge earned **in Hardcore** grants that challenge in **all other** rulesets (one-way)
- PvP Legacy Challenges cannot be completed in Hardcore, so Hardcore launch will add **12** Hardcore-specific challenges

Do not plan the owner's current roster around Hardcore until it exists.

---

## 8. Mail, gold, cloth, and a banker / funder alt

Legacy does **not** move cloth or gold. Rosandale funding Selorbrook is a normal same-account transfer problem, not a Legacy perk.

What is reasonably established:

- **Official:** characters can group, guild, dungeon, and raid only with the **same Ruleset and faction**. PvP rulesets are one faction per account. Names are two-part (first name + surname), unique per region. The starter guide tells new players to store materials in a **bank**.
- **Community:** gold, bank space, and bags are per character. There is no confirmed working account bank, so mail (and optionally a guild bank) is the practical transfer path. Mail is **same faction**; community guides also say **same ruleset**. A letter can hold up to **12 item stacks** plus gold, with a postage fee. Soulbound items cannot be mailed. Type the full name (`Arbrook Selorbrook`).
- **Unverified / disagreed:** whether same-account mail is instant (WarcraftMaps says yes; other guides say they have not timed it in Forever). New-account mail limits are unverified. Whether a hidden account-bank feature is enabled is unverified; plan as if it is not.

Implications for Rosandale:

- He only helps Selorbrook if he is **Alliance** and on the **same ruleset**. Confirm both.
- Park him by a mailbox, bank, and auction house if he is primarily a funder. (**Community** bank-alt pattern.)
- Legacy perks on a parked banker are low value, except maybe later Bartering if he buys vendor materials in bulk — and Bartering is a column-2 perk, so it is not an early-game banker trick.
- If Rosandale is also being leveled, his **class** and **professions** should be chosen for account challenges, not to copy Selorbrook.

---

## 9. What this changes about leveling order

1. **First Legacy Point is the bottleneck.** Until someone hits 25, or 150 in Enchanting/Tailoring/another crafting primary, or full-map exploration, nobody can spend perks. Selorbrook (level 9) is the natural first 25. A **possible** earlier unlock: use Rosandale's cloth to push Selorbrook's Tailoring to 150 before level 25, then immediately put Well Rested and/or Working Overtime on him for the rest of leveling. Whether the cloth pile is large enough is an in-game question. (**Plan / guess.**)
2. **Once the account has points, every character can spend them**, including a fresh alt. That is the actual "heirloom" effect: Well Rested on Rosanbrook later will make his 1–60 faster, using points Selorbrook earned. (**Official** sharing rules; the "spend on the baby alt" part follows and is a recommendation, not a quote.)
3. **Class diversity pays; duplicate classes do not.** Rosanbrook (Druid) and Selorbrook (Priest) are already a good split. Rosandale should be a third class if he is going to be leveled.
4. **Profession diversity pays the same way.** Selorbrook should keep Enchanting + Tailoring. Rosandale should not take those two if the goal is Legacy points. Gathering on a traveler is still useful for Bountiful Harvest later, but it earns **zero** challenge points.
5. **Challenges are long-term account goals**, not a weekly loop. The only time-gated Legacy points are Field of Honor journey weeks 4, 7, and 10 (and those persist into later seasons). Raid challenges wait until raids open.
6. **A funder alt is still necessary.** Legacy does not replace mailing cloth and gold.

---

## 10. Recommendations for the owner's three characters

Labeled **Guess** where this is a plan, not a rule.

1. **Keep Selorbrook as the unlock character, and consider a Tailoring-150 rush if the cloth is there.** (**Guess.**) Level 25 is the default unlock. If Rosandale can feed enough cloth for Tailoring 150 first, Selorbrook can open Legacy early and spend points while still in the teens. Otherwise, just play him to 25. Either way, he should take Enchanting and Tailoring as planned: that pair is up to 6 unique account points and is the point of the funder setup.

2. **First points on Selorbrook: Working Overtime while he is burning cloth, Well Rested when he is questing.** (**Guess.**) Both are column-1 and can be bought with the first points. ForeverDB's generic tip is to put the first five into Thrill of Adventure; that is a solo-leveling comfort perk and is fine, but it does not save cloth or speed rested XP. Given this roster's stated plan, profession and rested-XP perks are the better first spend. Respec later if a reset is cheap (cost **unverified**). Aim later, once ~11 profession-tree points exist, at **Dedicated Study** (daily / 23-hour free skill-up, then essences at 300). That path is Bartering 2 + Working Overtime and/or other profession ranks to reach the 10-point gate.

3. **Do not copy Selorbrook's class or professions onto Rosandale if he will be more than a mailbox.** (**Guess**, based on official "once per class / once per profession" challenges.) Keep him Alliance, same ruleset, and use mail to send cloth and gold to `Arbrook Selorbrook` (full two-part name). If he gets leveled, pick a **third class** and two **other** crafting professions (for example Engineering + Alchemy, or Blacksmithing + Leatherworking) so the account gains new points instead of repeats. If he stays a parked banker, skip spending perks on him until the 16-cap is raised or there is a clear Bartering use.

4. **Leave Rosanbrook as the Druid point-farm, not the current focus.** (**Guess.**) At level 1 he is not the unlock path. After the account has points, put **Well Rested** on him when he starts leveling so Selorbrook's earlier challenges speed the Druid. He can take gathering or a third/fourth crafting pair later; he should not also take Enchanting + Tailoring if Selorbrook is doing those.

5. **At 60, Selorbrook may have to choose one deep tree.** (**Guess.**) Only one column-3 perk fits in the 16-point cap. For a Priest who crafts and heals, the live choice is probably **Dedicated Study** (if professions stay central) versus **Reagent Economy** (vendor reagents gone; official also claimed free tier-1 camp features, unverified in the tooltip) plus The Quick and the Dead, which officially now correctly cheapens **Divine Spirit**. Do not spend toward both column-3 perks on the same character. Frequent Flier is the other column-3 option and is less important if gold is coming from Rosandale.

---

## 11. Open questions only an in-game screen can answer

- **Arbrook Rosandale:** class, level, professions, ruleset, and where he is parked. This is the biggest missing input.
- Confirm all three characters are **Alliance** and on the **same ruleset** (Normal / PvP / RP / RP-PvP). Mail and play-together both depend on this.
- Whether any other character already exists and has already unlocked Legacy (level 25, profession 150, or Explore Azeroth).
- Selorbrook's current Enchanting / Tailoring skill, and how much cloth and gold Rosandale actually holds (enough for a 150-skill rush or not).
- In the Legacy window, once it opens: current account points, which challenges are done, respec / reset cost, reward thresholds, and whether Innkeeper Wiley is the claim NPC.
- Same-account mail delivery time, and whether an account bank is actually usable.

---

## 12. Corrections for Waypoint's own reports

- Legacy Challenges are **one-time account achievements**, not weekly reset chores.
- The only weekly-adjacent Legacy points are Field of Honor journey weeks **4, 7, and 10**, and those stay completable in later seasons (**Official**).
- Do not assume Great Vault, Mythic+, heirlooms, or an account-wide gold/cloth pool.
- Credit price data, when used later, to Forever AH and Blizzard's Battle.net API; this file does not include prices.

## Respec cost (from the owner, 2026-11-23)
First Legacy respec costs 10 gold per character. Later respec costs: unknown.
