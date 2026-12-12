# T-011 Source-health & client-build tripwire (owner: Ledger) — opened 2026-11-27 13:46 CT

Goal: one deterministic, box-only source-health block for the daily report, so a parser that may be reading a changed addon, a client build the repo has not caught up with, or a day with no readable SavedVariables is a top line, not something buried or silently empty. Approved by the owner via Waypoint (2026-11-27). Design: Fable's #2 and #3 in `runs/design/2026-11-27-integrations/fable.md`.

Branch: `ledger/t-011-source-health-tripwire` off `origin/main` (`e9fe2e7`), worktree `/workspace/waypoint-wt/ledger-t011`. New files only (plus this ticket), so it rebases onto main after T-007/T-008/T-009 merge without conflicts. The PC bundle zip is unchanged.

## What was read (2026-11-27, read-only)
- Addonwell `$env:LOCALAPPDATA\io.addonwell.desktop\changes\`: 10 files, 8 `<job>.json` + 2 `<job>.brief.json`. Each `<job>.json` is `{"created": "<ISO-8601 UTC>", "entries": [...]}`; entries carry `name`, `from_version`, `to_version`, `url`, `notes`; jobs from 2026-11-26 on also carry `id` (32-hex) and `truncated`. `*.brief.json` is `{"summary": ...}`. The same job can be saved twice (a retried batch). Writer: Addonwell `desktop_updates.py` (`write_json(changes/<job>.json, {"created": now(), "entries": ...})`). The file records the selected release, not the committed outcome, so it can over-warn (the safe direction).
- Wayscribe `meta` per character save: `addonVersion` `"0.1.1"`, `clientBuild` `"71139"` (the build number only, a string), `interface` `16001`. Characters not logged in since the patch still say `"71037"`.
- Warcraft Forever manifest (`https://warcraftforever.com/api/data/v1/manifest`, also `user-warcraft-forever` `discover_data`): `channels.live.build` = `1.60.1.71139`.
- Repo pins: `config/gear.json` `client_build` and `data/gear/items-forever.json` `build`, both `1.60.1.71091`.

## Scope
1. **Addon update watch.** `config/source_health.json` lists the addons Waypoint parses (Mastercraft, Polestar, ForeverLevelingBiS, Questie, CraftmansHelper, EllesmereUI, Auctionator, Wayscribe) with the version each parser was last verified against. The newest Addonwell change (by `created`) for each addon is compared with it: `verified`, `unverified_after_update` (warn: "X a → b selected in Addonwell <CT time>; parser checked against a: fields unverified"), `never_verified` (info), `no_changes`, or `unknown` (no changes source). Wayscribe is not installed through Addonwell; its version comes from `meta.addonVersion`. Only `id`, `name`, `from_version`, `to_version` and `created` are read; `url`, `notes` and `*.brief.json` never are.
2. **Client-build tripwire.** Catalog build from `--catalog-manifest FILE`, `--fetch-catalog` (fixed https URL, same-host redirects only, 1 MB cap) or `--catalog-build`. Every pinned file/field in the config is compared with it (warn `pinned_build_mismatch`, naming the file, field, pinned build, catalog build and the fix). The PC's build is the highest Wayscribe `clientBuild` among tracked characters (lower ones are `stale` saves, info); a mismatch with the catalog's build number warns (`client_build_behind_catalog` / `catalog_behind_client`). No Wayscribe save = `unknown`, never 0.
3. **Headline `no_data` / unreadable SavedVariables.** From the daily snapshot (`--snapshot`, v3, or v4 once T-007 lands), the addon report (`--addons-json`) and recent snapshots (`--history`): `pc_status` `no_data`/`offline` is an error with its reason and the run of bad days ("4 days in a row since …"); unavailable sections, `*_unreadable` addon warnings, a non-ok Auctionator status and an addon missing for every tracked character are warnings; per-character gaps and earlier bad days in the 7-day window are info.
4. **PC collection** without changing the zip: `scripts/pc/source-health-collect.ps1`, a read-only PowerShell 5.1/7 script that prints one `waypoint-source-health-pc` v1 document (Addonwell change entries + Wayscribe meta per character folder; no paths, no account folder). Ledger dry-ran it on the PC 2026-11-27 (PowerShell 5.1, read-only).

Output: `waypoint-source-health` v1 (`contract/v1/source-health.schema.json`), `status` `ok`/`warn`/`error` (worst headline level; info never raises it), `headline[]` sorted error → warn → info, plus `parsers`, `builds`, `savedvariables`, `inputs` (file names + sha256 only). `--print-lines` for the report, JSON otherwise; `--out DIR` writes `source-health-<date>.json` (unchanged content is not rewritten; refused when it would overwrite an input or is the `--history` folder). No wall clock.

## Out of scope
Degrading the v4 daily snapshot's exit 2 on an unknown Wayscribe schema (Fable #2 "related fix"; separate ticket after T-007 merges). Bundling the collector into the PC zip (would conflict with T-007's bundle change; possible follow-up). Editing `config/gear.json` or rebuilding the item cache (the owner/Waypoint decision; this ticket only flags it). Any Addonwell change.

## Acceptance criteria
- Test first; synthetic fixtures only; temp dirs; no network in tests.
- Fail closed (exit 2, nothing on stdout) on malformed changes files, digest, manifest, snapshot, addon report, history file, pinned file or config, on a symlinked or oversized changes file, and on any path argument with a credential/config name (`auth.json`, `Config.wtf`, `config-cache.wtf`, `.codex`, `cap_sid`, `.sandbox-secrets`, token/secret/credential).
- Missing sources are `unknown`, never failures and never zeros: a missing `--pc-json` / `--catalog-manifest` is info; a missing `--snapshot` / `--addons-json` / `--history` (or today's file in it) is a warning; no SavedVariables evidence at all is a warning, so the status is never `ok` without it.
- Full suite passes in `/workspace/venvs/waypoint-test`, system python3 and the Python 3.12 PC subset; `build_pc_bundle.py --check` OK with the zip unchanged.

## Data and safety rules
Read-only on the owner's PC, and only `changes\*.json` (never `*.brief.json`) in Addonwell's app-data folder and `Wayscribe.lua` in tracked character folders. Never open credential/config files. No secrets, GUIDs, account folder names or PC paths in code, fixtures, docs or output. Public manifest only; no Blizzard credentials. `waypoint.db` untouched. No gameplay automation.

## Review fixes (Sentinel, `research/reviews/2026-11-27-T-011.md`)
- Collector reads tracked characters only (`--print-collector` fills `$Characters` from the roster); an untracked save in the digest is exit 2. `Set-StrictMode`, single flat `meta` block, symlinked/oversized changes files surface as unreadable, changes dir as a symlink fails.
- Missing named inputs are unknown (see acceptance criteria); UTF-16 BOM digests are read; `--out` cannot overwrite inputs; any unexpected exception (deep JSON, truncated download, bad encoding) is exit 2 with nothing on stdout.
- No-data streak follows the run past the 7-day window (up to 366 days); a missing day ends it as "at least N"; today missing from `--history` counts as missing. Earlier bad days are listed outside the current run.
- Wayscribe version = the newest-build tracked save's `addonVersion` (stale saves on older versions no longer warn). Other addon-report warnings show as info.

## Review
Sentinel cross-model review (Fable + Astra). Waypoint then sends the owner a card: merge / changes / drop. Only the owner merges. No force-push or history rewrite. Ledger leaves pushing to Waypoint.
