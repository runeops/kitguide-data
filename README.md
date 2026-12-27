# Kitguide Data

Part of [Kitguide](https://github.com/runeops/kitguide).

This is Kitguide's data layer, the shared engine under the Windows addon manager, the coach, news, and the guild hub. It extracts read-only values from addon SavedVariables and the Blizzard API, writes snapshots and companion `latest.json`, and holds the shared contracts under `contract/` (exchange formats stay in `contract/v1/`). The App bundles this same pinned parser and runs it locally; no module ships a second implementation. Advice and tracking only: it never plays the game, and it never writes to a WoW folder.

End result: one data layer feeds every Kitguide module.

The project reference is [docs/KITGUIDE.md](docs/KITGUIDE.md). It wins conflicts with other docs. The working agreement for coach and data operations (Claude Code, Codex, or otherwise) is in [WAYPOINT.md](WAYPOINT.md).

## Layout

- `docs/KITGUIDE.md` — the whole-project reference; wins conflicts with other docs. Supporting detail: `docs/kitguide/APPENDIX.md`
- `WAYPOINT.md` — coach and data operations: hard rules, data sources, report format
- `scripts/blizzard_pull.py` — daily Blizzard Profile API pull; default targets are the roster in `config/tracked_characters.json` (`--tracked-characters PATH`) plus `owner='guildmate'` rows, and a DB run seeds missing roster characters (T-005). A default run (no slugs) also adds guild roster members strictly above `roster_level_above` in `config/guildmates.json` (25; env `WAYPOINT_GUILDMATE_LEVEL_ABOVE` overrides) as new guildmates, never the owner's characters or current targets; existing guildmates stay tracked at any level, and more than `max_new_per_run` (40) new ones stops the run before any pull. A 404 (under level 10 or hidden) is expected, not a failure
- `waypoint/import_snapshot.py` — T-005: `python3 -m waypoint.import_snapshot --date YYYY-MM-DD` appends `snapshots/<date>.json` (daily-snapshot v6, or v5 / v4 / v3 for an earlier day) to `waypoint.db` as `pc-snapshot` rows (taken_at = latest `sources[].modified_ct`, else `<date> 00:00:00`; insert-only, skips rows already imported and warns if the file changed) after seeding missing roster characters from `config/tracked_characters.json` (`waypoint/roster.py`), all in one transaction
- `scripts/write_snapshots.py` — one-shot SavedVariables snapshot import (23 Nov 2026); not a general tool
- `routines/` — saved prompts for the daily report and the official news digest
- `db/schema.sql` — SQLite schema for `waypoint.db` (no row data)
- `addons.md`, `legacy.md`, `notes/` — addon audit and Legacy challenge notes
- `docs/operations.md` — Armory, API, and auction-house research notes
- `docs/credential-deny.md` — the credential/token/config path deny rule (`waypoint/path_deny.py`, pure), the guarded file-system calls that apply it before every open, list or stat (`waypoint/guarded_fs.py`; the PC bundle readers, the TOC reader, the Kitguide App export and `addon_checks` read through it), the no-raw-read lint, and its PowerShell port in `scripts/pc/source-health-collect.ps1`
- `docs/toc-reader.md` — the read-only addon `.toc` reader (`waypoint/toc_reader.py`, CLI `scripts/toc_reader.py`): facts only, no compatibility verdict; writes `addon-toc` v1 (`contract/v1/addon-toc.schema.json`); not in the PC bundle yet
- `pc/` — read-only PC scan notes and the installed-addon list
- `journey/timeline.md` — screenshot-journey highlights (OCR indexes are not in git)
- `tests/` — offline unit tests for the scripts
- `contract/v1/` — shared Kitguide App / companion JSON schemas, seed catalog, and examples
- `scripts/addonwell_export.py` — builds Kitguide App plan proposals and install suggestions
- `scripts/addon_checks.py` — writes one `addon-checks` v1 file: a `presence` check per catalog owner addon from an `addon-toc` scan and/or a Kitguide App collection; unknown without evidence, never 0 (`docs/addon-checks.md`)
- `exchange/outbox/` — generated exchange files (gitignored; examples are committed)
- `waypoint/` — daily report data snapshot (`python3 -m waypoint.daily_snapshot`), data-only SavedVariables reader; schema `contract/v6/daily-snapshot.schema.json` (current, `DAILY_VERSION` 6; v5, v4 and v3 read as history, `contract/v5/`, `contract/v4/`, `contract/v3/`); output `snapshots/<date>.json` (gitignored)
- `waypoint/ah_prices.py`, `waypoint/ah_writs.py` — T-002 item 2: `python3 -m waypoint.ah_prices --out cache/ah/us-111-latest.json` (forever-ah.com /v1, us-111 only, ~1 req/s; each GET is tried at most 3 times, retrying HTTP 502/503/504 after 2 s then 4 s, or after an integer `Retry-After` capped at 30 s). The `ah_writs` writ ranking is retired: the daily snapshot's `ah_writs` section is always `unavailable`, `--prices` / `WAYPOINT_AH_PRICES` are accepted but not read, and `ah_writs.py` keeps only shared writ and price helpers; schema `contract/v1/ah-prices.schema.json`; `cache/` is gitignored
- T-004: the same fetch also prices Rugged Leather 8170 and Cured Rugged Hide 15407 and appends one `ah_prices` row per priced item (house `us-111` only, insert-only, skips a repeat of the same snapshot) to `$WAYPOINT_DB` or `/workspace/waypoint/waypoint.db` (`--db PATH`, `--no-db`; `--load FILE` appends an existing cache file). `scanned_at` is the house `as_of` (UTC `YYYY-MM-DDTHH:MM:SS[.fff]Z`; forever-ah sends a fraction of a second, kept as sent in the cache file and dropped when read) converted to America/Chicago local `YYYY-MM-DD HH:MM:SS`, the format of the legacy rows; `market_value` is the median unit price. Exit codes: 0 ok; 2 fetch/input failure, nothing written; 3 cache written (or `--load` file valid) but the database append failed, nothing appended. A missing or locked database never blocks the fetch, so `daily_snapshot --prices` can still run after exit 3; append later with `--load`. `python3 -m waypoint.leather_prices --snapshot snapshots/<date>.json --prices cache/ah/us-111-latest.json` prints one `<character>: Rugged Leather banked: N / 600` line per tracked target ("unknown" for a target with no PC data; never a raw GUID) with the us-111 min buyout, and the Cured Rugged Hide price (box-only; not in the PC zip)
- `scripts/bbb_crosscheck.py` — cross-check us-111 lowest buyouts against Booty Bay Broker public item pages only (never /api/; written permission in `permissions/bootybaybroker-2026-11-23.md`). After `ah_prices` writes `cache/ah/us-111-latest.json`: `python3 scripts/bbb_crosscheck.py --ids 8170,15407,4304,4305,4306,4234,2321,4245 --prices cache/ah/us-111-latest.json --cache-dir cache/bbb`. About one BBB request every 2 seconds, at most 25 ids. HTML stays in `cache/bbb` (gitignored). Every output credits "Price data: Booty Bay Broker (bootybaybroker.com)". Flags lowest-buyout gaps over 25%; a page that is not US PvE Alliance (realm 438096, house 2) is refused. Exit codes: 0 ok (including flagged gaps and items missing from the prices file); 2 fetch, parse, or wrong-house failure
- `waypoint/day_diff.py` — T-002 item 3: `day_diff` against the newest earlier ok snapshot in `--history` (default `--out`); live flow: save the PC bundle's stdout and run `python3 -m waypoint.daily_snapshot --date D --pc-json <file> --prices <cache>`
- `waypoint/inventory.py` — full bags / bank / mail / auctions item counts and equipped gear for the roster characters, from Mastercraft (`MastercraftDB.inv`, `.gear`) and EllesmereUIBags_Alts (`EllesmereUIBagsAltsDB`) SavedVariables; Mastercraft first per place, EllesmereUIBags_Alts fills unscanned places and is the only auctions source; differing counts are listed as `disagreements` with both scan times and which is newer (tracked items such as Rugged Leather never truncated); only roster characters are parsed, a problem in EllesmereUIBags_Alts is a warning, and rows whose DB owner is not the owner are dropped before any file is written. Format `waypoint-inventory` v1 (`contract/v1/inventory.schema.json`; the daily snapshot v3 is unchanged). PC: `waypoint-pc.zip --inventory --input <WTF/Account/<ACCOUNT>>` (JSON to stdout, writes nothing, no GUIDs). Box: `python3 -m waypoint.inventory --date D --pc-json <file>` writes `snapshots/inventory/<date>.json` and appends one `pc-inventory` snapshots row per owner character (insert-only; never guildmates; exit 3 = file kept, DB append failed)
- `waypoint/itemdb.py` — Forever item data: warcraft-forever connector records in `data/gear/items-forever.json` first, then stats computed from the Forever client tables the connector is built from (`python3 -m waypoint.itemdb --build-cache`, once per build in `config/gear.json`; cache in `cache/gear/`, gitignored). Downloading from wago.tools was approved by the owner on 2026-11-25 12:26 CT (`client_tables_download.approved` / `approved_by` in `config/gear.json`; set to false to turn it off). The computed values matched the connector on all 161 exported items (same stat ids compared; effect stats dropped by both) on 25 Nov 2026. `--missing IDS` lists ids to fetch with the connector; `--merge-connector FILE` stores its answer
- `waypoint/gear_upgrades.py` — per-slot upgrade suggestions: `python3 -m waypoint.gear_upgrades --date D --fetch-ah --lines`. Equipped gear from the Blizzard API pull (level 10+) or the inventory file; candidates from the character's bags / bank / mail, us-111 AH listings (priced into `cache/ah/us-111-gear.json`, separate from the main price pull) and `data/gear/reward_candidates.json`; per-spec stat weights in `config/gear.json` (estimates, printed as `est.`; weapon DPS, armor, trinkets and relics are not scored, weapons are skipped for physical specs and labeled stats-only otherwise); proficiency from Forever client data. No suggestions for unknown gear or slots with unknown stats; per slot a swap that keeps every set bonus wins. Also prints goal lines from `config/tracked_items.json` (`Rugged Leather banked: N / 600` with bank scan date, stale flag and addon disagreements). An AH refresh failure is a note, not a failure. Output `reports/gear/<date>.json` (gitignored; deleted after 30 days by the Blizzard pull's cleanup)
- `waypoint/lockouts.py` — T-009 raid lockout source probe: `python3 -m waypoint.lockouts --raw raw/blizzard-api/<date> [--db waypoint.db] [--reset-start "YYYY-MM-DD HH:MM"]` classifies each owner character's saved `encounters/raids` response offline (no network, no tokens) as `unavailable` (with a reason; Forever answers links-only today), `no_lockout`, or `locked`, and appends one `weekly_status` row per character (`item='raid_lockouts'`, insert-only). `--reset-start` must be a cited reset in CT and the pull must fall inside that week. Exit 2 = bad input or refused path, 3 = DB append failed. The companion export summarizes it as `weekly_items.lockouts` (`no_writer` / `unavailable` / `no_lockout` / `locked`); see `team/tickets/T-009-lockout-source-probe.md`
- `scripts/vendor_recipes_report.py` — LED-48 missing vendor recipes (Tailoring, Enchanting) for one of the owner's alts, box only, advice only: `python3 scripts/vendor_recipes_report.py --pull-dir raw/blizzard-api/<day> --alt <slug> --faction Alliance|Horde [--zone Z] [--nearby Z ...] [--catalog FILE] [--roster FILE] [--now ISO]`. Read-only and offline (no network, writes no file): the alt must be on the roster; known recipes come from the dated Blizzard pull only when its `summary.json` confirms the alt's professions fetch (otherwise listed as unavailable, never "knows none"); vendors come from the local QuestieDB catalog (default `cache/questiedb/<pin>/recipe-sources.json`, built by `waypoint/questie_recipes.py`, gitignored; no QuestieDB data is committed). Inputs are read by `scripts/vendor_recipes_inputs.py`, matching is the pure `waypoint/vendor_recipes.py`. No `--zone` means zone unknown, nothing listed. Exit codes: 0 with one Markdown section on stdout (UTF-8, at most 16,384 bytes); 2 with one fixed `vendor_recipes_report: FAILED: ...` stderr line for bad input, a refused path, or a section that could not be written
- `dist-pc/` — read-only PC bundle of the same snapshot (`waypoint-pc.zip`, run command + sha256 in `dist-pc/README.md`); rebuild with `python3 scripts/build_pc_bundle.py`

Live data (`waypoint.db`, `raw/`, `history/`) stays on the bot's box and is gitignored. Kitguide App and Forever-Addon-Steward live on the player's PC; this repo only points at them.

## Run the Blizzard pull

First time on a fresh checkout, create an empty database from the schema (it never ships with rows):

```bash
sqlite3 waypoint.db < db/schema.sql
```

Exit status is non-zero when no character could be pulled or any pull failed with something other than a 404.

Needs a Blizzard developer client (client-credentials grant). Export the id and secret in the environment; never put them in a file in this repo.

```bash
export BLIZZARD_CLIENT_ID="…"
export BLIZZARD_CLIENT_SECRET="…"
pip install requests   # first time
python3 scripts/blizzard_pull.py
```

The guild and roster calls need the guild's slug, which this public repo does not hold: set `WAYPOINT_GUILD_SLUG`, or copy `config/guild.local.json.example` to `config/guild.local.json` (gitignored) and fill in `{"slug": "..."}`. The environment variable wins. With neither, the pull skips the guild (summary.json: `"reason": "not configured"`) and still pulls characters. The slug is never printed.

Optional: pass character slugs to limit the pull, `--no-db` to skip database writes, or `--date YYYY-MM-DD` to name the raw folder.

Output goes to `raw/blizzard-api/<date>/` (gitignored) and, unless `--no-db` is set, new rows in `waypoint.db` with `source='blizzard-api'`. The script never prints, logs, or stores the secret or the access token.

Characters under level 10 return 404. That is expected on Forever.


## Kitguide App file exchange

Kitguide Data and Kitguide App share a versioned file contract in `contract/v1/` (JSON Schemas for `waypoint-suggestions`, `feature-owner-map`, `feature-plan-proposals`, and `addon-checks`). See `contract/v1/README.md` for the rules, limits, and ambiguities resolved for the matching Kitguide App import.

The player exports a feature plan from Kitguide App and drops the file where this repo can read it. Optionally, this repo may read the app's local folder at `$env:LOCALAPPDATA\io.kitguide.desktop` (`C:\Users\<user>\AppData\Local\io.kitguide.desktop`; the older `io.addonwell.desktop` is the fallback) read-only (never a write, never credential files, never the WoW folder). Then:

```bash
python3 scripts/addonwell_export.py
```

Output goes to `exchange/outbox/<date>/` on the bot's box (gitignored). Commit-worthy examples live in `contract/v1/examples/`. The player imports the proposal file in Kitguide App and accepts items in the existing draft review. Suggested addons only open the normal Install flow. Installs stay the player's click. This repo never writes on the PC.

Until a plan export exists, `expect_before` is null (new features). Real conflict checks start after the first export. Wayfarer / Emberkeep is seeded as a protected feature and is never proposed for change after that.

## Tests

Offline, no network, no secrets, never touches the live `waypoint.db`:

```bash
python3 -m unittest discover -s tests
```

CI (`.github/workflows/tests.yml`) runs the same suite on Ubuntu (`unittest`) and Windows (`unittest-windows`), both with Python 3.12, for every push and PR to `build/integration` and `main`, after installing the pinned `requests==2.34.2` and `jsonschema==4.26.0` from `.github/ci-requirements.txt`; see the repo's Actions tab or the PR checks.

Contract tests also use the `jsonschema` package when it is installed (`pip install jsonschema`). They still run without it, using the built-in validator in `scripts/addonwell_export.py`.

On the box, run the suite with the test venv so the schema tests run instead of skipping (the system Python is PEP 668 managed):

```sh
python3 -m venv --system-site-packages /workspace/venvs/waypoint-test   # once
/workspace/venvs/waypoint-test/bin/pip install jsonschema               # once
/workspace/venvs/waypoint-test/bin/python -m unittest discover -s tests
```

The PC bundle never needs jsonschema: `waypoint/schema_check.py` falls back to its stdlib validator, and `JsonSchemaAgreement` checks the two agree. Tests clear `WAYPOINT_AH_PRICES`, `WAYPOINT_SNAPSHOT_DIR` and `WAYPOINT_SV_DIR` and never read the live `snapshots/`.

For a live dry run that cannot write to the database, add `--no-db` (it opens `waypoint.db` read-only, or skips it if missing).

## Slice guard (KG-02a, D-015 churn core; KG-02b, state vs git; KG-02c, packet, legacy names, restarts, inputs; KG-02d, amended D-015)

Orchestrators run this before every write, review and fixup dispatch, and before every push (to a slice branch or to `build/integration`):

```sh
python3 scripts/slice_guard.py check --slice-dir runs/slices/<ID> --repo <worktree> --phase write|review|fixup|push [--now ISO-with-offset] [--json]
python3 scripts/slice_guard.py state ...same arguments...   # same evaluation and exit code, writes nothing
```

It counts "Request changes" as the larger of the `review-<N>.txt` verdicts and the `record.json` `review_findings` entries, and measures real minutes (UTC) since the first valid `write start` line of `invocations.txt` (America/Chicago). Inputs are written by our own scripts, so the guard whitelists exact grammars instead of guessing what a line "looks like" (the full grammars are in the script):

- `invocations.txt`: every non-empty line must be one of `write start D[ Z][ HEAD=<hex>]`, `fixup<N> start D[ Z][ HEAD=<hex>][ (note)]`, `write|fixup<N> exit=<code> HH:MM:SS[ HEAD=<hex>][ (note)]`, `write|fixup<N> committed <hex>[ HH:MM:SS][ (note)]`, `review <N> <hex> start D[ Z][ (note)]`, `review <N> exit=<code> HH:MM:SS[ (note)]`, `preflight ok`, `preflight D[ Z] ...` or a `# ...` note (D = `YYYY-MM-DD HH:MM:SS`, Z = `CST|CDT`). Anything else is `INVOCATIONS_UNPARSEABLE` with its line number, as is a time that does not exist in Chicago or carries the wrong label (`CDT` in December; in the repeated fall-back hour `CDT` is the first pass, `CST` the second, unlabelled the first). A bad line never hides the clock: elapsed still runs from the first valid write start, so a due churn-time warning still appears. Elapsed minutes are unrounded (89.9833 is not displayed as 90.0).
- `review-<N>.txt`: the first non-empty line must be exactly `reviewed: <base>..<candidate>` (both commits in `--repo`) and no other line may be a `reviewed:` line; the last non-empty line must be `Verdict: Approve` or `Verdict: Request changes` (any case, optional `> `, balanced `**`/`__`/`_` around the label, the value or the whole line, at most one trailing `.`) and no other line may fit that grammar. Body prose is not read. Anything else is `REVIEW_UNPARSEABLE` and the file counts as Request changes. Valid names are `review-<N>.txt` (reviews are ordered by N, so `review-10.txt` is after `review-2.txt`) and, since KG-02c, the legacy `review-<7-40 hex>.txt` (see below); any other `.txt` whose leading letters are `review...` in any case or a near typo of it (`reveiw-4.txt`, `review_4.txt`, `review-final.txt`, `Review-2.TXT`) is `REVIEW_UNPARSEABLE` and still counts. `.log` files and `preview-*` are ignored. A reviewed range that is empty (`HEAD..HEAD`) or whose base is not an ancestor of its candidate is also `REVIEW_UNPARSEABLE` (KG-02b uses that code, not a new one).
- `record.json`: every `review_findings` entry must be an object whose `verdict` fits the same value grammar and whose `candidate_sha` names a commit in `--repo`; a parsed Request changes counts even in an entry that is otherwise refused.

Binding D-015 is the short form in KITGUIDE §8 (amended 2026-12-03 12:41 PM CT and 2026-12-04 2:39 AM CT). The slice guard still encodes the 2026-12-02 rail: no review-pass cap and no hard stop on count or time alone. 5 Request changes or 90 minutes since write start are non-blocking warnings (`CHURN_REVIEWS`, `CHURN_TIME`) on every phase; they never change the exit code by themselves and never write `hard-stop-card.json`. 3 Request changes and no non-empty Fable and Astra evidence (`troubleshoot-fable.md` or `fable.md`, and `troubleshoot-astra.md` or `astra.md`) is exit 3 `FABLE_ASTRA_REQUIRED` (write/fixup only). Recurrence detection is not in this slice (a later optional slice may read structured `record.json` entries, not review markdown). 2 restarts still need a non-empty `diagnosis.md` (`DIAGNOSE_REQUIRED`, write/fixup). A `churn_override` with a non-empty string `approved_by`, ISO `approved_at` with an offset and integer `extra_reviews` / `extra_minutes` >= 0 is still validated if present, but it cannot raise a cap that no longer exists; every other shape is `OVERRIDE_INVALID`. Every other problem is exit 2 with a coded refusal (the list is in the script): the guard fails closed, so a null or malformed `review_findings` entry or a non-strict `record.json` is refused, never skipped. It writes only `guard-state.json`, via temp file and rename, and nothing at all if the slice dir is inside the repo (`SLICE_DIR_IN_REPO`); if `check` cannot write it (slice dir missing or unwritable, no usable temp file name after 16 tries, a failed write or rename) the output carries `GUARD_STATE_UNWRITABLE` with every other refusal (exit 2, even when `FABLE_ASTRA_REQUIRED` or `DIAGNOSE_REQUIRED` is also due: a state the guard could not record is never a process gate), nothing is partly written and the temp file is removed; git is only asked `rev-parse`, `merge-base`, `status`, `rev-list` and `cat-file` (any other verb is a programming error). The guard never writes inside the `--repo` worktree or its git dirs; slice dirs elsewhere (including untracked folders of other checkouts) are allowed. In `--phase write`, a missing write start is refused (`WRITE_START_MISSING`) once a review file exists or any line other than `preflight ...` / `# ...` is logged.

State vs git (KG-02b). Every SHA the guard compares is computed from git first; `record.json` values are only compared, never trusted. The state reports `head_sha`, `branch` (null when detached), `dirty` (`git status --porcelain --untracked-files=all`, so untracked files count), the packet `base_sha`, `base_is_ancestor`, `commits_since_base`, `last_verdict` and `approve_on_head`. A git query the state depends on that fails (any nonzero exit except `rev-parse` 1 = unknown SHA and `merge-base` 1 = not an ancestor), or a repo with no HEAD commit, is `REPO_UNREADABLE` in every phase and nothing is written: a failed `git status` is never "clean". Checks, in every phase unless noted:

- `packet.md` must exist (`NO_PACKET`) and have one `Base SHA:` field value that starts with a 7-40 hex SHA naming exactly one commit (`BASE_UNRESOLVED`), which must be HEAD or an ancestor of it (`BASE_NOT_ANCESTOR`). Short and full SHAs that name the same commit are equal everywhere.
- `record.json`: `base_sha`, if present, must be the packet base (`RECORD_BASE_MISMATCH`); in review/fixup/push `candidate_sha` must be HEAD, and missing or null is a mismatch (`RECORD_CANDIDATE_MISMATCH`); `reviewed_sha`, if not null, must be the candidate of an Approve review of exactly `<packet base>..<reviewed_sha>` (`RECORD_REVIEWED_UNAPPROVED`).
- A review of `<packet base>..<candidate>` whose candidate is neither HEAD nor an ancestor of HEAD is `HISTORY_REWRITTEN`. Reviews of another base (an earlier generation) are kept for D-015 but never approve the current HEAD.
- `--phase push` also needs a write start (`WRITE_START_MISSING`), a clean tree (`DIRTY_TREE`), the last review by N to be Approve of exactly `<packet base>..HEAD` (`PUSH_NOT_APPROVED`), and `tested_sha` to be HEAD, where missing or null is a mismatch (`TESTED_SHA_MISMATCH`). Churn warnings still appear on push; the Fable+Astra and diagnose gates do not.

KG-02c, in every phase:

- Packet completeness. `packet.md` needs the headings `Goal`, `Acceptance`, `Files claimed`, `Forbidden paths`, `Invariant worksheet` and `Edge cases`, each with content, plus the fields `Base SHA`, `Models` and `Test commands` (`Name: value` lines; `Models` and `Test commands` may instead be a heading with content). A heading must match exactly: any `#` level, case-insensitive, trimmed, one optional trailing `:` (`## Goalpost` is not Goal). Headings and fields inside ``` / ~~~ code fences are ignored, but fenced commands count as a section's content. Subsection headings and a bare list marker (`-`, `*`, `+`) are not content. The Invariant worksheet needs a pipe table with at least one data row after its `|---|` separator (a heading line is never a row). Anything missing or empty is `PACKET_INCOMPLETE` (the state lists `packet_missing`); a required field or section given twice with different values is `PACKET_AMBIGUOUS` (two different `Base SHA:` values are also `BASE_UNRESOLVED`).
- KITGUIDE pin: deferred. A packet `KITGUIDE: <path> sha256=<hex>` (or `KITGUIDE sha256: <hex>`) line is copied into the state (`kitguide_path`, `kitguide_sha256`) for display only. The guard never refuses on it and never reads a KITGUIDE file; `kitguide_pin()` is the marked stub where the `KITGUIDE_MISMATCH` check lands once `KITGUIDE.md` is committed.
- Legacy review names. `review-<7-40 hex>.txt` names the candidate. Without any `reviewed:` line only that candidate is known: no base is guessed, so it gets no range check and cannot approve a push or a `reviewed_sha` on its own; with one, the header must name that commit as candidate. A name that names no commit is `REVIEW_UNPARSEABLE`. A slice dir mixing `review-<N>.txt` and `review-<sha>.txt` is `REVIEW_ORDER_AMBIGUOUS` and nothing is the last review. A legacy-only folder is ordered by candidate depth, and `approve_on_head` needs every review of HEAD to be Approve of exactly `<packet base>..HEAD` (two reviews of one commit cannot be ordered). The state reports `review_scheme` (`numbered`, `legacy` or `mixed`).
- Restarts. `restarts` = distinct resolved review bases - 1. At 2 restarts with no non-empty `diagnosis.md`, write/fixup get `DIAGNOSE_REQUIRED` (exit 3). 3 Request changes instead require non-empty Fable and Astra evidence (write/fixup). A restart never hard-stops on its own.
- Inputs (`packet.md`, `record.json`, `invocations.txt`, `diagnosis.md`, Fable/Astra evidence files, review files). A path that exists but cannot be read as a regular UTF-8 file (dangling symlink, directory, FIFO, device, no permission) is that file's own refusal (`NO_PACKET`, `RECORD_UNREADABLE`, `INVOCATIONS_UNPARSEABLE`, `REVIEW_UNPARSEABLE`), never "absent". An unreadable `diagnosis.md` is `DIAGNOSIS_UNREADABLE` in every phase and is not a diagnosis, so a due diagnose still fires; a missing one is just "no diagnosis". An unreadable Fable or Astra evidence file is `EVIDENCE_UNREADABLE` in every phase and is not evidence, so a due Fable+Astra gate still fires; a missing one is just "no evidence". An input that is a symlink whose real path is inside the `--repo` worktree or its git dirs is `INPUT_SYMLINK_IN_REPO`, and nothing is written. Symlinks elsewhere are read normally. Outputs are still written via temp file and rename. Hard-linked inputs are not detected.
- DST. Times are still subtracted in UTC. In the repeated 01:00-02:00 hour on fall-back day (2026-11-01), `CST` picks the later pass and `CDT` the earlier. On spring-forward day (2026-03-08), `02:30` does not exist and is refused, and so is a label that disagrees with the wall time.
- Deferred: older free-form `invocations.txt` dialects (`commit ...`, `pc gate ...`, `review N verdict: ...`) are not accepted yet. Like every unknown line they stay `INVOCATIONS_UNPARSEABLE`.

## Companion export

`python3 scripts/export_companion.py` writes a deterministic JSON read model to `companion/latest.json` (gitignored). The schema is `companion/schema/v3.json`. The daily pull writes this file after it commits. See `companion/README.md`.

Guildmates are stored with name and ids, level, class, professions, last login, item level, and Onyxia attunement progress only. Guildmate data passes a closed public-data shape gate (`waypoint/guildmate_fields.py`: only named fields survive, unknown keys and wrong-typed values are dropped) in the pull report, raw files, stored snapshot rows and journey output, and cleanup strips leftover guildmate detail. The pull fetches completed quests for them solely to score the Onyxia chain; the rest of the quest list is discarded and is not written to raw files or the database. Attunement quest ids live in `scripts/onyxia_attunement.py` and are currently unverified Forever ids (Classic ids, plus Forever community id 98325 for Blood and Thunder).


## Official Forever news (T-006)

`waypoint/news_feed.py` polls Blizzard's public Forever news feed (`news.blizzard.com/en-us/api/news/blizzard?feedCxpProductIds[]=world-of-warcraft-forever`, no sign-in, no key) into `news_seen`.

- **Page 1 only.** Each poll makes one request and reads the newest 24 items. The feed ignores offset parameters, so there is no paging. The feed's `hasNextPage` (true every day today) appears only as the `has_next_page` field in the `poll` and `seed` output; there is no warning.
- **Forever only.** An item is stored only if its title or summary names the game: "WoW: Forever", "WoW Forever", "World of Warcraft®: Forever", "WoW – Forever" and similar.
- **Official URLs only.** The stored url is the item's `newsUrl`, and only if it is https on exactly `news.blizzard.com` or `worldofwarcraft.blizzard.com`, with no userinfo, port, whitespace or backslash.
- **One row per version.** An item's identity is Blizzard's numeric `newsId` (the url if there is none), kept as the prefix of `content_hash` (`news:<newsId>#<sha256>`; no schema change). The sha covers url, title, summary (whitespace-collapsed) and `lastUpdated`, so the hotfixes article, which grows in place and may change its dated slug, gets a new row for every new version, and `unreported` marks it `is_update: true`. An identical re-poll or a whitespace-only change adds nothing.
- **New rows are unreported.** The poller writes `reported_at` as NULL on purpose. The column's default would stamp the current time, so a row someone appends by hand looks already reported.

What the 5 PM digest routine should run:

```bash
python3 -m waypoint.news_feed poll --db waypoint.db        # JSON counts on stdout
python3 -m waypoint.news_feed unreported --db waypoint.db  # JSON rows in publish order; prints nothing if nothing new
# write the digest from those rows only (cite each row's url), then:
python3 -m waypoint.news_feed mark-reported --db waypoint.db --ids <ids from unreported>
```

If `unreported` prints nothing, send nothing. The routine should stop appending to `news_seen` itself; the script owns official rows. Running `mark-reported` again on ids that are already reported exits 0 and changes nothing. Unknown or non-official ids exit 2 and change nothing.

First run: `python3 -m waypoint.news_feed seed --db waypoint.db` polls page 1 and marks every current feed item reported without listing it, so the first digest skips the backlog. Running it again changes nothing.

Any error exits 2 with a `news_feed:` line on stderr: a missing `--db` file (it is never created), an empty or oversized feed (over 2 MB), an unparsable URL, a redirect off the official host, bad `--ids` or bad `--now`. Podcasts and livestream transcripts are still the routine's own job.

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE); NOTICE explains which third-party material is not covered.
