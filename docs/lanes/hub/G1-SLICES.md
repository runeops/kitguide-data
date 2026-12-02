# Hub lane: first slices to gate G1 (PLANNING ONLY)

Written Tue Dec 1, 2026, about 11:50 PM CT; revised after the Kitguide Lead ruling of 2026-12-01 23:52 CT (hereafter **ruling**). Nothing here is started. A rule attributed to Nathan is a **Nathan rule as relayed by Kitguide Lead**; I have not seen Nathan's own words.

**Activation gate:** Nathan waived the rename/G0 start gate for this lane on 2026-12-02 1:56 AM CT (card): create private `runeops/kitguide-hub` and start H-00 now. G0 remains the signed-updater product gate (KG §9). OPEN-4 is settled (**ruling** #8): own repo `runeops/kitguide-hub`, no `hub/` folder in the app repo. KITGUIDE v0.7 §5 and §10 record `runeops/kitguide-hub` as the planned Worker repo; the Discord bot lives there under `discord/`, not in its own repo. Cites: **KG** = `docs/KITGUIDE.md` v0.7, **GH** = `2026-11-30-guild-hub/`, **DP** = dev plan, **MOD** = this folder's MODULE.md (rule numbers).

**G1 (KG §9):** 3 volunteers explain the preview; forget verified in under 24 h with the 7-day window disclosed, removing the raw Discord ID and any linked-role connection, and disclosing that Kitguide cannot recall copies already posted to Discord; a cross-tenant read fails; one non-Nathan pack install; hosting $0. Hub-lane share: the 2nd, 3rd and 5th clauses, plus serving what the 1st needs. Pack install is an open G1 criterion the lead is taking to Nathan; this lane adds no pack endpoint in G1 (**ruling** #5). Hub v0 also needs three named volunteers (D-012).

## Workflow for every slice (KG §7, §3.8, D-004, D-015, D-020; **ruling** #6)

Packet first (goal, acceptance, files claimed, invariant worksheet, base SHA, pinned model ids, budgets, test commands, forbidden paths, KITGUIDE SHA). Own worktree and branch. `claude-opus-5-5` (high) writes; `gpt-6-sol` (high), read-only, reviews the exact `base..candidate` SHA; any edit voids review and tests. The full suite must pass. CI runs from one PR per slice and must be green on that SHA.

**Landing is standing, not per slice** (Nathan rule as relayed by Kitguide Lead; **ruling** #6): a slice auto-lands fast-forward only (never force-push) once the SHA-bound `gpt-6-sol` review approves, the full suite passes and CI is green. If the integration-branch base moved, rebase, rerun CI and get a fresh review on the new SHA before landing. Only merges to `main` and releases need Nathan. The integration branch name is still Nathan's choice; until he picks, plan on `build/main-candidate` (**ruling** #6).

Churn per D-015 (amended 2026-12-02 1:49 AM CT): no cap on review passes; Low/Medium findings are fixed with a sibling audit and re-reviewed until Approve; stop and ask Nathan only for High or security findings, a hard-rule change, a release, or spend over budget; Lead decides product calls that follow approved decisions and reports them in the landing ping; a finding recurring twice means split or re-plan. Fable/Astra trigger (**ruling** #6, and D-015): a 3rd request-changes, a 2nd failed fix, or a recurring CI failure. Then post the exact prompts in chat, run Fable (`claude --model fable`) and Astra (`codex -m gpt-6.2-astra`) at high effort without waiting, and verify their claims.

One-line stage pings (D-017). Handoff names every KG hard rule and D-number touched. Two landing collisions in a week pauses the coach/data lane, not this one (D-020).

## Slices (ordered; each lands before the next starts, except where noted)

| ID | Slice | Depends on |
|---|---|---|
| H-00 | Preflight (no code) | Rename/G0 start gate waived 2026-12-02 1:56 AM CT; create the private repo and start |
| H-01 | Scaffold + CI | H-00 |
| H-02 | Formats, catalog, family refusal | H-01 |
| H-03 | D1 schema, migrations, tenant layer, forget-log DB | H-01 |
| H-04 | Enroll | H-02, H-03 |
| H-05 | Upload with catalog validation | H-04 |
| H-06 | Read with tenant isolation | H-05 |
| H-07 | Forget, verifiable end to end, including restore-then-replay | H-05, H-06 |
| H-08 | Kill switch + meta | H-02, H-05 |
| H-09 | Consent preview page + OAuth callback page | H-02 (parallel-safe with H-04..H-08: disjoint files) |
| H-10 | Budget guard + deploy runbook | H-07, H-08 |
| H-12 | Discord caller-only `/kit` in `discord/` (HTTP interactions, no Gateway) | H-04, H-06 |
| H-11 | Live G1 rehearsal (Nathan deploys) | all including H-12, plus App lane readiness |
| H-14 | Guild addon version check, Hub fills in offline members (D-027) | After the first proving slice; H-05, H-06 |
| H-13 | Live guild board, linked roles, opt-in DMs | After the D-027 version-check slice; H-12 |

D-005 allows 2 disjoint parallel slices only before G0; after, lanes run parallel and landing is serial. Inside this lane I plan one slice at a time, H-09 being the only candidate for overlap.

### H-00 Preflight (no code)
Goal: nothing starts on a guess. Acceptance: Nathan's 2026-12-02 1:56 AM CT waiver of the rename/G0 start gate; the private repo exists (this lane may create it); remaining open items below have answers or defaults; settled **ruling** items are recorded; packet template copied. Planning copies in `docs/lanes/hub/` and KITGUIDE v0.7 are binding. G0 remains the signed-updater product gate and is not a start blocker.

### H-01 Scaffold + CI
Adds the layout in REPO-SKELETON.md as empty modules with one health route, `AGENTS.md`/`CLAUDE.md`, vendored KITGUIDE, `ci.yml`. Acceptance: CI green from a PR on a clean clone with no secrets and no Cloudflare account; secret-scan script catches a planted fake key (fixture test); `wrangler.jsonc` has no account or database id; `check-bindings` fails if any binding other than the two D1s (`members`, `forget_log`) appears; CI has no deploy step; typecheck, lint, test commands documented in MODULE.md; the default integration branch in docs and CI is `build/main-candidate` until Nathan picks another (**ruling** #6). Depends on: the private repo existing (this lane may create it, per the 2026-12-02 1:56 AM CT waiver).

### H-02 Formats, catalog, family refusal (paired with App)
`formats/guildhub/v1`: catalog with only `addons.inventory` (D-013: matrix from addon files only; family keys, version tokens, managed flag; GH neutral/fable §4.1), generated envelope schema, fixtures, digests. Acceptance:
- Schema regenerates identically from the catalog (CI diff).
- Valid fixture passes; invalid fixtures each fail with a stable reason code: unknown field, unknown section kind, unknown `schema_version`, over 256 KiB (GH neutral/fable §2.3, matching `feature_exchange.py:26`), free text, string not matching pattern/enum, id outside the catalog.
- Canary fixtures refused: `Player-<digits>-<hex>` GUID, Windows path, `WTF\Account\…`, BattleTag, email.
- **Family refusal:** each Waypoint exchange example (`addon-checks`, `waypoint-suggestions`, `feature-owner-map`, `feature-plan-proposals`, copied from waypoint `contract/v1/examples` with digests) is refused by the hub validator with `wrong_family`; and a `guildhub-share` sample is refused when passed to an exchange-format check (the reverse test lives in the App/Coach lanes' importers; I supply the fixtures).
- Fixtures contain no real data; digest file pins them.
Dependencies: **App lane vendors `guildhub-*` as a paired change, reader first:** App's reader for hub read formats lands first with the producer (uploader) disabled; the hub validates uploads before App's producer is switched on; both SHAs and the fixture digest are pinned (KG §6, §5). Coach/data lane supplies the Waypoint fixture copies or confirms their source and digest (paired).

### H-03 D1 schema, migrations, tenant layer, forget-log DB
Tables in the **member** D1 (proposal from GH neutral/fable §2.2 and neutral/astra §2, reduced to v0): guild, member (raw Discord ID encrypted at rest, role, status), device (public key, revoked), invite, consent (group, versions, audience), section (latest-only for member rows; versioned core-recipe and pin history plus short-lived pin evidence allowed per D-024; in-data stamp, receive time, content hash, expiry), tombstone/revocation (hashed keys only), audit (time, actor, action; no bodies). The **forget_log** D1 is a separate database: append-only forget events (hashed keys, action, time, receipt id; no member bodies). "Tenant" means guild scoping plus member isolation, nothing heavier (**ruling** #2). Acceptance: migrations apply from empty to head on both local D1s; schema test asserts every tenant table in the member D1 has `guild_id NOT NULL` + an index leading with it; no column that could hold a path, WoW account id, or free text unless catalogued (Discord IDs only in the approved encrypted member-identity column, D-025); `tenant.ts` is the only query builder (lint rule or test bans raw `db.prepare` elsewhere); forget manifest check fails on an unlisted member-D1 table; `forget_log` statements are insert-only (a test fails on UPDATE/DELETE against it, except a documented trim of expired hashed tombstones if Nathan's retention choice requires one); row counts per statement recorded for the budget test; two D1s still fit the Free cap of 10 databases.

### H-04 Enroll
Discord `identify` + single-use invite (7 days; GH swapped/fable §2.2) + officer approval + per-device Ed25519 key (KG §4; "not separately locked", see Open Q9). Discord is behind an interface. Acceptance (fake IdP, throwaway keys): a forwarded invite alone grants nothing; reuse and expiry fail; unapproved member cannot upload; replacing a device invalidates the old one; DB may store the raw Discord ID encrypted at rest (D-025); logs never print a raw id; request `identify` and `role_connections.write` for linked roles; discard unused profile fields; any retained token is encrypted at rest and deleted on forget; no secret in any log line (log-capture test); rate limit on invite attempts. Dependencies: App lane (device key in Windows Credential Manager, browser pairing code UI); Nathan (Discord app registration, secrets) only for H-11. Real Discord is not exercised before then.

### H-05 Upload with catalog validation
Signed requests (device key), monotonic sequence, replay rejected, consent-version binding, size cap, throttle, future stamps refused (more than 10 min, GH neutral/fable §3.5), atomic replace of one group, latest-only for member rows (D-024 allows versioned core-recipe and pin history). Acceptance: every H-02 refusal also fires at the route; a section whose consent group/version is missing is refused; replay, old device, revoked device and old grant revision fail; two PCs of one member: newest in-data stamp wins; a member cannot write another's rows (tested with two members); body is never logged; measured statements per upload within the budget; CPU of validation measured on the local runtime and flagged if the harness suggests it could exceed 10 ms (real CPU can only be confirmed in H-11). Dependencies: App lane producer stays disabled until this lands (reader first).

### H-06 Read with tenant isolation
Routes: guild addon matrix, my-sharing/export ("everything held about me"), meta read. No coach-export route (**ruling** #4). Caller-only `/kit` is added in H-12 as HTTP interactions, not as one of these read routes, and must land before H-11 and the first proving slice. Acceptance: **cross-tenant read fails**, where tenant means guild scoping plus member isolation (**ruling** #2): seed two guilds with several members each; for every read route and every identity (member, officer, revoked, other guild, unauthenticated) assert no row of another `guild_id` is returned and the status is 401/403/404 as specified; a member cannot read another member's own-only rows; officers-audience sections invisible to plain members; revoked device and removed member get nothing at once; responses do not show "N of M" counts yet (D-026 defers those until after the first proving slice and 5+ members) and never list non-sharers; stale bands (fresh ≤24 h, aging ≤7 d, stale after; deleted at expiry; GH neutral/fable §3.5) and unknown-with-reason, never 0; responses are uncached (`Cache-Control: no-store`); every value carries source, observed_at, age.

### H-07 Forget, verifiable end to end, including restore-then-replay
Paths: "Leave and forget me", officer removes a member (GH neutral/fable §3.6; swapped/fable §2.4), expiry purge of a member, and turning a sharing group off. Each path appends to the **forget log** (the `forget_log` D1, not the member D1) and can emit a signed export file (**ruling** #1). Acceptance:
- After "Leave and forget me", officer-remove, or a full-member expiry purge, the verifier reports zero rows holding the member's keys in every manifest table of the member D1 (including audit, consent, the raw Discord ID and any linked-role connection) and the only residue is a hashed-key tombstone with its stated lifetime.
- Turning a sharing group off deletes only that group's sections and that group's consent. It must not remove the member row, devices, other groups' consent, the Discord ID, or linked-role connections.
- A receipt contains no member data.
- Privacy text discloses that Kitguide cannot recall copies already posted to Discord (board posts or DMs).
- A stale upload from the old device after forget is refused; another member's reads show nothing of the member.
- **Restore-then-replay proof (required):** take a snapshot of the member D1, perform a forget, then restore the member D1 to the pre-forget snapshot (local stand-in for Time Travel; *verify* whether local D1 emulation exposes Time Travel, otherwise use a file snapshot of the member DB only). Replay the forget log. Assert the forgotten rows are again absent and the verifier is clean. A control case without replay must fail (rows reappear), so the test is actually exercising replay.
- The privacy text asserts the Time Travel window (string test against `privacy-note.md` and the page). The runbook forbids Time-Travel-restoring `forget_log`, requires replay before reopening after any member-D1 restore, and describes fallback to Nathan's signed export if `forget_log` itself is damaged. The restore *policy* (whether a restore is allowed at all) stays on Nathan's list.
- Time bound: purge is immediate on the request path; the scheduled expiry purge (cron, 5 allowed on Free) completes under 24 h; a test with an injected clock proves a 30-day-old row is purged (or whatever retention Nathan picks).
- **Live verification** (the G1 clause) is a manual step in H-11 with a test member, recorded in the slice record.
Depends on: App lane (Leave/forget UI, receipt display).

### H-08 Kill switch + meta
Signed config served as a static document; the Worker holds no signing key. Content may only narrow: min app version, reader kill list, upload freeze (GH neutral/fable §2.3). Acceptance: schema test refuses any field that enables or widens; config with bad signature, older sequence (replay) or wrong key is rejected by the verification library shipped for the App to vendor; with the freeze flag set uploads return 503 while reads and forget still work; a killed reader's sections are refused at upload; the Worker never accepts a config upload over HTTP (config is deployed by Nathan). Depends on: App lane (Gate verifies the config; KG §4 "signed config"); Nathan (signing key and its choice, Open Q10).

### H-09 Consent preview page + OAuth callback page
Static informational page at the hub root, using vendored `tokens.css` only (KG §4.1), plus a separate OAuth callback route. The page is informational plus the OAuth callback; it does not browse member or guild data (**ruling** #3). Content of the static page: privacy note (what, why, who sees it, how long, how to delete, where hosted, the 7-day restore window, that the operator can read the database, that a restore is followed by replaying forgets; GH neutral/fable §4.3, §6.1), the field catalog rendered with labels, examples, groups, audience and retention. The callback exchanges the Discord code, may store the raw Discord ID encrypted at rest (D-025), discards unused profile fields, encrypts any retained token, and shows a "return to the app" page with no guild or member records. Acceptance: tokens digest matches; no Tailwind/shadcn dependency anywhere (dependency scan); no raw hex or color literal outside `tokens.css`; Segoe UI/Georgia only; no third-party request (CSP `default-src 'self'`, no inline script); catalog text rendered via `textContent` with a hostile-string fixture; keyboard and `prefers-reduced-motion` check; the static page does not transmit member data; a test fetches the callback landing and the privacy page and asserts no fixture member rows appear. The exact-JSON preview stays in the app (GH merged §3 Phase 2).

### H-10 Budget guard + deploy runbook
Acceptance: `budget.test.ts` simulates 24 members for a day (uploads at most 1 per throttle window, reads on open, forget-log appends) and asserts rows read < 5% and rows written < 20% of the Free daily limits, requests < 20% of 100,000 (thresholds are my proposal); `docs/budget.md` carries the sources and fetch dates; runbook lists each Nathan-run command, a rollback, the Time Travel disclosure, "never restore `forget_log`," "after any member-D1 restore: replay forgets, then run the verifier, then reopen," and how to use Nathan's signed export if `forget_log` is damaged; no paid binding. The runbook is documentation. This lane runs no deploy.

### H-12 Discord caller-only `/kit` in `discord/`
Adds the bot as a `discord/` folder in this repo (not its own repo): HTTP interactions only, no Gateway, no message-content intent. Acceptance: a logged-in member can invoke `/kit` and receive an ephemeral response with the same "next step" or observed-or-pending core text the App Today card would show for that member; a caller from another guild or with no grant gets nothing of this guild; the command is not visible as a public channel message; no DM, role write or board edit in this slice; logs never print a raw Discord ID; forget still removes the stored ID. This slice is required before the first proving slice and before H-11, so a volunteer can see the result in `/kit` (KG §9). Depends on: H-04, H-06, and an App path that can compute or supply the same next-step text (D-023 / Today).

### H-14 Guild addon version check (D-027)
The slice immediately after the first proving slice. The in-game addon already shipped for D-022 gains a version check: read installed versions with `GetAddOnMetadata`, share only name and version over hidden GUILD addon messages (`C_ChatInfo.SendAddonMessage`). In-game `/kit versions <addon>` lists only online guildmates who have the Kitguide addon and who is behind; it cannot show Hub data (no network). Those live guild messages never leave the game and do not reach the App. The App shows last consented App-sync / Hub rows, each with sync age, to fill in offline or not-in-session members. Acceptance: upload payload is name and version only (canary fixtures with SavedVariables, paths or account ids are refused); a member who has not consented is omitted from the App fill-in, not listed as unknown-version in a way that identifies them; forget removes the Hub rows; in-game messages never go through the Hub; the addon opens no internet network, and the App never writes Hub rows into the addon, SavedVariables or the WoW folder; Discord `/kit` is unchanged. Depends on: the proving slice, H-05, H-06, and an App upload plus an App view of consented name+version inventory.

### H-13 Live guild board, linked roles, opt-in DMs
After the D-027 version-check slice (then the rest of the D-025 build order). Acceptance: an officer-configured channel post the bot can edit; linked-role connection writes using `role_connections.write` (Manage Roles still OPEN-8); DMs only after the member opts in, each kind separately, with a one-step stop; no unsolicited contact; forget deletes stored IDs and connections; privacy text discloses that Kitguide cannot recall copies already posted to Discord. Depends on: H-12, a passing proving slice, and H-14 having been sequenced (board work may be prepared in parallel; it lands after H-14).

### H-11 Live G1 rehearsal (Nathan-run)
Nathan creates the account and both D1s, sets secrets, deploys and migrates. Bot-prepared checklist, evidence files in the slice record: cross-tenant read fails against the live Worker with two test guilds; forget verified within 24 h with a test member and the 7-day window displayed; a recorded restore-then-replay drill (or a documented reason it could not be run live, with the local H-07 proof still standing); measured Worker CPU and D1 rows against the budget table; the free daily-limit behavior is understood (D1 queries error until 00:00 UTC / 6 PM CT reset). Then three named volunteers explain the preview.

Pack install is an open G1 criterion the lead is taking to Nathan; this rehearsal does not assume a hub pack endpoint (**ruling** #5). D-025 is the approved rule change for Discord identity and opt-in contact (KG §3.5). Raw SavedVariables still never leave the player machine. Synthetic test members may be used for isolation and forget proofs.

## Nathan items, as choices

Settled items removed from this list (**ruling**, plus 2026-12-02 1:56 AM CT): landing is standing (not a choice); OPEN-4 repo shape; tenant meaning; consent-page scope (informational + OAuth callback, no data browsing); no coach export; no pack storage in G1 (the pack-install G1 clause is with the lead); Time Travel is disclosed and a forget log with restore-then-replay is required (the restore *policy* remains below); create private `runeops/kitguide-hub` now (Nathan's 1:56 AM CT card; this lane may create it).

1. Settled 2026-12-02 1:56 AM CT: create `runeops/kitguide-hub` now, private. This lane may create it. (CI cost / the $12 pool figure is from DP and not re-verified; not a start blocker.)
2. Cloudflare account + both D1s + secrets + every deploy: Nathan only. When: H-11 only.
3. Discord application registration (client id/secret): Nathan only. When: H-11.
4. Auth for v0: A) Discord `identify` + invite + device key (KG §4, recommended by merge) / B) Cloudflare Access service token per member (neutral Fable's v0 pick, lost 3-1 in merge).
5. Offline signing key for kill-switch config: A) reuse the updater key (D-018) / B) a second offline key.
6. Retention: A) 30 days from last heartbeat (neutral Fable §4.3) / B) 24 h from observation (Astra's in-memory pilot).
7. Upload throttle: A) 15 min (neutral Fable) / B) 10 min (swapped Fable).
8. Tokens: A) vendored copy with digest check / B) wait for a shared package.
9. Integration branch name in the new repo: plan on `build/main-candidate` until he picks (**ruling** #6). `main` stays Nathan-only.
10. Time Travel restore *policy* (**ruling** #1; the forget log and replay are already required, not a choice): A) never restore, still disclose the 7-day window and keep the log so a mistaken restore can be repaired / B) restore allowed only with Nathan, then mandatory replay from `forget_log` (or his signed export) and a clean verifier before reopen.

## Open questions and conflicts

**Settled (per Kitguide Lead ruling 2026-12-01 23:52 CT)**
- **Q4. Hub page scope.** Informational plus the OAuth callback. No data browsing. Exact-JSON preview stays in the app.
- **Q6. "Tenant".** Guild scoping plus member isolation, nothing heavier.
- **Q8 / Q11 design.** Disclose Time Travel, and design the forget log so a restore is always followed by replaying forgets. H-07 must prove restore-then-replay. The restore policy itself stays on Nathan's list (item 10).
- **Q12. Pack storage.** None in G1. Pack install remains an open G1 criterion the lead is taking to Nathan.
- **Q14. Coach export.** Follow KITGUIDE: no coach-export endpoint.
- **Q17. Landing.** Standing, not per slice (Nathan rule as relayed by Kitguide Lead). Auto-land fast-forward on the integration branch once review, full suite and CI are green. Only `main` and releases need Nathan. Plan on `build/main-candidate` until Nathan names the branch.
- **OPEN-4 wording.** Settled as own repo `runeops/kitguide-hub`, no `hub/` folder in kitguide-app. KITGUIDE §5 and §10 record that, and place the Discord bot under `discord/` in kitguide-hub.
- **Q5. Repo visibility.** Private, per Nathan's 2026-12-02 1:56 AM CT card (create private `runeops/kitguide-hub` now). The $12 pool / CI cost figure is from DP and not re-verified; it is not a start blocker.

**Still open**
- **Q1. KITGUIDE in a second repo.** AGENTS.draft says "read `docs/KITGUIDE.md`" at each repo root. KITGUIDE now lives in `runeops/kitguide-data` at `docs/KITGUIDE.md` (KG §10, landed 2026-12-02). A hub or app repo still needs a pinned read-only copy or a pointer; D-021 does not yet say how a copy stays in step.
- **Q2. Where `guildhub-*` is the source of truth** is unstated. KG §6 names `runeops/kitguide-data/contract/` for exchange formats only. I assumed this repo (`formats/guildhub/`), vendored by the app, and not in the Waypoint contract folder.
- **Q3. tokens.css is in the app repo** (`tools/desktop/src/tokens.css`, module-app.stub) and KG §4.1 says extract a shared package only when a second consumer exists. The hub page is that consumer. I assume a vendored copy with a digest (Nathan item 8).
- **Q7. Retention** differs between runs (30 days vs 24 h); KG is silent. Nathan item 6.
- **Q9. Auth is "not separately locked"** (KG §4), while neutral Fable picked Access service tokens and swapped Fable puts admin routes behind Cloudflare Access (free for 50 users, per GH). Admin and officer approval has no designed path without Access. Nathan item 4.
- **Q10. Kill-switch signing key** is unspecified. D-018 says the updater key is offline with Nathan; reuse or a second key is open. An offline-signed config means every kill needs Nathan. Server-side freeze (no signature) covers the emergency. Nathan item 5.
- **Q13. "Read" vs "no pull".** KG §2: "No pull of other players' data. Sharing is push." The hub's read route serves members' opted-in data to other members. I read "no pull" as no collection from other PCs or Blizzard, not as no guild view. Not in the lead's rulings; still needs confirmation.
- **Q15. Roster data.** neutral Fable §3.2 has Waypoint push a names-only guild roster to the hub for claim checks. That is Blizzard API data; KG §3.6 requires refresh or deletion within 30 days. Out of the first slices; claims would rely on officer approval only until decided.
- **Q16. Rule-change gate.** D-025 (Accepted 2026-12-02) is the approved rule change for Discord identity and opt-in contact. Raw SavedVariables still never leave the player machine. H-11 may use synthetic test members for isolation and forget proofs.

**Unchanged notes**
- **Rename.** Nothing in this lane's paths depends on the old name, except `tokens.css` and `guildhub-*` naming. No "WoW", "Warcraft" or "Forever" in any hub repo name, domain, worker name or `workers.dev` subdomain (KG §1; the page may carry the "companion for World of Warcraft: Forever®" line plus the not-affiliated notice only in the form KG §1 allows).
- **Not verified here:** whether Workers Free is a no-card plan, whether the Workers runtime allows the chosen validator and Ed25519 verification, whether local D1 emulation exposes Time Travel (H-07 has a file-snapshot fallback), and the Cloudflare Access free tier (GH only). I marked each as *verify* in the slice that depends on it.
