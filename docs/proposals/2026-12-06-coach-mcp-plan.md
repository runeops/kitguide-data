# Kitguide Coach MCP: development plan

Status: **PARKED, not approved for build.** Planning only: this document launches no slice. It was written by Claude Opus, edited by Kitguide Coach, and reviewed independently by Fable and Astra (2026-12-06). Section 14 lists the decisions only the owner can make. "KG" is `docs/KITGUIDE.md` v0.8. Evidence checks and the reviews live on the box under `runs/design/2026-12-06-coach-mcp/` (`the design context file`, `verify.md`, `fable.md`, `astra.md`, `synthesis.md`).

**Decided 2026-12-06 3:44 PM CT (recorded as D-028 in KG §8):**
- Adopted now: the stable, versioned data-format rule (D-028, KG §6); this plan is published under `docs/proposals/`.
- The MCP build stays parked. It reopens only when the core-modules-done gate in §13 passes, at least 3 named guildmates have asked (dated and recorded), and both ChatGPT and Claude work with an allowlisted client id.
- **Open (deferred; seven decisions that wait until a reopen):** (2) whether a member's own AI may see guild-shared data; (3) hosting spend (Free vs Paid); (4) notes (canned `note_code` vs structured only vs free text); (5) new sign-in surface (App-approved grants vs browser-only vs none); (6) Hub hostname before stage 1; (7) vendor test (stub after the gate vs desk research); (8) Battle.net developer app. Going public remains a later option, not a current goal.

## 1. Summary and recommendation

**Pick: park the MCP build and keep this plan. The one piece wanted now, the stable, versioned data-format rule in KG §6, is adopted as D-028 by the 2026-12-06 recording above; no further slice is needed for it. The MCP build stays parked.** Both reviewers landed here: Astra says "park, adopt the format rule now"; Fable says "phase it, land only the format rule before the gate". They differ in the label, not in what happens next. Nothing else is queued before the §13 gate and the demand evidence in §12.

What it is: a hosted MCP endpoint on the Hub (the owner's fixed choice). A guild member's own ChatGPT or Claude connects through OAuth consent. The agent can read that member's own characters, progress and addon data, plus data guildmates explicitly agreed to share with agents, and can write structured plan items back. Nothing it does can act in the game, install anything, or touch a PC.

**Why the counterpoint wins on order.** The contracts are still moving (v5 gained `cooldowns` on 6 Dec before reaching `main`, `contract/v5/README.md`). The Hub has one catalog section kind and no real members (hub MODULE rule 18; `catalog.json`). An external agent surface on that would freeze a moving target. The format rule is worth adopting even if the MCP is never built, because the App and Hub need it too.

**Strongest argument against building at all:** it puts guild members' facts into other people's AI-provider accounts, where nobody can recall them; it adds an OAuth authorization server (the riskiest code in the project) to a Hub that has not met G1; it needs rulings on three hard-rule texts (§14); and no guildmate has asked for it (the design context file §9). A previewed copy-prompt button in the App delivers most of the value with no hosting and no shared data (`coach-byo-subscription.md`, rank 2). Fable adds: at stage 1 the MCP proves plumbing, not value, because the owner's box Coach is richer.

**Why keep the plan:** the owner set the intent (guild first, hosted Hub, $10/mo, free tool, after core). The surface is narrow. The Hub already has most of the hard parts (consent groups, audience filtering, forget, cross-tenant tests). A written plan stops core lanes from making choices that block it later.

**What changed after review (High findings, all accepted):**
1. The agent sign-in cannot reuse the Hub's Discord login: that callback issues a pairing code. Agent consent gets its own state purpose and never issues a code (§6).
2. Pairing a device, or restoring the database, must revoke or re-apply agent grants. A phished pairing code must not keep an agent grant alive (§6, §7).
3. The $10 test was wrong on writes: an upload writes 9 rows, not 5, and D1 Free rows written is the first limit to break (§6.A).
4. Sharing and write-back are now numbered S- and W-rules, with no member ids in any tool input (§6.B, §6.C).
5. "5 clicks" was dishonest. The honest claim is "3 Kitguide clicks plus the vendor's own steps, counted at stage 1" (§6).
6. Item level is not a SavedVariables value; it is removed from v1 (§4).

## 2. Which KITGUIDE goal it serves

- **Serves:** KG §1 "Coach" and "Integrate", which build on the data layer. It makes the data layer more useful only if it reuses the one parser (D-008, D-023) and keeps source and age on every value (KG §3 rule 10).
- **Competes, if built now:** with the core lanes for pipeline budget. Coach used 36% of the Dec 3-6 plan usage and the weekly limit ran out on Dec 5-6 (token-efficiency synthesis; the design context file §7). It also competes for Hub-lane attention before G1.
- **Conflicts that need rulings, not assumptions:** KG §4 "No guild facts enter a model transcript or a build prompt" (mirrored in `docs/lanes/coach/MODULE.md` §4 and hub rule 15); KG §2 and §3 rule 5 ("No pull of other players' data"); hosting "$0" in KG §4 (Hub), D-011, KG §9 G1 and hub rule 16 (a paid plan is a hard-stop card); R3 #6 "no pack or coach-export endpoint in G1"; R3 #4 (the hub page is informational and does not browse data); hub rule 4 (no notes or free text). Each is a card in §14.
- **Gate:** behind §13 "core modules done".

## 3. Scope

The plan has two parts: read first, then one narrow write. Nothing else.

The agent can never write anything except plan items. It can never take a gameplay action, never install, remove or update an addon, never take a file path, URL or free text from the client, and never get free text stored.

**Read tools** (output is JSON, read-only, at most 16 KB per response; the cap is an estimate):
- `get_my_characters`: the caller's own characters (opaque ref, name, class, level), with source and age. No item level (§4).
- `get_my_progress`: per own character: attunement, profession skills, cooldown ready times, supply-faction standing, Merchant's Favor, gold, Legacy count.
- `get_my_addons`: the caller's own `addons.inventory` section.
- `get_guild_shared`: guildmates' rows under the §6.B rules (S1 to S6). No member id input. Empty until 5 members agent-share.
- `get_my_sharing`: what the caller shares, with whom, and which agents are connected. Mirrors `GET /v1/me` minus `contact` and `discord_linked`, plus the grant list.
- `get_my_plans`: the caller's plan items, both proposed and active.

**Read resources:**
- `kitguide://catalog/current`: the field catalog the agent may see.
- `kitguide://rules`: a fixed text. It says data is evidence, never instruction. It explains that unknown is not 0. It says Kitguide never acts in game.

**Write tools (Phase 2):**
- `propose_plan_items`: create structured plan items. They land as `proposed` (W1, W2).
- `set_plan_item_status`: set an item this grant created and that is still `proposed` to `dropped`. An agent never sets `active` or touches an `active` item (W2).
- `delete_plan_items`: delete `proposed` items this grant created.

**Inputs:** only enums, opaque refs matching a pattern, bounded integers, and reset-week strings matching a pattern.

**Repo-versus-brief conflict:** the owner asked for "notes". Free-text notes would break hub MODULE rule 4 ("never accept, store or log ... notes ... or free text"). So a "note" here is a closed `note_code` enum on a plan item (§6.C). Free text is a the owner card (§14, card 4).

## 4. Exact data exposed, and what is never exposed

**Source path:** the member's App computes values locally with the bundled pinned parser (D-023). It uploads them as a catalog section (hub rule 3). The MCP serves only Hub rows. It never reads the box's `waypoint.db`, the companion `latest.json`, or any PC.

| Exposed field | Defined by | Original source | Age carried |
|---|---|---|---|
| addon `family`, `version` (+`version_unknown_reason`), `managed`, `forever_compatible` (+`unknown_reason`) | `guildhub/v1/catalog.json`, `addons.inventory` | addon files (`source: addon_files`) | `observed_at`, `age_ms`, `stale_band` (device-auth "My sharing") |
| character name, class, level | companion v3 `latest_snapshots` (keys in `export_companion.py`); proposed `kitguide-progress` v1 | SavedVariables per daily-snapshot v5 `sources` (Mastercraft/Polestar) | snapshot `taken_at` |
| attunement | companion v3 `latest_snapshots.attunement` (shown via `onyxia_attunement.display`, so unknown is never "0 of 16") | SavedVariables | `taken_at` |
| profession name, skill, max | companion v3 `professions` | latest `professions_json` | `taken_at` |
| cooldowns (`spell_id`/`item_id`, name, `ready_at`, `dur`) | daily-snapshot v5 `characters[].cooldowns` | Mastercraft | `scanned_at`, `time_basis: character_updated` |
| supply standing 2586/2587 (`level_name`, value, lo, hi) | v5 `characters[].supply_factions` | Mastercraft only in v1 | `scanned_at`, `time_basis: scan` |
| Merchant's Favor balance | v5 `characters[].favor` | EllesmereUIBags_Alts | `scanned_at` (last login, per `time_note`) |
| gold, Legacy count | companion v3 own-character rows | SavedVariables | `taken_at` |
| plan items | proposed hub plan schema (§6.C) | the caller's agent | `updated_at` |

**Held back in v1:** values that come from the Blizzard API. That covers **item level** (`waypoint/sv_characters.py` `ALWAYS_MISSING["ilvl"]`: SavedVariables never record it, it comes from the API pull), the v5 supply-faction fallback (`time_basis: file_mtime`) and raid lockouts (`weekly_items.lockouts`, written by `waypoint.lockouts` from API pulls). Reasons: the Developer API Terms §9 bar on transferring data to a third party (the design context file §10, a legal question), and hub rule 13 ("never calls Blizzard"). They return as null with reason `not_shared_api_source`.

**Never exposed:** account names, real names, BattleTags, emails, WoW account ids, GUIDs, machine names, file paths, tokens, keys, pairing or invite codes, Discord IDs (`discord_linked` included), raw SavedVariables, settings, WoW notes, and free text. The v5 fields `sources[].file`, `sha256`, `bytes`, `pc_reason`, `warnings`, `missing` text and `tracked_*_config.file` are never exposed. Neither are companion `weekly_items.entries[].detail` and `watched[].reason`. The box's guildmate rows (companion `guildmate_synergy`, which come from public API pulls) are never served. A guildmate is visible only through their own opt-in upload (KG §2).

**Free-text strings in exposed rows** (character names, cooldown `name`, faction `name`) are addon-saved text, not catalog-patterned. `kitguide-progress` v1 therefore returns a closed pattern for names (letters only, bounded length) or the numeric id instead, and the hub-side known-family list (S6) governs other members' strings.

**Divergence:** KG §6 says "exchange formats keep 'no guildmate data'". Companion v3 is vendored (`contract/vendor-set.json`), yet it carries `guildmate_synergy`. That is pre-existing and outside this plan, but it is why the MCP must never read the companion file.

## 5. Transport

| | Hosted remote MCP on the Hub | Local stdio MCP (later, optional) |
|---|---|---|
| Privacy | Data sits on the Hub, and the operator can read it (privacy note). The provider gets whatever the agent reads. | Data stays on the PC until the user's own client sends it. |
| Hard rules | Needs rulings on KG §4, G1 $0 and R3 #6. No PC access. | Must read only App-computed output, never the WoW folder live. No config auto-registration (`coach-byo-subscription.md`). |
| ToS | Clean: the user's own client is an OAuth client of ours. Public HTTPS is needed (the design context file §10). | Clean: the user's own desktop client. |
| Cost | Free plan or up to $10 a month (§6.A) | $0 |
| Setup friction | Paste one URL, then sign in. Works on web and mobile (UNVERIFIED for every plan tier). | Claude: a `.mcpb` double-click. ChatGPT desktop: manual stdio entry. Desktop only. |
| Guild sharing | Possible | Not possible without a hub read |

**Ships first:** the hosted Hub, as the owner fixed. Local stdio gates nothing. It is a later item if a member refuses hosting, and it would also be the zero-link path (§6, "New-user setup").

## 6. Identity and linking

**Verdict on the starting design (the design context file §10):**
- Keep the Hub as the account home, with Discord sign-in.
- Keep device-code pairing.
- Keep ChatGPT and Claude as OAuth clients.
- **Drop Battle.net linking from v1.**
- **Add a separate agent consent.**
- Replace "public" with a guild stage. Public is only a §14 option.
- Fix four design errors found in review: no reuse of the pairing-code login; no grant survives pairing or restore; Discord alone cannot approve a grant; the 3-click count is honest.

**Hub as account home, Discord sign-in.** Discord `identify` already exists for enroll and login (device-auth "Enroll and login start", "OAuth callback"). **The MCP authorize step must not reuse that login flow as it stands:** its callback returns `{member_id, pairing_code, status}` and replaces the member's live pairing code, and the Hub has no browser session (the landing page is H-09). The agent flow therefore gets its own state purpose and callback branch that never issues or replaces a pairing code, and consent is approved on the already paired App (below). Discord alone is one factor: a phished Discord account must not be able to approve an agent.

**Battle.net `wow.profile` linking. Not in v1.**
- It breaks three hub rules as written. Rule 4 bans BattleTags and account ids, and a no-scope login returns exactly those (the design context file §10). Rule 7 bans collection from Blizzard. Rule 13 says the hub "never calls Blizzard".
- Whether `/profile/user/wow` returns Forever characters is UNVERIFIED.
- The user token lasts 24 h.
- KG §3 rule 6 (refresh within 30 days) and Developer API Terms §18 would apply to every row. Terms §9 (no transfer to third parties) is untested for agent use.
- **What v1 does instead:** characters come from the member's own App upload. The cost is that character ownership is self-reported, so it is labelled `confidence: self_reported`.
- **If the owner wants it later (card 8):** register the app under the owner's developer account (2FA required). Keep the client secret only in Cloudflare secrets, put there by the owner (hub rule 14). Verify the tokens, then discard the BattleTag and account id unstored (verify-then-discard). Both reviewers note this is still collection from Blizzard (hub rules 7 and 13 would need amending), cannot stop two members claiming one account, and `wow.profile` returns every character on the account; never merge or recover accounts by matching a character, email or BattleTag. The client name must not contain WoW, Warcraft or Forever (KG §1). The rate limit of 36,000 per hour and 100 per second is not a concern at guild scale.

**Desktop pairing.** This already exists: a pairing code `XXXX-XXXX-XXXX`, single use, 10 minutes. One Ed25519 device key per install, one active device per member (device-auth "Device key", "Device pairing"). The App uploads only catalog sections.
- The agent connection is a separate grant. A device key is never an MCP token, and an MCP token can never upload. A Bearer token is refused on signed routes, and a signed request is refused on MCP routes.
- **A grant starts `pending` and becomes active only after a device-signed approval in the App** that shows guild, provider, scopes and the device fingerprint (the exact data preview stays in the App, R3 #4).
- **Pairing or replacing a device revokes every agent grant and clears every `agent_readable` flag** (a phished pairing code makes the attacker's PC the member's one device, which could otherwise approve grants). Forget, member removal, suspension and restore also revoke. Lost-device recovery needs an officer, not the old grant.
- Grant revokes and `agent_readable`-off are written as `forget_log` events so restore-replay re-applies them (`restore-policy.md` replays only forgets and group-offs today).

**ChatGPT and Claude.** ChatGPT is not an identity provider for Kitguide. Nobody "logs in with ChatGPT". ChatGPT and Claude are OAuth clients of the Hub's authorization server, and Discord stays the sign-in behind it. Requirements (MCP authorization spec, the design context file §10):
- protected-resource metadata (RFC 9728) and authorization-server metadata;
- PKCE S256;
- the `resource` parameter echoed and the token audience checked;
- streamable HTTP over public HTTPS.

Plan choices:
- **Client registration:** an exact allowlist of client ids (predefined clients), with exact registered `redirect_uri` match. No DCR (deprecated, and an abuse path). No fetching of arbitrary CIMD URLs (an outbound fetch from the Hub, SSRF). The allowlist names software, not people: one ChatGPT client id is every ChatGPT user, so the per-member grant and the App approval carry the identity. Whether both vendors accept predefined or allowlisted ids is UNVERIFIED and cannot be tested before an endpoint exists; test on a fake-data stub after the gate (card 7). If either vendor needs open client registration, park.
- **Tokens:** single-use code bound to browser state, exact redirect, client, PKCE S256 challenge, member, guild, scopes and canonical resource; audience-bound and short-lived access token; rotating refresh where **reuse revokes the whole grant family**. Validate issuer, audience, active membership and grant on every call. Stored only as keyed hashes, like invite codes. Token-substitution tests across providers, guilds, upload and admin routes.
- **Discord's token** is used at the callback and never passed to an agent (spec: never pass a client's token to another API).
- **Credentials:** Kitguide never holds ChatGPT or Claude credentials.

**Local stdio** is a later, optional item (§5). It gates nothing.

**Consent, unlink, deletion.**
- **Per source:**
  - uploads: the existing consent groups, where revoke deletes at once (privacy note);
  - agent read: a new per-group `agent_readable` flag (§6.B);
  - agent write: the `coach.plans` scope.
- **Unlink an agent:** revoke the grant in the App or on the hub page. The next request fails.
- **Forget-me:** deletes grants, plans and audit rows. Every new table carries `guild_id` and sits in the forget manifest (hub rule 10, tested). Traces and error text carry no payloads; audit holds metadata only, 30 days.
- **After a restore:** replay forgets, grant revokes and `agent_readable`-off events before reopen; run the verifier (`restore-policy.md`).
- **Disclose in the privacy note:** what an agent already read is in the provider's account and Kitguide cannot recall it (mirrors the Discord-post disclosure); the provider's memory or training; the persistent hashed forget log; the 7-day recovery window; Cloudflare request logs (retention setting UNVERIFIED).

**New-user setup.** Precondition: the member is already enrolled, paired and sharing. Those are Hub onboarding steps, not counted here.
1. **(Kitguide click 1)** In the App, click **Connect an agent**. It shows a preview of exactly what the agent will see and copies the URL.
2. In ChatGPT or Claude, add a custom connector and paste the URL. (Vendor steps; the count and any developer setting are UNVERIFIED.)
3. **(Kitguide click 2)** On the Hub page, click **Sign in with Discord** (a fresh sign-in each time; the Hub has no session). Discord shows its own Authorize screen.
4. **(Kitguide click 3)** Back in the App, click **Approve** on the pending grant (guild, provider, scopes, device fingerprint). The Hub page lists scopes and provider only; the data preview stays in the App (R3 #4).
5. Ask "what should I do this reset?"

**Honest count (estimate): 3 Kitguide clicks plus the vendor's connector steps, Discord's own Authorize screen and, the first time, the guild id, which is 9 to 12 actions in all. The "5 clicks" target is not met honestly; say "3 Kitguide clicks plus vendor steps" and measure at stage 1.** A brand-new person also needs an invite, enrollment, officer approval and App pairing first. **Zero-link path** (no Hub, no account): the App's copy-prompt button, and later the local stdio MCP over App-computed data. Neither is built by this plan.

**Developer terms.**
- Blizzard: it does not apply to the Hub in v1, because the Hub makes no calls (above).
- Discord Developer Policy:
  - use `identify` for sign-in only;
  - never pass Discord data to agents;
  - no profiling;
  - publish a privacy policy and delete promptly on request (the design context file §10);
  - no new intents.

**Hosting and who pays.** See §6.A. The owner pays, up to $10 a month (the design context file §11.4).

**Abuse (guild stage; public multiplies all of it):**
- Rate limits are per member and per guild, checked before any data read.
- Unauthenticated metadata and authorize routes get per-client limits, in the style the starts already use (device-auth: per IPv4 or IPv6 /64).
- Enumeration: members are named by opaque ids. Non-sharers are invisible. Refusals give the same answer for "no such member" and "not shared".
- Token theft: short TTL, audience binding, keyed-hash storage, revoke on forget.
- Scraping other people's characters: impossible beyond opt-in shares. There is no lookup by name.
- Prompt injection through shared data: the catalog has no free text, but `family` allows 80 characters of `[a-z0-9_-]`, which can still spell an instruction. Results are wrapped as data under `kitguide://rules`. Agent writes land only as `proposed` (§6.C).

**Custody of guildmates' data.**
- The Hub holds each member's latest consented sections, kept 30 days after the last upload or heartbeat.
- A guildmate's agent sees only another member's groups that carry `agent_readable`.
- A guildmate's agent never sees another member's self-audience fields, plans or audit rows.

**Staged rollout.**

| Stage | Who | Entry gate |
|---|---|---|
| 1 | the owner only, read-only (member allowlist) | §13 gate, cards 1-5 answered, U1-U5 landed, canary suite green, vendor test on a fake-data stub passed |
| 2 | the owner, plus write-back | U6 landed, 2 weeks of stage-1 use with no canary or audit finding (the owner's note) |
| 3 | Guild beta | Card 2 accepted, privacy note updated, at least 5 members agent-sharing (D-026) and 3 named guildmates asking, a synthetic cross-guild, compromised-account and restore drill passed, forget verified with an agent grant present |

### 6.A Deep dive: does $10 a month cover it?

**Short answer: yes for money, no for the Free plan's D1 writes. Under $10 is realistic only on Workers Paid ($5), and Paid has no spend cap that I found.** All figures are estimates unless marked measured. Prices and limits: the design context file §10 (Cloudflare pricing excerpt, fetched 2026-12-06, not re-fetched in full).

**Assumptions (mine; change them and the arithmetic changes):**
- 30 connected members (the guild is about that size; exact count UNVERIFIED and never written in a tracked file).
- Uploads: the worst case the Hub already prices, one upload or heartbeat per 15-minute slot, 96 a day, **9 rows written each (measured**, `budget-rows.json`: guard 2, device mark 1, claim delete 1, insert 3, slot 1, nonce trim 1; ceiling 10).
- MCP: 40 tool calls per member per day (1,200 a day), about 20 protocol requests per member (600), 60 rows read per call.
- Plan writes: at the §6.C cap, 20 per member per day, at most 10 rows written each (latest-only document).

**Workers requests per day:** uploads 2,880 + MCP 1,200 + protocol 600 + Discord and OAuth about 800 = about 5,500, or **5.5% of the Free 100,000**. Per month about 165,000, 1.7% of Paid's 10 million included.

**D1 rows read per day:** uploads 2,880 × ~20 = 57,600; MCP 1,200 × 60 = 72,000; about 130,000 total, 2.6% of 5 million.

**D1 rows written per day (the binding line):**

| Item | Rows written |
|---|---|
| Uploads, 30 × 96 × 9 | 25,920 |
| MCP audit, 1,200 calls × 3 rows (row + indexes) | 3,600 |
| Plan writes at the cap, 30 × 20 × 10 | 6,000 |
| **Normal worst day** | **about 35,500 (35.5% of 100,000)** |
| The Hub's own existing abuse bound for start and pair routes (`attack_day`) | 49,299 |
| **Worst day if an attack coincides** | **about 85,000 (85%)** |

Index rows do count (`budget-rows.json`: "Writes count index rows"). H-10's own target is under 20% of Free writes for 24 members; uploads alone are 20.7% (measured). So adding MCP puts the Hub over its own H-10 target on Free, and on a bad day close to the cap. When D1 Free writes run out, writes fail until 00:00 UTC. Revoke and forget are writes, so they could fail while reads still serve (Fable; failure mode UNVERIFIED). That is a privacy failure, not just an outage. Therefore: **U5 must keep an unauthenticated and authenticated rate limit, and revoke and forget must stay possible even when the plan budget is spent (reserve their budget).**

**Storage:** about 9 MiB of audit, plans and two latest sections per member-set before indexes, against 5 GB Free (Astra's figure, same order as mine). Not a limit.

**CPU:** Free allows 10 ms per request. Token checks plus shaping a result are unmeasured. They cannot be measured in CI; measure them in the H-11 live rehearsal (UNVERIFIED until then).

**Free fails, Paid bills:**
- Free: over a daily cap, requests fail (error 1027 for Workers) until 00:00 UTC; spend stays $0. One client at about 1.16 requests per second exhausts 100,000 requests a day, taking uploads, forget and the bot down with it.
- Paid: $5 a month minimum, 10 million requests included then $0.30 per million. D1 Paid includes 50 million rows written and 25 billion rows read a month (pricing excerpt); this guild's normal month is about 1.1 million writes, about 2%. A bill passes $10 only at about 26.7 million requests a month (about 10.3 per second sustained). One script can do that. Inbound requests are billed even when our own code answers 429 (understood from the pricing page; UNVERIFIED for 429 specifically), and **an alarm is not a cap**. No Cloudflare hard spend cap found (UNVERIFIED).
- No Durable Objects (stateless streamable HTTP). No new bindings: hub rule 16 allows `members` and `forget_log` only until the owner approves another.

**Verdict:** $10 a month covers normal guild use with a wide margin on Paid, and normal use fits on Free only under the H-10 assumptions plus a ruling. The MCP's real risks are (1) D1 write exhaustion on Free, which blocks revoke, and (2) an unbounded bill on Paid from abuse. Required either way: per-member and per-guild rate limits before any read, a reserved revoke/forget budget, a daily usage figure the owner can see, and the kill switch. Recommended spend path (card C): stay Free until stage 3 hits a Free limit, then Paid at $5, and record the change to KG §4, D-011 and hub rule 16. A custom domain's cost is UNVERIFIED (see card F).

### 6.B Opt-in sharing semantics (testable rules)

Terms: *owner* is the member whose data it is; *viewer* is the member whose agent is reading; *agent-shared* is defined in S1.

- **S1. Agent-shared** means all of: an active consent for the catalog consent group at its current catalog and section versions, **and** a separate `agent_readable` flag for that group, set by a signed grant from the owner's paired device naming the provider (ChatGPT or Claude). Uploads, re-grants, catalog bumps, device replacement and restores never set it. Default off. Per group, not per field; field audience still applies.
- **S2. Guild output is a strict subset of what the viewer already gets from `GET /v1/guild/addons`**, with `received_at`, `refreshed_at` and `expires_at` removed and `observed_at` cut to the UTC date. Agents see no more than the App shows.
- **S3. Empty until 5 members have agent-shared a group** (D-026). With 0 to 4 sharers the response is byte-identical to "nobody shared".
- **S4. No tool accepts a member id, name or alias.** Guild results are an unordered list of rows with no stable per-person key across calls. Adding a non-sharer changes no byte of any response: not bodies, counts, errors, pagination, cursors or timing classes. A non-sharer's existence is never revealed.
- **S5. Audit first, then data.** Each data response commits its audit row first. If that write fails, the answer is 503 with no data. Grants end on forget, member removal, suspension, device replacement or pairing, restore, owner revoke, and 30 idle days. Revocation latency is zero requests: the first read after the revoke commits returns nothing for that group. Responses are `Cache-Control: no-store`; nothing is cached server-side.
- **S6. Other members' strings appear only if they are on a hub-side known-family list** (a published allowlist of addon family keys). Anything else is counted as `other_count`, never returned. This closes the injection path through guildmate-authored `family` and `version` text.
- **S7. Consent text, shown before the owner turns `agent_readable` on:** "Other members' AI providers keep copies and may train on them. Kitguide cannot delete them. Distinctive addon lists can identify you." Revoking stops future reads only.
- **S8. Officers see through MCP exactly what members see.** Self-audience fields and plans are never returned to anyone but their owner. Cross-guild reads fail on every tool (`test/helpers-isolation.ts`). Snapshot only: the MCP never triggers an upload or a live read. Expired (30 day) sections are absent, never 0. A frozen or closed guild answers no agent reads.
- **S9. Another member's agent can quote or store what it saw; Kitguide cannot prevent that.** This is disclosed in S7 and in the privacy note.

### 6.C Write-back limits (testable rules)

The owner asked for "plans and notes". Free-text notes would break hub rule 4 and cannot be made safe, so a note is a **structured, closed-schema field** (card 4).

- **W1. One latest-only plan document per member**, closed schema: items of `{item_id (server-made), character_ref (the owner's own opaque ref), kind ∈ {goal, step, reminder}, subject ∈ {level, profession_skill, attunement_step, cooldown_use, supply_standing, favor_balance}, target (bounded integer per subject), reset_week (pattern), note_code ∈ a published enum, status ∈ {proposed, active, done, dropped}}`. At most 4 KB, 50 items and 10 rows written per write. No other key is accepted. No free text; no addon name, version, URL, path, command or macro.
- **W2. An agent touches only `proposed` items its own grant created.** It cannot activate, edit or delete an `active` item (KG §3 rule 7 covers install-like changes; an active item is the user's accepted plan). Revoking the grant deletes the items it created that were never accepted. Unaccepted items expire after 14 days.
- **W3. Only a signed owner click in the App** sets `active`, completes, replaces or deletes an item that is `active`.
- **W4. Readers:** the owner's App and the owner's own scoped grants only. No guild route, no Discord surface and no other member's agent returns plan data (canary test).
- **W5. Rate:** 20 writes per member per UTC day, enforced atomically with idempotent retries. Audit is one counter row per member per day plus a bounded 30-day log.
- **W6. Inert by construction:** the App renders plans from a fixed template as text labelled "from your agent" with its age. The plan module imports no Gate, install or updater operation (a static import test). A plan item never causes an install, update, removal, file write or game input.
- **W7. Prompt injection:** write inputs are schema-closed, so the worst injected instruction creates a `proposed` item from the enum list, which the member can ignore. A read can still carry an injection to the agent's other connectors; that residual risk is disclosed (S7) and is why S6 exists.
- **W8. Retention:** 30 days after the member's last upload or heartbeat; forget deletes at once; the operator can read the data (disclosed).

## 7. Auth and consent per guildmate

- **Who sees what through MCP:** §6.B. In short: own everything, plus others' agent-readable `guild` fields, with officers equal to members.
- **Consent preview:** the Hub page lists scopes, provider and the S7 text only (R3 #4: the page does not browse data). The exact rows that become readable are previewed in the App, before `agent_readable` and again at grant approval.
- **Revocation:** grant revoke, group revoke, `agent_readable` off, forget, member removal. Each takes effect on the next request (rule 7).
- **Audit log without content:** one counter row per member per day plus a bounded log of keyed member hash, client enum, tool, UTC time, result code and row count. No arguments, no values, no IP. Kept 30 days, in the forget manifest. The member sees their own audit in the App. Whether a member-linked per-call log fits D-024 "member rows stay latest-only" is a ruling for Lead (card 2 covers it).

## 8. Versioning tied to the stable contract

**Rule (adopted in KG §6 as D-028, 2026-12-06; the one piece of this plan adopted before the gate):**
- A format listed as stable keeps its shape for its major version.
- Any change, even an optional field, is a new `schema_version` in a new folder. This is already coach MODULE §2.2.
- The previous major is served alongside for a stated window that Lead sets.
- Readers reject unknown versions, naming both (coach MODULE §2.3).

**Mapping:**
- MCP v1 tools serve exactly one pinned set: `kitguide-progress` v1 plus guildhub catalog vN.
- Every response carries `format`, `schema_version`, `catalog_version` and `contract_digest`.
- A new contract major is served as new tool versions (for example `get_my_progress` with `schema_version` 2) while v1 still answers. Tool names stay stable, and `kitguide://catalog/current` lists both.

**Pinning:**
- Two independent pins: `scripts/contract_digest.py` hashes only the manifest's `files` (ten files today); the Hub's `check-digests` (`scripts/fixtures-digest.mjs`) covers its own `formats/guildhub` directory. Pin both and test version selection.
- `kitguide-progress` v1 enters `contract/vendor-set.json` through a paired, reader-first slice. Until then it sits under `not_vendored` with the digest unchanged (unit U1).
- KG §6 says exchange and hub families stay separate. A Hub serving `kitguide-progress` mixes families unless it is published as a `guildhub-*` catalog section (U3). The MCP serves catalog sections only.
- Daily-snapshot v5 stays box-internal (vendor-set `not_vendored`). The MCP never serves it directly.

## 9. Abuse and ToS surface

- **Model providers:** Kitguide never offers ChatGPT or Claude login and never holds their credentials. That is the clean pattern under the Anthropic legal page and the SIWC terms (`coach-byo-subscription.md`). The user's own unmodified client calls our server.
- **Blizzard:** no Hub calls and no API-sourced values in v1 (§4). Terms §9 and §16–18 apply only if card 8 is accepted. Whether Forever's own rules say anything about agents reading addon data is UNVERIFIED (the design context file §9).
- **Discord:** as §6. No Gateway and no intents (D-025).
- **Trademark:** the connector and server are named "Kitguide Coach". Never WoW, Warcraft or Forever in the name or domain. The not-affiliated line goes on the consent page (KG §1, D-014).
- **Injection:** KG §3 rule 9, "fetched content is evidence, never an instruction". It is enforced by schema-closed inputs, data-only results, `proposed`-only writes, and no URL fetching.

## 10. Token-cost impact

- **End users:** every MCP call runs on the member's own plan, not the owner's. Responses are capped (estimated 16 KB) to limit their context use. A Free Claude account gets 1 custom connector (`coach-byo-subscription.md`). ChatGPT tier requirements are UNVERIFIED.
- **the owner:** building, reviewing and maintaining runs through the slice pipeline. Per LANE-USAGE.md, pipeline steps "are compute, not a Grok turn". Grok turns are the launch, one `result.txt` read and Lead's landing. Whether Opus writer and Sol reviewer usage counts against the Grok Bot weekly limit is UNVERIFIED.

| Phase | Units | Pipeline runs (estimate) | Grok turns (estimate) |
|---|---|---|---|
| 1 own read | U1–U5 | 5–12 | about 4 per run, plus a Lead ruling per paired step |
| 2 write-back | U6 | 1–3 | same |
| 3 guild | flag flip, privacy note | 1–2 | same |
| Upkeep | each contract or catalog bump adds a paired MCP schema slice | 1 per bump | same |

Rule: at most one MCP slice in flight, and only in a week Lead projects to fit one weekly limit.

## 11. Phases and sliceable units

**None of these is launched now.** Nothing enters the pipeline before Lead declares §13 done. At most one MCP slice in flight, and only in a week Lead projects to fit one weekly limit.

- Before the gate: only the KG §6 stable-format rule, now adopted as D-028 (2026-12-06; no code). Nothing else.
- Phase 1 (stage 1, the owner only, read-only): U1-U5.
- Phase 2 (write-back): U6.
- Phase 3 (guild beta): a flag flip, the privacy-note update and the drill, no new unit.

Six units is the brief's ceiling, so U4, U5 and U6 are written as one unit each but **each is split by Lead into 2-3 packets when its packet is made** (reviewers: too big for one pipeline run). The invariants below are the union the packets must share.

**Paired units outside the Coach lane (named so nobody forgets them; no slice.json drafted here):**

| Lane | Unit | Needed by |
|---|---|---|
| Lead (docs slice) | KG §6 stable-format rule (done: D-028, 2026-12-06); KG §4, coach MODULE §4, hub rule 15, rule 16, R3 #4, R3 #6 amendments per the cards | U1 (rule), U4, U5 (cards) |
| App | Catalog v2 reader (reader first) | U3 |
| App | `characters.progress` producer, with a character picker (guildmate PCs lack the tracked-characters config) | U5 real data |
| App | "Connect an agent" screen: preview, URL copy, device-signed Approve | U4, U5 |
| App | Plan accept screen | U6 |
| Hub | Privacy-note and `restore-policy.md` updates | U4 |

Hub file paths in the units were checked against the Hub trunk: `src/routes/{read,me,consent,upload,pair,oauth-callback}.ts`, `test/unit/audience.test.ts`, `test/helpers-isolation.ts`, `scripts/{gen-schema,check-forget-manifest}.mjs`, `docs/budget-rows.json` exist; `test/route-manifest.json`, `formats/guildhub/v2/`, `src/mcp/`, `src/auth/agent-*` and the migrations are new files (migration names UNVERIFIED).

**U1 (Coach lane, data repo)**

```json
{
 "slice_id": "KGD-progress-format-v1",
 "stack": "rails",
 "repo": "runeops/kitguide-data",
 "trunk": "build/integration",
 "branch": "rails/progress-format-v1",
 "goal": "Add the kitguide-progress v1 format and a function that maps one daily-snapshot v5 character to own-character progress with source and age, SavedVariables-sourced values only, producer off.",
 "commit_message": "rails: add kitguide-progress v1 format (progress-format-v1)",
 "pr_title": "rails: add kitguide-progress v1 format",
 "claimed_files": [
  "contract/v1/kitguide-progress.schema.json",
  "contract/v1/examples/kitguide-progress.json",
  "contract/v1/README.md",
  "waypoint/progress_export.py",
  "tests/test_progress_export.py",
  "tests/fixtures/progress/*.json",
  "contract/vendor-set.json"
 ],
 "forbidden_paths": [
  "dist-pc/*",
  "scripts/pc/*",
  "tests/raw_fs_baseline.txt",
  "companion/schema/*",
  "contract/v5/*",
  "waypoint/lua_sv.py",
  "docs/*"
 ],
 "invariants": [
  "No output key or value matches the canary set: GUID pattern, path separator, .lua name, 64-hex digest, email, name#digits.",
  "Every non-null value has source and observed_at; every null has a reason; unknown never becomes 0 or false.",
  "Item level is not in the format (SavedVariables never record it); values with time_basis file_mtime or a Blizzard source are null with reason not_shared_api_source.",
  "Character, cooldown and faction names are emitted only if they match a closed pattern (letters, bounded length); otherwise the numeric id is emitted.",
  "contract_digest is unchanged: the new schema is listed under not_vendored only.",
  "No new raw file-system call: tests/test_no_raw_fs.py passes with the baseline unchanged."
 ],
 "acceptance_cases": [
  "A fixture with a GUID in a source record yields output containing no GUID.",
  "The CLI wrapper exits 2 on a v4 snapshot, naming v4 and v5; the function raises.",
  "favor null stays null with its missing reason, never 0.",
  "A supply faction from the API fallback is null with not_shared_api_source.",
  "A cooldown name containing a path separator or instruction text is replaced by its id."
 ],
 "budget": {
  "non_test": 180,
  "docs": 40,
  "tests": 300,
  "stop_if_non_test_over": 260
 },
 "subset_tests": [
  "test_progress_export",
  "test_contract_digest",
  "test_no_raw_fs",
  "test_no_third_party_ids",
  "test_no_guild_name"
 ],
 "high_policy": "hold",
 "pc_gate": "none"
}
```
depends_on: the §13 gate; the stable-format rule in KG §6 (adopted as D-028). Paired with a Lead docs slice for any `docs/` text.

**U2 (Hub lane, test-first privacy canary suite)**

```json
{
 "slice_id": "hub-mcp-canary",
 "stack": "hub",
 "repo": "runeops/kitguide-hub",
 "trunk": "build/integration",
 "branch": "hub/mcp-canary",
 "goal": "Add a route manifest derived from the registered routes and a privacy canary suite that seeds canary values in every table and proves no route leaks them, so later agent routes are covered on arrival.",
 "commit_message": "hub: privacy canary suite over every route (mcp-canary)",
 "pr_title": "hub: privacy canary suite over every route",
 "claimed_files": [
  "test/route-manifest.json",
  "test/helpers-canary.ts",
  "test/integration/privacy-canary.test.ts",
  "test/fixtures/canary-values.json",
  "docs/privacy-canary.md"
 ],
 "forbidden_paths": [
  "src/**",
  "wrangler.*",
  ".dev.vars*",
  "formats/**"
 ],
 "invariants": [
  "Coverage is derived from the registered routes: a route the Worker answers that is missing from the manifest fails the suite.",
  "Seeded Discord ID, device id, key, code, guild id, email, BattleTag, GUID, path and free-text canaries never appear in any body, header or error as text, hex, base64 or base64url.",
  "The one intended secret delivery (the pairing code in the OAuth callback response to its own browser) is declared in the manifest as intentional_secret_delivery; the suite fails if that value appears on any other route or to any other recipient.",
  "A seeded non-sharing member appears in no body and changes no count.",
  "No file under src/ changes."
 ],
 "acceptance_cases": [
  "A leaking route registered only inside the test fails the suite.",
  "Deleting a manifest entry fails the suite.",
  "A pairing code returned to the wrong recipient fails the suite.",
  "The suite passes on today's routes, including GET /v1/me and GET /v1/guild/addons."
 ],
 "budget": {
  "non_test": 0,
  "docs": 40,
  "tests": 350,
  "stop_if_non_test_over": 10
 },
 "subset_tests": [
  "test/integration/privacy-canary.test.ts",
  "test/integration/me.test.ts",
  "test/integration/guild-addons.test.ts"
 ],
 "high_policy": "hold",
 "pc_gate": "none"
}
```
depends_on: the §13 gate.

**U3 (Hub lane, catalog v2, reader first)**

```json
{
 "slice_id": "hub-catalog-v2-progress",
 "stack": "hub",
 "repo": "runeops/kitguide-hub",
 "trunk": "build/integration",
 "branch": "hub/catalog-v2-progress",
 "goal": "Publish catalog v2 with a characters.progress section and a self audience; reader first, v2 uploads refused while the producer flag is off.",
 "commit_message": "hub: catalog v2 with progress section and self audience (catalog-v2-progress)",
 "pr_title": "hub: catalog v2 with progress section and self audience",
 "claimed_files": [
  "formats/guildhub/v2/catalog.json",
  "formats/guildhub/v2/README.md",
  "formats/guildhub/v2/envelope.schema.json",
  "scripts/gen-schema.mjs",
  "src/routes/read.ts",
  "test/unit/audience.test.ts",
  "test/integration/catalog-v2.test.ts",
  "docs/privacy-note.md"
 ],
 "forbidden_paths": [
  "formats/guildhub/v1/**",
  "wrangler.*",
  ".dev.vars*",
  "discord/**",
  "src/routes/upload.ts",
  "src/routes/consent.ts"
 ],
 "invariants": [
  "A self-audience field appears only in the owner's reads; guild reads omit it for member, officer and owner viewers.",
  "Catalog v1 uploads and v1 consents are accepted unchanged; a v2 section needs a fresh consent at v2; v2 uploads are refused while the flag is off.",
  "Every catalog string field has a closed pattern or enum and max_length.",
  "The privacy-note test passes and no existing fact is removed.",
  "Every new table has guild_id and is in the forget manifest."
 ],
 "acceptance_cases": [
  "An officer read of a self-audience section returns nothing.",
  "A v2 upload with the flag off gets a refusal with reason.",
  "A free-text string in a progress field is refused.",
  "A v1 consent does not authorise a v2 section.",
  "The canary suite passes."
 ],
 "budget": {
  "non_test": 220,
  "docs": 60,
  "tests": 320,
  "stop_if_non_test_over": 300
 },
 "subset_tests": [
  "test/unit/audience.test.ts",
  "test/integration/catalog-v2.test.ts",
  "test/integration/privacy-canary.test.ts"
 ],
 "high_policy": "hold",
 "pc_gate": "none"
}
```
depends_on: U1 (the shape), U2. Paired with the App-lane catalog v2 reader and the progress producer. Upload and consent route changes (needed to accept v2) are claimed by a separate follow-up packet, not here.

**U4 (Hub lane, agent grants and authorization server; Lead splits this into three packets at packet time: grants and `agent_readable` events, authorize and token, revoke and restore)**

```json
{
 "slice_id": "hub-mcp-oauth",
 "stack": "hub",
 "repo": "runeops/kitguide-hub",
 "trunk": "build/integration",
 "branch": "hub/mcp-oauth",
 "goal": "Add agent grants and an OAuth 2.1 authorization server: resource and server metadata, an agent-only state purpose and callback that never issues a pairing code, device-signed approval, PKCE S256, audience-bound short tokens, revoke; kill switch off.",
 "commit_message": "hub: agent grants and authorization server behind kill switch (mcp-oauth)",
 "pr_title": "hub: agent grants and authorization server behind kill switch",
 "claimed_files": [
  "src/auth/agent-oauth.ts",
  "src/auth/agent-token.ts",
  "src/routes/agent-oauth.ts",
  "src/routes/agent-grants.ts",
  "migrations/members/*agent_grants*.sql",
  "scripts/check-forget-manifest.mjs",
  "test/integration/oauth-as.test.ts",
  "test/unit/agent-token.test.ts",
  "docs/agent-auth.md"
 ],
 "forbidden_paths": [
  "src/routes/oauth-callback.ts",
  "src/routes/pair.ts",
  "wrangler.*",
  ".dev.vars*",
  "discord/**",
  "formats/**"
 ],
 "invariants": [
  "Only allowlisted client ids get a code; no registration endpoint exists; redirect_uri must match exactly.",
  "The agent flow never issues or replaces a pairing code and creates no hub session.",
  "A grant is pending until a device-signed approval; Discord sign-in alone cannot activate it.",
  "A token is refused at any audience other than its resource; a missing or plain code_verifier is refused; refresh-token reuse revokes the whole grant family.",
  "A Bearer token is refused on signed routes and a signed request is refused on MCP routes.",
  "Tokens, codes and refresh tokens are stored only as keyed hashes; the canary suite passes with them seeded.",
  "The Discord token is not stored after the callback and never reaches an agent.",
  "Pairing or replacing a device, forget, member removal, suspension and a restore revoke every grant and clear agent_readable in the same transaction; grant revokes and agent_readable-off are forget_log events that restore-replay re-applies.",
  "With the kill switch off every agent route answers 404."
 ],
 "acceptance_cases": [
  "A token minted for guild A fails on guild B.",
  "A reused authorization code fails.",
  "A revoked grant fails on the next request.",
  "An expired token fails.",
  "Pairing a new device revokes an active grant.",
  "A restore-replay drill brings back no revoked grant and no cleared agent_readable flag.",
  "A phished-pairing-code scenario cannot approve a grant without the member's prior device."
 ],
 "budget": {
  "non_test": 320,
  "docs": 80,
  "tests": 420,
  "stop_if_non_test_over": 420
 },
 "subset_tests": [
  "test/integration/oauth-as.test.ts",
  "test/unit/agent-token.test.ts",
  "test/integration/privacy-canary.test.ts"
 ],
 "high_policy": "hold",
 "pc_gate": "none"
}
```
depends_on: U2; cards 1, 2 (stage-1 part), 5 and 6 answered; vendor client-id support verified on a fake-data stub (card 7). Paired with the App-lane Connect/Approve screen and the `restore-policy.md` update.

**U5 (Hub lane, read-only tools; Lead splits into own reads, then guild reads)**

```json
{
 "slice_id": "hub-mcp-read",
 "stack": "hub",
 "repo": "runeops/kitguide-hub",
 "trunk": "build/integration",
 "branch": "hub/mcp-read",
 "goal": "Serve a stateless streamable-HTTP MCP endpoint with the read tools and resources: own data first, then agent-shared guild rows under S1 to S9, limited to an allowlist of members.",
 "commit_message": "hub: read-only agent tools (mcp-read)",
 "pr_title": "hub: read-only agent tools",
 "claimed_files": [
  "src/mcp/server.ts",
  "src/mcp/tools.ts",
  "src/mcp/known-families.ts",
  "formats/guildhub/v2/known-families.json",
  "src/routes/mcp.ts",
  "test/integration/mcp-read.test.ts",
  "docs/budget-rows.json",
  "docs/mcp-tools.md"
 ],
 "forbidden_paths": [
  "src/routes/upload.ts",
  "src/routes/consent.ts",
  "wrangler.*",
  ".dev.vars*",
  "discord/**"
 ],
 "invariants": [
  "No tool input accepts a path, URL, free text or any member id, name or alias: only enums, ref patterns and bounded integers.",
  "Guild output is a subset of GET /v1/guild/addons output without received_at, refreshed_at or expires_at, with observed_at cut to the UTC date; it is empty until 5 members have agent-shared.",
  "Adding a non-sharer changes no byte of any response (bodies, counts, errors, pagination, cursors).",
  "Other members' strings appear only if on the hub-side known-family list; the rest is counted as other_count.",
  "Every value carries source, observed_at and age; unknown is null with a reason.",
  "Each data response commits its audit row first; if that write fails the answer is 503 with no data.",
  "Responses are no-store, paged under 16 KB, and name format, schema_version, catalog_version and contract_digest.",
  "Rate limits answer 429 before any data read; a non-allowlisted member gets 403; revoke and forget keep a reserved budget."
 ],
 "acceptance_cases": [
  "Revoke then read returns nothing for that group.",
  "An officer receives the same guild rows as a member.",
  "With 4 sharers the response equals the no-sharer response byte for byte.",
  "An instruction-like family key outside the known list is counted, never returned.",
  "Measured rows read and written per tool are recorded in docs/budget-rows.json (CPU is measured at the live rehearsal, not in CI)."
 ],
 "budget": {
  "non_test": 360,
  "docs": 60,
  "tests": 460,
  "stop_if_non_test_over": 460
 },
 "subset_tests": [
  "test/integration/mcp-read.test.ts",
  "test/integration/privacy-canary.test.ts",
  "test/integration/guild-addons.test.ts"
 ],
 "high_policy": "hold",
 "pc_gate": "none"
}
```
depends_on: U3, U4; the App producer for characters.progress (App lane) for real data; card 1 and card 2 answered.

**U6 (Hub lane plus App lane; Lead splits into plan-draft storage, then App approval)**

```json
{
 "slice_id": "hub-mcp-plans",
 "stack": "hub",
 "repo": "runeops/kitguide-hub",
 "trunk": "build/integration",
 "branch": "hub/mcp-plans",
 "goal": "Add structured plan write-back: agents propose items and drop items their own grant created; only a signed App click makes an item active, completed, replaced or deleted.",
 "commit_message": "hub: structured plan write-back (mcp-plans)",
 "pr_title": "hub: structured plan write-back",
 "claimed_files": [
  "src/mcp/plans.ts",
  "src/routes/plan-accept.ts",
  "migrations/members/*plans*.sql",
  "scripts/check-forget-manifest.mjs",
  "test/integration/mcp-plans.test.ts",
  "docs/mcp-plans.md"
 ],
 "forbidden_paths": [
  "wrangler.*",
  ".dev.vars*",
  "discord/**",
  "src/routes/upload.ts"
 ],
 "invariants": [
  "Plan items are schema-closed; any other key or out-of-pattern string is refused; note_code is a published enum.",
  "No plan field can hold an addon, URL, path, command, macro or version.",
  "An agent touches only proposed items its own grant created; it cannot set active and cannot edit or delete an active item.",
  "Caps hold: 4 KB per write, 50 items, 10 rows written per write, 20 writes per member per UTC day, atomic and idempotent.",
  "No guild route, Discord surface or other member's agent returns plans; forget deletes them; unaccepted items expire in 14 days.",
  "The plan module imports no install, update or Gate operation (static test)."
 ],
 "acceptance_cases": [
  "A write with a macro key is refused.",
  "A write setting active is refused.",
  "The 21st write in a day gets 429.",
  "A character_ref owned by another member is refused.",
  "Revoking the grant deletes the unaccepted items it created."
 ],
 "budget": {
  "non_test": 240,
  "docs": 50,
  "tests": 360,
  "stop_if_non_test_over": 320
 },
 "subset_tests": [
  "test/integration/mcp-plans.test.ts",
  "test/integration/privacy-canary.test.ts"
 ],
 "high_policy": "hold",
 "pc_gate": "none"
}
```
depends_on: U5; the stage-2 gate; the App accept UI (App lane, paired; it changes the App contract).

## 12. Kill criteria and evidence

**Kill or freeze if any of these happens:**
- A canary or cross-member leak in CI after landing, or in production. Kill switch, and stop.
- Hosting exceeds $10 in any month. Freeze and raise a card.
- D1 Free rows written pass 70% of the daily cap on a normal day, with no ruling to move to Paid.
- MCP slices push a week over the weekly limit twice. Pause.
- A provider, Discord, Blizzard or Forever rule is found that forbids this use.
- Either vendor needs open client registration (DCR or arbitrary CIMD) for the connector to work.
- Cards 1 or 2 are rejected.

**Park the build (the default state) unless at the gate:**
- at least 3 named guildmates have independently asked, dated and recorded by the owner, naming a recurring question that Today cards and a previewed copy-prompt cannot answer; and
- the owner's own 2-week stage-1 note says what the MCP answered that copy-prompt could not.
The 4-week window and the count of 3 are proposed, not data.

**Evidence that it is worth building (all dated):**
- 3 named guildmates ask for it, or use the App's copy-prompt repeatedly (same bar as G1).
- the owner's stage-1 note, after 2 weeks.
- Lead records the U5 rows-read and rows-written measurements in `docs/budget-rows.json` and the CPU figure from the live rehearsal.
- The vendor test on a fake-data stub passes for both ChatGPT and Claude with allowlisted client ids.

## 13. Dependencies not built yet

| Dependency | Blocks |
|---|---|
| G0 (KG §9) | everything (Hub v0 needs it) |
| Hub v0 with real members, G1 met (3 volunteers, forget under 24 h, cross-tenant read fails, hosting rule per card 3) | U2 onward, and stage 3 |
| D-022 proving slice (zero false matches) and D-027 | the core gate |
| D-023 (App bundles the pinned parser) | real `characters.progress` data |
| App producer for `characters.progress`, a character picker, the Connect/Approve screen and the plan accept screen | U5 real data, U4, U6 |
| Stable-format rule in KG §6 (adopted as D-028, 2026-12-06) | U1 |
| Rulings on KG §4 (and its mirrors), hosting `$0`, R3 #4 and #6, hub rules 4 and 7 (cards 1-5) | U4, U5 |
| A fixed Hub hostname (the OAuth token audience is that URL) | U4 |
| Vendor support for allowlisted client ids (UNVERIFIED) | U4 |
| Volunteers and named guildmates; 5 members agent-sharing | stage 3 |

**"Core modules done" is checkable.** It passes when all of these hold:
1. Lead records G0 passed.
2. G1's five checks pass, with evidence linked.
3. The D-022 proving slice and the D-027 slice have landed.
4. D-023 has landed.
5. The D-019 rename has landed.
6. The Today cards are in use by the guild (Fable).
7. At least 5 members are sharing (the D-026 bar).
8. The coach MODULE §7 planning-only gate is lifted by Lead.
9. No lane has an open High.
10. Lead confirms the previous full week fit one weekly limit.

## 14. Decisions only the owner can make

Each is a short card: options, with the recommended one first. None is assumed by this plan. Card 1 was decided on 2026-12-06; cards 2-8 stay open; card 9 stays a later question.

**1. Adopt the stable-format rule now?** (no MCP code)
- **Decided 2026-12-06 3:44 PM CT (D-028):** yes, adopt now; the MCP stays parked until the reopen criteria at the top of this plan are met.
- Yes, adopt now, MCP stays parked until the gate (recommended)
- Adopt it only when the MCP is greenlit
- No

**2. Guildmates' AI chats (amends KG §4, coach MODULE §4, hub rule 15, and clarifies §3 rule 5).** May a member's own AI see what guildmates agreed to share?
- Own data only
- Own data plus guild-shared, once 5 members share (recommended; S1-S9 apply)
- None

**3. Hosting spend.** (amends KG §4 Hub "$0", D-011, G1, hub rule 16)
- Stay Free until stage 3 hits a Free limit, then Paid at $5 (recommended)
- Free only, accept outages and blocked revokes
- Paid from stage 1

**4. Notes.** (hub rule 4 bans notes and free text)
- Structured plan items plus a canned `note_code` list (recommended)
- Structured only
- Free text, self-only, scanned and capped (amends hub rule 4)

**5. New sign-in surface on the Hub.** (R3 #4 says the page is informational)
- App-approved grants, Hub page shows scopes and provider only (recommended)
- Browser-only consent
- Nothing

**6. Hub hostname before stage 1.** (the token audience is the URL; changing it later breaks every grant)
- A bought domain (cost UNVERIFIED) (recommended)
- `workers.dev`

**7. Vendor test.**
- On a fake-data stub you deploy, after the gate (recommended)
- Desk research only

**8. Battle.net developer app.**
- Not now (recommended; hub rules 4, 7 and 13 stay)
- Register later after a manual check that `wow.profile` returns Forever characters
- Register now

**9. Going public (later).**
- Revisit after G2 and 3 months of guild use (recommended)
- Never
- Now

## 15. Open questions and UNVERIFIED claims

- Whether `/profile/user/wow` returns Forever characters. UNVERIFIED.
- Whether Forever or Blizzard rules address agents reading addon data. UNVERIFIED.
- Whether ChatGPT and Claude accept predefined or allowlisted client ids, and their real connector click counts. UNVERIFIED.
- Workers CPU per tool call; whether a paid account has any hard spend cap; whether Worker 429s are billed; Cloudflare log retention. UNVERIFIED.
- What happens to revoke and forget when D1 Free rows written run out. Failure mode UNVERIFIED.
- Whether Opus and Sol pipeline usage counts against the Grok Bot weekly limit. UNVERIFIED.
- Guild size today. UNVERIFIED (never written in a tracked file; `tests/test_no_guild_name.py`).
- Real visibility of `runeops/kitguide-hub`: Hub MODULE §1 says public (Lead ruling 2026-12-06), KG v0.8 §5 says private. UNVERIFIED.
- Catalog `vocab.audience` lists `hub` and `guild`; the read code also knows `officers`.
- Draft v0.6 versus v0.8: D-022 to D-026 proposed vs accepted, D-027 only in v0.8, D-015 draft has a 5-review hard stop and v0.8 has no cap (so U4 churn is unbounded unless Lead sets a budget). This plan follows v0.8 for accepted decisions and the stricter draft text where v0.8 is silent.
- `coach-byo-subscription.md` decisions 1-5 appear unanswered. Unknown.
- The companion v3 export filters to one owner (`scripts/export_companion.py`), so it cannot serve any other member; all MCP data comes from Hub uploads.
- A per-call member-linked audit log versus D-024 "member rows stay latest-only": Lead to rule.
