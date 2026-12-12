Tracker: (GitHub issue to be opened by Waypoint)

# T-008 Raid readiness and pace to 60 in the daily report (owner: Ledger) — opened 2026-11-27 CT

Goal: the daily report shows three raid-readiness facts as deterministic script output, so the model only writes the "do today" and the pushback. From `docs/roadmap.md` (Now/Next rows "Attunement shown as unknown", "Pace to 60", "Thin DBM presence line"; open-question list item 3).

Branch: `ledger/t-008-raid-readiness-pace` from `origin/main` (e9fe2e7), worktree `/workspace/waypoint-wt/ledger-t008`. Kept apart from T-007 (PR #19): a new box-side module and format, no change to the daily snapshot schema or the PC zip, so it rebases cleanly after T-007 merges.

## Scope
1. **Onyxia attunement = unknown.** The companion export no longer shows the false zero "0 / 16". While any quest id in the chain is unverified for Forever (all of them today: Classic ids plus one community id, `scripts/onyxia_attunement.py`), attunement is `status: unknown` with the reason, and the raw match count moves to `unverified_match`. Wowhead's Forever page that links Classic quest 4182 is not proof. Stored `waypoint.db` rows are not rewritten; the export normalizes old and new rows.
2. **Drakefire Amulet check** (item 16309, the Onyxia key): `present` (bags, bank, mail or equipped), `absent` only when bags and bank were both scanned and equipped gear is known, else `unknown` with the reason. Read from the newest `waypoint-inventory` file (`python3 -m waypoint.inventory`).
3. **Pace to 60** per tracked character: dated level (time and source), days left to 2026-12-09 (CT), required levels/day, observed N-day average (default 7) from dated level history (daily snapshots + `waypoint.db` level rows, read-only), or `insufficient_history`. Planning rate 0.81/day as of 2026-11-23 is printed beside it. Level 60 = `at_cap`; on or after Dec 9 = `past_deadline`.
4. **Thin DBM presence**: Deadly Boss Mods (`DBM-Core`), DBM Dungeons (`DBM-Party-Vanilla` / `DBM-Party-Forever`) and DBM Forever & Vanilla (`DBM-Raids-Vanilla`), each `present`, `absent` or `unknown`, with an observation date and a named source (PC AddOns folder list, or the Addonwell collection export). Raid-module coverage stays `unknown`: presence is not coverage. On Dec 8–9 the owner opens DBM and reads whether the raids are listed.

## Verified ids and names (2026-11-27)
- Drakefire Amulet = item 16309 (neck, unique, bind on pickup, req. level 50): Warcraft Forever data, build 1.60.1.71139, https://warcraftforever.com/items/16309/drakefire-amulet. Not 16888 (Dull Drakefire Amulet).
- DBM folders from each package's `.pkgmeta` / `.toc` on GitHub (DeadlyBossMods): `DeadlyBossMods` packages as `DBM-Core` (CurseForge `deadly-boss-mods`, project 3358); `DBM-Dungeons` packages as `DBM-Party-Vanilla` and also ships `DBM-Party-Forever` ("Dungeons (Forever)", Interface 16001) (CurseForge `deadly-boss-mods-dbm-dungeons`, project 314994); `DBM-Vanilla` packages as `DBM-Raids-Vanilla` (CurseForge `dbm-vanilla`, "DBM - Forever and Vanilla", project 16442).
- Raid unlock 2026-12-09: Blizzard raid overview, https://worldofwarcraft.blizzard.com/en-us/news/24303009.

## Out of scope
Verifying Forever attunement quest ids (needs a cited Forever source). Lockout source (T-009). Any PC bundle change (the folder list is a read-only listing saved on the box). Embedding these sections in the daily snapshot schema (a follow-up after T-007's v4 lands, if wanted). Routine prompt wording (Waypoint after merge). Installing DBM (the owner, in Addonwell).

## Acceptance criteria
- Test first; deterministic; synthetic fixtures only (fake names, no account ids, GUIDs or machine identifiers); temp DBs only.
- Attunement: every chain with an unverified id gives `unknown`, never "0 of N"; the companion export shows `unknown` for old stored rows too.
- Drakefire: present / absent / unknown as above, with scan times; a missing inventory file is `unknown`, not absent.
- Pace: required rate, observed average and verdict match fixtures; one observation or less than one day of history is `insufficient_history`; at 60 and past Dec 9 are handled; a malformed snapshot or bad input exits 2 and writes nothing.
- DBM: folder list gives present / absent with its date; collection presence counts, collection absence stays `unknown`; no source = `unknown`; coverage is always `unknown`.
- Full suite passes in `/workspace/venvs/waypoint-test`, system python3, and the PC subset on Python 3.12; `build_pc_bundle.py --check` unchanged.

## Data and safety rules
Read-only on the owner's PC, and only inside the WoW `_forever_` folder, Forever-Addon-Steward and Addonwell's app-data folder (`libraries\*.features.json`, `changes\*.json`). Never write, move, delete or copy files out of the WoW folder. Never open credential/config files (`auth.json`, `Config.wtf`, `config-cache.wtf`, `.codex`, `cap_sid`, `.sandbox-secrets`). Never print, log or write `BLIZZARD_CLIENT_ID` / `BLIZZARD_CLIENT_SECRET`. `waypoint.db` is opened read-only (`mode=ro`) and never created. No secrets or `waypoint.db` to any CLI or model. Guildmates: public data only. No gameplay automation. Only the owner installs addons.

## Review
Sentinel cross-model review (Fable + Astra) of the PR. Waypoint then sends the owner a card: merge / changes / drop. Only the owner merges. No force-push or history rewrite. Ledger leaves pushing the branch to Waypoint.

## Build status (2026-11-27, Ledger)
Built on `ledger/t-008-raid-readiness-pace`, not pushed. New `waypoint/raid_readiness.py` + `contract/v1/raid-readiness.schema.json` (box only); `scripts/onyxia_attunement.display()` used by `scripts/export_companion.py`; routine proposal in `docs/proposals/2026-11-27-raid-readiness-routine.md`. PC zip unchanged. Live read-only check 2026-11-27 ~1:30 PM CT: no `DBM*` folder in `<WOW>\_forever_\Interface\AddOns`, so all three packages are absent today.

## Review fixes (Sentinel 2026-11-27, `research/reviews/2026-11-27-T-008.md`)
Forward commits on top of `336016e` (tests first, then fixes), not pushed.
- M1/M2 pace: the window ends on the report date; a newest reading older than the day before the report date is `insufficient_history` (stale); the >= 1 day rule is >= 24 h elapsed (CT minutes), and the rate uses elapsed time; a `waypoint.db` `pc-snapshot` row within 48 h of a snapshot reading at the same level (its own import) is dropped; the first window day uses its highest level (Low 14).
- M3 Drakefire: a 16309 count disagreement where the newer scan has it is `present`; where only the older scan has it, an equipped-slot disagreement, or `disagreements_truncated > 0` is `unknown`, never `absent`.
- M4 AddOns listing: exactly one folder name per line (else exit 2) and at least one of Polestar / EllesmereUI / Questie; the space-separated legacy list is refused.
- M5 `scripts/blizzard_pull.py` prints `onyxia_attunement.label()` (`attune unknown`), never a raw count.
- Lows fixed: truncated UTF-16 and unreadable `--history` exit 2; a snapshot with no/odd `pc_status` exits 2; DB rows US only; collection must be `game: wow-forever`; printed Drakefire line has the reason and scan times; schema ties `where`/`reason` to `status`; `display()` re-checks a `status` on an unverified chain; the attunement reason comes from `onyxia_attunement.UNKNOWN_REASON` (a test trips when a chain becomes verified); `WAYPOINT_DB` / `WAYPOINT_INVENTORY_DIR` honored; `--out` equal to `--history` exits 2; a newer unusable inventory file is a warning; `slug_of` no-surname branch.
- Low 10 (doc only): `latest_snapshots[].attunement` now has the display shape (`status`, `reason`, `unverified_match`) under companion schema v2 (untyped there); when T-009's `companion/schema/v3.json` lands, type that shape there.
