# KITGUIDE appendix

Supporting detail for [docs/KITGUIDE.md](../KITGUIDE.md) (v0.9). This file does not override KITGUIDE. Decisions, hard rules, open items and rulings in KITGUIDE remain binding. Moved here only to keep the reference short.

## A. Purpose detail

**The core (today's Addonwell, the product's center of gravity):**
- **Review before change.** Exact installed and proposed versions, publisher notes and release links before anything moves; Update Selected, Update All, and **Update All & Play** (launch through Battle.net after updates succeed, each result reported separately).
- **Publisher-true sources.** GitHub and CurseForge releases; browser-assisted or checksum-verified manual import when a publisher requires it.
- **Safety net.** Undo a completed change, recovery from interrupted file changes with dated receipts, offline change history, storage checks. Game settings are kept.
- **Switching without loss.** Discover and adopt existing addons without rewriting files or erasing other managers' records.
- **Collection recipes.** Share an exact addon set (publisher identities and versions, never files, settings or character data); recipients preview and choose.
- **Feature plan.** Which addons lead or support each job, with reviewed proposals and optional AI release briefs. Everything works with AI off.

**The data layer (what makes every feature work):** extraction from addon SavedVariables and the Blizzard API is the shared engine. It feeds the addon manager (which addons are actually used and earning their place), the coach, the news and the guild. Its trustworthiness (one parser, source and age on every value, unknown never shown as 0) is a product feature, not plumbing.

**What builds on the core and the data (each must make them more useful, not compete with them):**
1. **Integrate**: surface what the data already knows, per character and per addon.
2. **Coach**: the next useful step per character (Today screen), plus Forever news tied to the exact addon updates and characters it affects.
3. **Guild**: grows out of recipes. **Guild core set** (the owner, 2026-12-02): each guild has one small, versioned core recipe of addons that every member runs, so data extraction is consistent and members' data lines up (same addons, same SavedVariables shapes, same versions). Everything outside the core is optional and up to each player. The core stays as small as the data actually needs, with each addon earning its place by the data it provides, and it is pinned to versions the parser supports. Members see when they drift from it and can match it in one click (never auto-installed). Changing the core is a guild decision with a preview of what changes. A guild shares a raid-ready recipe, and members match it in one click; a consented, opt-in hub adds who-crafts-what and attunement progress later, piloted with a few active members first.

**Planned innovations (the owner picked all six, 2026-12-02 12:13 AM CT; build order: core-strengthening first, guild ones after 5+ members use Kitguide):**
- *Core first:* (a) **Patch-impact preview**: on a Forever patch, show which installed addons are likely to break, which updates fix them, and which characters are affected. (b) **Self-checking data**: flag when a core addon's saved data goes stale or changes shape after an update, instead of showing stale numbers. (c) **Known-good versions**: a guild core recipe can pin back to the last version that worked for everyone. (d) **Addon usage insight**: use saved data to show which installed addons are actually used, and suggest trimming.
- *Guild, after adoption:* (e) **Raid-ready check**: one green/red line per member (core set matched, attunement, consumables, role gear gaps) with a raid-lead roll-up. (f) **Guild crafting gaps + weekly recap**: who can craft what, who's closest to filling a gap, and a short opt-in weekly digest. (g) Coverage / "N of M" later (D-026). (h) **Discord from the start (D-025, Accepted 2026-12-02):** a live guild board, linked roles and opt-in DMs, built after the first proving slice and bound by the D-025 guardrails. The bot lives in `runeops/kitguide-hub` under `discord/`, not in its own repo. (i) **Guild addon version check (D-027, Accepted 2026-12-02 1:27 AM CT):** the slice immediately after the first proving slice. In game, `/kit versions <addon>` shows online guildmates' versions only (hidden guild messages; the addon has no network). The App does not show those live messages; it shows last App-sync / Hub rows for offline and not-in-session members, each with sync age.
All are read-only, advice-only, and never install or change anything without the user's click.

Audience, public line and the guild-core-set ruling stay in KITGUIDE §1.

## B. Architecture and look

Architecture part table (shape proposed by guild-hub merge 2026-11-30, not yet locked as a whole):

| Part | Kind | Owns | Status |
|---|---|---|---|
| Manager (Kitguide App) | Area | Library, receipts, recipes and packs, updates, undo, recovery | Shipping as a private preview |
| Readers | Rail | Typed facts with source, age and a kill switch. First reader: addon TOC inventory | Proposed |
| Gate | Rail | The only code allowed to open a network socket. Checks consent, host allowlist and signed config | Proposed (re-scopes AW-37) |
| Logbook | Rail | Local event ring, previewed reports, receipts | Proposed |
| Guild tab | Area | Addon matrix, packs, Match this list | Decided as first guild feature (2026-11-30) |
| Today | Area | Coach cards, patch matcher, weekly items, planner card | Proposed |
| News | Area | Signed static JSON feed built on the box | Proposed |

Shared look (rechecked 2026-12-01): keep the handwritten dark-gold CSS. Do not rewrite the desktop app in Tailwind or shadcn, and do not build a hub web page (D-029). Beautiful UI is a pattern reference only: copy and restyle to our tokens. Libraries are added only when needed, each as its own slice. App-only library detail (Base UI, Sonner, NumberFlow, TanStack, Recharts, the skip list) lives in the app MODULE.md, stubbed at `module-app.stub.md`.

## C. Process and churn

The binding D-015 rule is the short form in KITGUIDE §8, including the 2026-12-03 and 2026-12-04 amendments (Fable splits or re-plans at a 3rd Request changes; Lead decides review Highs, fixed before landing). `scripts/slice_guard.py` (aligned in KG-02d, landed 2026-12-02) still encodes the 2026-12-02 rail: it emits non-blocking warnings at 5 Request changes or 90 minutes, requires Fable and Astra evidence at the 3rd Request changes, and does not hard-stop on count or time alone. Recurring-finding enforcement is a follow-up (structured `record.json` entries, not review markdown). KITGUIDE §8 / D-015 is the binding rule; the script is the rail and may lag the later amendments.

## D. Decision narratives

Verbatim locked-decision section from KITGUIDE v0.7 (as of `18a6f02`, before this trim). If this wording and the v0.9 short forms in KITGUIDE §8 seem to disagree, the v0.9 short form is the current reference and this section is the preserved prior wording; change a decision only via ADR.

D-028 to D-036 (Accepted 2026-12-06 to 2026-12-11) and candidate D-037 are recorded only in the live KITGUIDE §8 table; they postdate this snapshot. D-015 was further amended 2026-12-03 12:41 PM CT and 2026-12-04 2:39 AM CT, and `runeops/kitguide-hub` is now public (Lead ruling 2026-12-06). The live short forms in KITGUIDE §8 are the current reference; the table below is preserved prior wording.

## 8. Locked decisions (dated; change only via ADR)

| ID | Date | Decision |
|---|---|---|
| D-001 | 2026-11-23 | The data layer and the app exchange files, not a live API. Installs stay the user's click. See D-023 |
| D-002 | 2026-11-23 to 11-25 | Stack: Tauri 2 thin Rust host + TS/Vite/React UI + frozen Python engine. All-Rust rejected |
| D-003 | 2026-11-25 | The app's source of truth is GitHub `runeops/kitguide-app` (formerly `runeops/PRIVATE-Addonwell`), branch `build/windows-first`. GitHub Free; main is PRs-only by convention |
| D-004 | 2026-11-26 | Opus 5.5 high writes, gpt-6-sol high reviews the exact SHA, Windows PC tests on that SHA for app slices, push to that repo's integration branch (§3 rule 8) |
| D-005 | 2026-11-26 | Up to 2 parallel disjoint slices; serial landing |
| D-006 | 2026-11-26 | Repeat-twice tuning rule; never change prompt and gate in one pass |
| D-007 | 2026-11-26 | Pre-existing, sub-High review findings are deferred, not blocking |
| D-008 | 2026-11-27 | Single parser: the app never builds its own SavedVariables parser. See D-023 |
| D-009 | 2026-11-27 | CurseForge policy: narrow Downloads pickup with Zone.Identifier check; human-solved clearance may finish a batch; app stays personal until release planning; prefer GitHub Releases |
| D-010 | 2026-11-28 | Tests must pass on an unprivileged Windows account (junction fallback or skip; never assume case-sensitive names) |
| D-011 | 2026-11-30 | Guild hub on Cloudflare Workers + D1, gated on the forget-me test and the 7-day recovery disclosure |
| D-012 | 2026-11-30 | Hub starts only after a signed build self-updates on a clean PC and 3 volunteers are named. No date |
| D-013 | 2026-11-30 | First guild feature: addon matrix + Match this list, from addon files only |
| D-014 | 2026-12-01 | Brand: Kitguide, with "a companion for World of Warcraft: Forever®" plus the not-affiliated notice. Needs a USPTO search, a .app check and a CurseForge/Wago recheck before release |
| D-015 | 2026-12-01; amended 2026-12-02 1:49 AM CT | Churn (low-input rule): no cap on review passes. Low/Medium findings are fixed with a sibling audit and re-reviewed until Approve. Stop and ask the owner only for High or security findings, a hard-rule change, a release, or spend over budget. Lead decides product calls that follow approved decisions and reports them in the landing ping. Fable+Astra at the 3rd "Request changes". A finding recurring twice means split or re-plan the slice. Confirmed for the App lane on the owner's 1:56 AM CT card |
| D-016 | 2026-12-01 | Azure Trusted Signing ($9.99/mo) deferred. Installers stay Authenticode-unsigned, so SmartScreen will warn. Revisit when a volunteer is blocked by SmartScreen, or before public release |
| D-017 | 2026-12-01 | One-line chat ping at each slice stage, plus the existing records. A weekly summary does not replace the pings |
| D-018 | 2026-12-01 | Tauri updater key is held offline by the owner. He signs each release locally. CI builds unsigned artifacts and never holds the key |
| D-019 | 2026-12-01 | Rename everything at once (app text, code identifiers, repo, package and IDs) in one dedicated slice, after in-flight slices land and before an updater ships to volunteers |
| D-020 | 2026-12-01; amended 2026-12-02 1:53–1:56 AM CT | After rename and G0, three lanes (App, Hub, Coach/data) run in parallel, each with a bot under Kitguide Lead, its own worktree and branch, and the §7 workflow. Landing stays serial (rebase, fresh CI and review on the new SHA). Changes outside a lane's paths or to the contract are paired and sequential. Two landing collisions in one week: pause coach/data and raise a card. Phases 0–2 stay serial. The owner picked 3 lanes over the recommended 2. D-005 still governs until then. **Amended 2026-12-02:** at 1:55 AM CT the owner made Kitguide Lead the manager of the App, Hub and Coach lane bots (Lead rulings stand as his within hard rules; only merges to main and releases stay with the owner). The owner waived the rename/G0 start gate for App (1:53 AM CT) and Hub (1:56 AM CT card), so those lanes may start before rename and G0 land. At 2:02 AM CT the owner confirmed Lead speaks for him on all Kitguide work (within hard rules) and that Lead decides the open Hub choices and reports them in the landing ping. `runeops/kitguide-hub` exists (created 2026-12-02; re-created 2026-12-06; integration branch `build/integration`); Lead originally chose private; the repo is now public (Lead ruling 2026-12-06). G0 remains the signed-updater gate in §9. The original "bots are not created before G0" start gate is waived for App and Hub only |
| D-021 | 2026-12-01 | Doc hierarchy: this file is the whole-project reference and wins all conflicts. One MODULE.md per lane (~800 words, additive only) is written after G0 in the lane's folder. Planning copies live in `docs/lanes/` in this repo until then. Pointers tell each bot to read this file plus its own MODULE.md only. KITGUIDE or contract changes land as a docs slice under §3 rule 8 (auto-land on the integration branch; only merges to main and releases need the owner). MODULE.md edits go through the lane review |
| D-022 | 2026-12-02 | **Accepted 2026-12-02 1:14 AM CT.** A narrow in-game exporter and one self-only Hub interaction may confirm a published core revision ran in game. Relaxes §2 "no companion addon this quarter" only this far, except as widened by D-027. Not a guild-ops addon; no paste-code export; data leaves the game only as SavedVariables the App reads, or as name+version in D-027 |
| D-023 | 2026-12-02 | **Accepted 2026-12-02 1:14 AM CT.** The App bundles the exact same pinned kitguide-data parser build (SHA and digest) and runs it locally. Relaxes D-001 only for that local compute; no-live-API and click-to-install stand. Rewords D-008: one parser, never a second implementation |
| D-024 | 2026-12-02 | **Accepted 2026-12-02 1:14 AM CT.** The Hub may keep versioned core-recipe and pin history, plus short-lived pin evidence. Member rows stay latest-only. Relaxes latest-only for recipe history only |
| D-025 | 2026-12-02 | **Accepted 2026-12-02 1:14 AM CT (full Fable, decided 1:10 AM CT).** Discord ships the full set from the start: the same "next step" text on Today and in a caller-only `/kit`, a live guild board, linked roles, and opt-in DMs. The bot lives in `runeops/kitguide-hub` under `discord/`, not its own repo. **Privacy-rule change:** raw Discord IDs may be stored, superseding the keyed-hash-only rule. Relaxes §2's former bot and slash-command hold. Guardrails (accepted): IDs encrypted at rest; forget deletes them; DMs only after opt-in; minimum bot permissions; HTTP interactions only. Kitguide cannot recall copies already posted to Discord; disclose that. Linked roles' Manage Roles need is unverified (OPEN-8). Build order: H-12 lands caller-only `/kit` first; the proving slice then uses it; board, roles and DMs follow (H-13). Rule 5 and "no signup or loot bot" stand |
| D-026 | 2026-12-02 | **Accepted 2026-12-02 1:14 AM CT.** Coverage explanations and "N of M" counts come later, after 5+ members and the D-022 proving slice. Still never list non-sharers |
| D-027 | 2026-12-02 | **Accepted 2026-12-02 1:27 AM CT.** Guild addon version check. The Kitguide in-game addon reads installed addon versions (`GetAddOnMetadata`) and shares only name and version over hidden guild addon messages (`C_ChatInfo.SendAddonMessage`, GUILD channel), like DBM or WeakAuras version checks. In-game `/kit versions <addon>` shows online guildmates' versions and who is behind (hidden guild messages only; the addon has no network, so it cannot show Hub data). The App (and later Discord, if added) fills in offline guildmates from their last App sync, shown with sync age. Consent applies; forget removes the Hub copy. The addon still has no internet network and does not automate gameplay. Widens D-022 by exactly this. Slice order: immediately after "Review core 1, then confirm it ran." Distinct from the Discord `/kit` command |

## E. Open-item context

OPEN-3, OPEN-4, OPEN-7 and OPEN-8 remain open and are stated in KITGUIDE. The OPEN-4 repo snapshot taken at this trim (2026-12-02) is history: `runeops/kitguide-hub` was re-created public on 2026-12-06, so that snapshot's hub SHAs no longer exist. KITGUIDE §5 OPEN-4 holds the live repo layout (all repos public; hub integration branch `build/integration`). KITGUIDE §3 rule 8 already names `build/integration` for the hub (the former `build/main-candidate` name is retired).

## F. Sources

WAYPOINT.md; waypoint `docs/roadmap.md` (Nov 30 snapshot); `contract/v6/README.md` (current daily-snapshot; v5, v4 and v3 read as history); Addonwell README, master list and desktop stack at `f18c294`; `windows.yml`; 2026-11-30 unified-vision and guild-hub runs; 2026-11-27 slice-churn RCA; memory facts 2026-11-23 to 2026-12-01; UI evaluation (Nov 26) and recheck (Dec 1) in this draft folder; 2026-12-02 cohesion review (`verified.md`).
