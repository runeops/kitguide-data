# Coach/data lane: MODULE.md (planning copy; additive only)

> Updated 2026-12-26 to track `docs/KITGUIDE.md` v0.9 (kitguide-data d0d471d; D-015 amended; Lead is manager; Coach brain, D-030 and D-034 amended 2026-12-25). Additive: `KITGUIDE.md` wins every conflict. Daily ops, roster and report format stay in `WAYPOINT.md`. Lives in `runeops/kitguide-data` at `docs/lanes/coach/`, this lane's own tree (KITGUIDE §5, §10).

## 1. Scope and ownership (D-020)

- **Owns:** the SavedVariables parser (single parser, D-008); the app↔data file contract; parsing; contract fixtures; and the TOC reader. The App lane owns rendering. The App may bundle this same pinned parser (D-023) and must never implement a second one.
- **Paths (provisional):** `runeops/kitguide-data` — `waypoint/`, `scripts/`, `contract/`, `companion/schema/`, matching tests and fixtures, `team/`. `runeops/kitguide-app` — vendored `contract/waypoint-v1/`, the companion `latest.json` schema, and their fixtures; `tools/coach/` (the deterministic pack compiler and `prompts/`, Coach lane; Coach brain ruling 2026-12-25, KITGUIDE §4). `runeops/kitguide-data` stays unchanged and provider-neutral for Ring 1 v1.
- **Does not own:** app UI, updater, Gate, installer; Worker and D1; KITGUIDE and ADRs (docs slice under D-021 and §3 rule 8; only merges to main and releases need the owner). A change outside these paths is paired and sequential (KITGUIDE §5).
- **No live API** between the box and the app (D-001). Files still cross that boundary. D-023: the App also bundles the exact same pinned kitguide-data parser build and may compute locally; never a second implementation. **Today** may be computed in the App from that engine, or still read companion `latest.json` from the box.

## 2. Contract changes (adds to KITGUIDE §6)

KITGUIDE §6 already requires a paired change, pinned SHAs and fixture digest, old-and-new compatibility, and shipping the reader first with the new producer off.

1. **What is vendored.** The four v1 exchange formats (`waypoint-suggestions`, `feature-owner-map`, `feature-plan-proposals`, `addon-checks`) plus the companion `latest.json` schema. Anything else arrives through a paired contract slice, reader first.
2. **Version rule.** Any change to a merged schema, even a new optional field, bumps `schema_version` and adds `contract/v<N>/`. The old file stays (`contract/v1/README.md`). Turning a new producer on is its own small slice.
3. **Baseline rejection.** Readers reject any version they were not built for, naming both versions. No silent downgrade. A baseline from an older version exits 2 until archived (`contract/v4/README.md`).
4. **Vendored copy is a mirror.** Never edit it in place. Copy only from a pinned kitguide-data SHA. Exchange vs hub families follow KITGUIDE §6.

## 3. SavedVariables parser

Read-only in place (KITGUIDE §3 rules 2, 3): parse `.lua` files where they sit. Never copy out of a WoW folder, and never write, move or delete there.

- **Folder allowlist (adds to rule 3):** only the WoW `_forever_` folder, Forever-Addon-Steward and the Kitguide app-data folder (`io.kitguide.desktop`, with `io.addonwell.desktop` as the fallback until the app ID migration lands). Credential, token and config files stay closed.
- **Fail closed.** Unknown or changed schema, wrong-typed table, oversized file, symlink or bad encoding exits 2. Never fall back to `{}`. Read each file once, with a size cap.
- **Missing is unknown,** never 0 (KITGUIDE §3 rule 10). Say what the addon does not record (for example Wayscribe and Legacy point spends).
- **Tracked characters only.** Never read or emit account IDs, GUIDs or machine identifiers. Fixtures are synthetic: no real account IDs, GUIDs, other players' names, paths or machine IDs. A test scans fixtures, docs and code for them. Output is schema-validated and deterministic. Jobs are idempotent.

## 4. Data rules (adds to KITGUIDE §3)

- No secrets in any file, log or prompt. No `waypoint.db` and no Blizzard credentials passed to a CLI or model run.
- Auction prices: house `us-111` only. Never `us-110` or `us-all`. `waypoint.db` is append-only, except the documented `reported_at` update.
- Forever is not retail or Classic. Label guesses as guesses. Show `unknown` until a cited source exists.
- Guild data may go to an AI (KITGUIDE §4, D-030). Ring 1 guild-aware Coach scope is the published guild core recipe plus the member's own drift only; no other guildmates' rows are sent to ChatGPT until explicit AI-provider consent wording is adopted (D-030, amended 2026-12-25). Real guild data stays out of committed fixtures and tests, which are synthetic only. No secrets. Blizzard API-derived facts are included for verified personal use once explicit character-to-account ownership binding is wired locally, applied uniformly so Copy-Prompt and In-App Chat stay in parity (D-034, amended 2026-12-25); never other members' Blizzard-derived data, never server-side, and the Hub sends nothing Blizzard-derived to any AI. Guildmates: public data only. API data is pruned within 30 days (KITGUIDE §3 rule 6).
- The box may still compute source-health, pace and raid-readiness and write them into `latest.json`. Once D-023 lands, the App may also compute them locally from the bundled, pinned parser; it must not implement a second parser (D-008, D-023).

## 5. Tests and gates

Test first: a failing test is committed before the code. The full suite passes in a clean venv, on system `python3`, and on the Python 3.12 PC subset. `build_pc_bundle.py --check` stays green, or the bundle sha256 is updated in the docs. Those two PC gates stay until a slice explicitly replaces them. Tests use temp databases and a private `TMPDIR`, never the real DB. Contract slices also run the app repo's CI on the vendored copy, and the Windows non-admin gate where KITGUIDE §7 requires it.

## 6. Workflow (KITGUIDE §7, D-004, D-015, D-017)

KITGUIDE §7 covers the packet, SHA-bound review, pings, the D-015 churn rule (Low/Medium: sibling audit and re-review until Approve, then land per §3 rule 8; at a 3rd Request changes, Fable splits or re-plans; Lead decides review Highs, fixed before landing, reported in the landing ping; stop and ask the owner only for security findings, a hard-rule change, a release, or over-budget spend) and serial landing.

Per Kitguide Lead, 2026-12-01: the owner standing rule — Opus 5.5 high writes, gpt-6-sol high reviews the exact `base..candidate` SHA. OPEN-7 stays open only for anything beyond that pairing. This lane's trunk is `build/integration` in `runeops/kitguide-data`. The app trunk is `build/windows-first` in `runeops/kitguide-app`. When this lane opens a PR in `runeops/kitguide-app`, the branch prefix is `lane/coach/` (`lanes.toml`). Per Kitguide Lead, 2026-12-01: the owner standing rule — a slice auto-lands fast-forward only (never force-push) once the SHA-bound gpt-6-sol review approves, the full suite passes, and CI is green. CI runs on one PR per slice into the trunk, because a slice-branch push alone triggers no CI. Kitguide Lead is the only one who fast-forwards the trunk. On 2026-12-02 1:55 AM CT the owner made Kitguide Lead the manager of the App, Hub and Coach lane bots: Lead rulings stand as his within the hard rules; only merges to main and releases stay with the owner.

**Escalation:** at a 3rd request-changes, escalate the design to Fable (`claude --model fable`, high effort), which splits or re-plans the slice; the prompt must read KITGUIDE, the dev plan, this MODULE, the slice goal/acceptance, the hard rules and the open findings, and is saved in the slice folder. At a 2nd failed fix or a recurring CI failure, bring in Fable and Astra (`codex -m gpt-6.2-astra`) as independent troubleshooters at high effort, post the exact prompts in chat, run them without waiting, and verify their claims.

## 7. Planning-only gate

Until Lead says Phase 1 and G0 have landed: this MODULE is the planning copy. Code slices still wait on that go, except this:

**Dec 9 exception (per Kitguide Lead, 2026-12-01):** urgent kitguide-data fixes for the raid unlock may go through the usual review flow: PR, gpt-6-sol review, tests. Fixes only, no new features. A merge to kitguide-data `main` still needs the owner's OK, so prep the PR and tell Lead.

## 8. Coach MCP plan (planning only)

The stable, versioned data-format rule (plan §8) is adopted in KITGUIDE §6 as D-028 (2026-12-06); it matches §2.2-2.3 above. A hosted, read-mostly MCP for the guild remains **planned, not approved for build, and parked** until the reopen criteria in the plan and in D-028 are met: the "core modules done" gate (plan §13) passes, at least 3 named guildmates have asked, and both ChatGPT and Claude work with an allowlisted client id; the plan's seven open decision cards also need answers from the owner. Plan: `docs/proposals/2026-12-06-coach-mcp-plan.md`. Until then this lane builds none of the MCP. Any slice from the plan is paired with the Hub and App lanes and follows §2 (reader first, producer off).
