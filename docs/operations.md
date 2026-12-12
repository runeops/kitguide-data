# Waypoint operations notes

Historical research notes from 23 Nov 2026, moved here from an internal README. The current repo overview is in [README.md](../README.md). The agent spec is in [WAYPOINT.md](../WAYPOINT.md).

## Research pass

Research date: Monday, Nov 23, 2026, about 1:29–1:35 AM CT (America/Chicago). Methods: WebSearch and WebFetch only. No Battle.net sign-in, no developer account, and no API keys were requested or used.

## Public character data

**Confirmed route: yes** — there is a no-login, public way to look up WoW Forever characters: Blizzard's official Forever Armory on worldofwarcraft.blizzard.com. A second, programmatic route (the Battle.net Profile API with namespace `profile-forever-{region}`) is reported to work by community testers, but it needs a developer client-credentials token, is still undocumented on develop.battle.net, and was not called in this pass.

Forever has no realms. A character is identified by a two-part name (first name + surname) that is unique inside one region (US / EU / KR / TW). Do not invent a realm slug.

### 1. Official Armory website (nothing required)

Auth: **nothing**. Searching other characters does not require a Battle.net login. The "Log In to View Your Characters" prompt is only for listing *your own* account characters, progress, and achievements.

Blizzard's written rule on the Armory page: a character must be at least level 10 to show. Community sources add that a character typically appears only after it has logged out at that level. One third-party guide (wowarmoryforever.com, last checked Nov 16, 2026) reported at least one apparent level-1 public profile; treat exceptions as unverified.

Example search URLs (region in the path, query is the full name):

- Americas & Oceania: https://worldofwarcraft.blizzard.com/en-us/forever/us/armory?q=Arbrook%20Rosanbrook
- Europe: https://worldofwarcraft.blizzard.com/en-us/forever/eu/armory?q=Arbrook%20Rosanbrook
- Korea: https://worldofwarcraft.blizzard.com/en-us/forever/kr/armory?q=Arbrook%20Rosanbrook
- Taiwan: https://worldofwarcraft.blizzard.com/en-us/forever/tw/armory?q=Arbrook%20Rosanbrook

Community-reported character page form (no realm in the path):

- `https://worldofwarcraft.blizzard.com/en-us/forever/{region}/armory/character/{first}-{surname}`
- Example of the pattern: `https://worldofwarcraft.blizzard.com/en-us/forever/us/armory/character/arthas-afterlife`

**Checked this pass**

- The Forever Armory page loads with game version "World of Warcraft: Forever" and region selectors for Americas & Oceania, Europe, Korea, and Taiwan. Citation: https://worldofwarcraft.blizzard.com/en-us/forever/us/armory
- A no-login search for `Arthas` on the US Armory returned many public rows, each with full name, level, class, and (usually) ruleset. Examples from that result: Arthas Afterlife, 29 Paladin, Normal; Arthas Asmodeo, 26 Shaman, PvP; Arthas Aurelius, 29 Paladin, Roleplay PvP. Citation: https://worldofwarcraft.blizzard.com/en-us/forever/us/armory?q=Arthas
- `Arbrook Rosanbrook` (Night Elf Druid; realm unknown, and Forever has no realms) returned **0 results** on US, EU, KR, and TW. Unverified why: below level 10, has not logged out, spelling or region issue, or the character is not in the public catalog yet.
- Direct fetches of character profile pages (`.../armory/character/arthas-afterlife` and `.../armory/character/daxan-windfury`) returned only site chrome ("Follow Warcraft"), likely because the page is a JavaScript app. The US URL `.../armory/character/arbrook-rosanbrook` returned HTTP 500. **Unverified in this pass:** the exact contents of an official character profile page (item level, equipped gear, professions, talents). Community descriptions of those pages (wowarmoryforever.com, Nov 16, 2026 review; loreforeverwow.com guide, Nov 18, 2026) say a profile can show level, item level, race, class, faction, ruleset, equipped items, stats, specialization, and professions. Those claims were not independently rendered here.

### 2. Battle.net Profile API (developer client-credentials token, not a player login)

Auth for a public character lookup: **an app client-credentials token** — a Blizzard developer client id/secret, not a player Battle.net login. Auth for listing *your* characters (`/profile/user/wow`) is different: **a player OAuth user token** (community reports use the `wow.profile` scope).

Community-probed Forever namespace and realmless path (not official documentation):

```
GET https://{region}.api.blizzard.com/profile/wow/character/{first}-{surname}?namespace=profile-forever-{region}
```

Example quoted by community notes (EU, last checked there on Nov 5, 2026, 3:15 AM CT / 09:15 UTC):

```
GET https://eu.api.blizzard.com/profile/wow/character/daxan-windfury?namespace=profile-forever-eu&locale=en_GB
```

Reported character document fields include `name`, `surname`, `level`, `average_item_level`, `faction`, `race`, `character_class`, `ruleset` (not `realm`), `guild`, and links to sub-documents. Reported working sub-paths include `/equipment`, `/specializations`, `/professions`, `/statistics`, `/achievements`, `/reputations`, `/quests`, `/collections`, `/encounters`, `/pvp-summary`, `/appearance`, `/status`, and `/character-media`. Characters are said to appear from level 10, after logout.

Account (player-login) route, community-reported:

```
GET https://{region}.api.blizzard.com/profile/user/wow?namespace=profile-forever-{region}
```

**Official documentation status: unverified as published, and almost certainly still unofficial.** Fetches of https://develop.battle.net/documentation/world-of-warcraft/profile-apis and related portal pages returned only the JavaScript shell, so the live docs could not be read as text. Community sources and Blizzard forum threads through mid-November 2026 still describe the Forever namespaces as undocumented. A request for official clarification (Nov 15, 2026) had no visible Blizzard staff reply when fetched: https://us.forums.blizzard.com/en/blizzard/t/wow-forever-%E2%80%94-official-clarification-on-api-savedvariables/60597

Older pre-launch writeups (for example wowforevertierlist.com, Oct 18, 2026) saying there is no Forever namespace or Armory are **out of date**.

This API was not called here (no keys). Treat endpoint behavior, EU 404 reports from early November, and ToS/permission to use an undocumented namespace as **unverified / unofficial**.

Citations:

- Community API notes (client-credentials examples, realmless paths, fields): https://mhuijskens.com/WoWForever/Api/
- Community forum writeup (Nov 5, 2026 onward): https://us.forums.blizzard.com/en/blizzard/t/wow-forever-api-what-works-so-far-plus-a-ts-client/60334
- Pre-launch probe thread (namespaces first reported Nov 2, 2026, still labeled undocumented): https://us.forums.blizzard.com/en/blizzard/t/world-of-warcraft-forever-api-namespace/59774

### 3. Hardcore Helper (not a no-login public lookup)

https://www.hardcorehelper.com/ is a Forever gear/talent/dungeon/profession helper. It does **not** offer a public "look up any character by name" armory.

How it loads a character, per the homepage:

- "Import my character from Battle.net" — this is a **player Battle.net login** (the site does not publish a docs page spelling out OAuth scopes; the exact grant is unverified here). The "data may take up to 30 min to update; logging out in-game can help" note is consistent with Profile API logout timing, but that mechanism was not inspected.
- Alternative: fill in faction, race, class, spec, level, and professions manually. No Battle.net account required, and also no live character read.

Hardcore Helper is therefore evidence that Blizzard character data is reachable *with a player login*, not evidence of a no-login name search. Use the official Armory (or, if a developer app is later approved, the Profile API) for public lookups.

### Practical takeaway for the owner's characters

- To check a character without any login: open the official Forever Armory, pick the region, and search the full two-part name.
- `Arbrook Rosanbrook` was not in the public catalog on US, EU, KR, or TW at this check. If the character is below 10 or has not logged out, that is the usual explanation given by Blizzard and community armories.
- Programmatic reads of level, item level, gear, and professions appear possible through `profile-forever-{region}` with a **developer client-credentials token** (not the owner's Battle.net password). That route is still unofficial. Do not create a developer account or request keys unless the owner explicitly asks.
- Listing every character on his Battle.net account still needs **his** OAuth login (`/profile/user/wow`). SavedVariables on his PC remain the fallback for characters that are not yet public.

## Forever AH connector sanity check

`user-forever-ah` tool `list_houses` was called once with `region=us`. The connector works. It returned 16 houses: one unified rollup plus 15 "real" houses. House ids are `us-110` through `us-121` and `us-123` through `us-125` (no `us-122`), matching community notes on Forever auction house ids (Alliance, Horde, and Blackwater). Credit: Forever AH and Blizzard's Battle.net API.

| Slug | Name | Type | Last updated (America/Chicago) |
| --- | --- | --- | --- |
| us-all | All Auction Houses | unified | Mon Nov 23, 2026, 1:25:08 AM CT |
| us-110 | Alliance Auction House | real | Mon Nov 23, 2026, 1:25:08 AM CT |
| us-111 | Alliance Auction House | real | Mon Nov 23, 2026, 12:25:14 AM CT |
| us-112 | Alliance Auction House | real | Mon Nov 23, 2026, 12:24:54 AM CT |
| us-113 | Horde Auction House | real | Mon Nov 23, 2026, 12:25:13 AM CT |
| us-114 | Horde Auction House | real | Mon Nov 23, 2026, 12:25:15 AM CT |
| us-115 | Horde Auction House | real | Mon Nov 23, 2026, 12:24:54 AM CT |
| us-116 | Blackwater Auction House | real | Mon Nov 23, 2026, 12:24:57 AM CT |
| us-117 | Blackwater Auction House | real | Mon Nov 23, 2026, 12:24:57 AM CT |
| us-118 | Blackwater Auction House | real | Mon Nov 23, 2026, 12:24:54 AM CT |
| us-119 | Alliance Auction House | real | Mon Nov 23, 2026, 12:25:00 AM CT |
| us-120 | Horde Auction House | real | Mon Nov 23, 2026, 12:24:58 AM CT |
| us-121 | Blackwater Auction House | real | Mon Nov 23, 2026, 12:24:54 AM CT |
| us-123 | Alliance Auction House | real | Mon Nov 23, 2026, 12:24:59 AM CT |
| us-124 | Horde Auction House | real | Mon Nov 23, 2026, 12:25:00 AM CT |
| us-125 | Blackwater Auction House | real | Mon Nov 23, 2026, 12:24:54 AM CT |

Source timestamps were UTC (`2026-11-23T07:25:08Z` and `2026-11-23T06:24:54Z`–`06:25:15Z`) and are converted above to America/Chicago (UTC-6). Other regions (`eu`, `kr`, `tw`) were not requested in this single call.

**Ruleset mapping (verified 23 Nov 2026, 9:25 AM CT):** the 15 house ids are not labeled by ruleset in the Blizzard API or in `list_houses`. The owner's US Normal Alliance house is `us-111`, Normal Blackwater is `us-117`, Normal Horde is `us-114`. See [WAYPOINT.md](../WAYPOINT.md) for the listing-count evidence (wowfah, AzerothAuctions, live `dynamic-forever-us` counts) and for the other rulesets. Do not default prices to `us-110` (that house is US PvP Alliance).
