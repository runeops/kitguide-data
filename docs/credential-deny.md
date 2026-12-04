# Credential path deny check (`waypoint/path_deny.py`)

KITGUIDE §3 hard rule 3: agents never open credential, token or config files. Every reader that
opens or lists files that can sit under Nathan's PC folders (the WoW `_forever_` folder,
Forever-Addon-Steward, Addonwell's app-data folder) runs one shared check before it stats, lists
or opens anything. Stdlib only, Python 3.11+, Windows and Linux.

## Rule

`check_path(path, what=...)` judges two paths: the path as given and its resolved full path
(`os.path.realpath`, which follows symlinks and Windows junctions). Each is split on both `/` and
`\` on every OS (drive and UNC prefixes become ordinary components: `\\server\share\x` gives
`server`, `share`, `x`; empty parts are skipped). The path is refused when any component,
casefolded:

- **equals** one of `.codex`, `auth.json`, `.sandbox-secrets`, `cap_sid`, `config.wtf`,
  `config-cache.wtf`, `credentials.json` (`DENY_NAMES`). A component is also compared the way
  Win32 opens it: trailing dots and spaces stripped (`Config.wtf.` opens `Config.wtf`) and only
  the part before an NTFS stream suffix (`auth.json:x` is a stream of `auth.json`); or
- **contains** `token` (`DENY_SUBSTRINGS`): `token.json`, `my_tokens`, `TokenCache`, `ACCESS_TOKEN`.

The given path is judged first, with no file system call at all; only then is it resolved. A path
that cannot be resolved (`realpath` raises) is refused too (fail closed).

Allowed near misses (tested in `tests/test_path_deny.py`): `codex`, `.codex2`, `codex.lua`,
`auth.json.md`, `auth_json`, `Configs`, `config.wtf.lua`, `config.wtf.bak`, `configwtf`,
`credentials.json.example`, `credential.json`, `secrets`, `cap_sid.txt`, `sandbox-secrets`,
`tok-en`, `t0ken`, `tok_en`.

Broader lists stay in force on top: `daily_snapshot.check_input_path` (used by every box CLI's
path flags and by the PC entry points) runs this check first, then its own substring list on the
given path (`config.wtf`, `config-cache.wtf`, `auth.json`, `cap_sid`, `.sandbox-secrets`, `.codex`,
`token`, `secret`, `credential`), so it still refuses `credential.json` or a `secrets` folder.
`lua_sv.FORBIDDEN_NAMES` is now `path_deny.DENY_NAMES` (a superset of the old five names).

## Status

A refusal raises `CredentialPathDenied` (a `ValueError`; `code` = `CREDENTIAL_PATH_DENIED`,
`rule`, `resolved`). Its message is

    refusing <what>: CREDENTIAL_PATH_DENIED: a path component equals .codex
    refusing <what>: CREDENTIAL_PATH_DENIED: a path component contains token (in the resolved full path)

`<what>` is a flag or a role (`--input`, `SavedVariables file`, `the TOC file`), never the path,
and nothing is read from the file. Readers with their own error type raise a subclass of both, so
existing handling holds: `lua_sv.CredentialFileRefused` (a `SavedVariablesError`),
`daily_snapshot.InputCredentialDenied` (an `InputRefused`), `toc_reader.TocCredentialDenied` (a
`TocError`), `tracked_items.TrackedConfigDenied` (a `TrackedConfigError`), `ah_writs.WritsDataDenied`,
`schema_check.SchemaPathDenied`, `ah_prices.PricesDenied` / `DbDenied`, `day_diff.DiffDenied`,
`import_snapshot.SnapshotImportDenied`, `lockouts.LockoutInputDenied` / `DbDenied`,
`news_feed.FeedPathDenied`, `raid_readiness.RaidReadinessDenied` and `bbb_crosscheck.CacheDenied`. The shared check runs before every older name guard, so a name both match is refused
with this status (`file auth.json` included); the older guards (`toc_reader`'s use of
`FORBIDDEN_NAMES`) stay only as backstops behind it. A path only `daily_snapshot`'s broader list
matches (`secret`, `credential`) keeps its own `InputRefused` refusal, without this status. A reader that turns unreadable
optional files into warnings re-raises `CredentialPathDenied`, so a denial is never only a warning.
Every CLI exits 2 with its usual prefix (`daily_snapshot: FAILED`, `waypoint-pc: FAILED`,
`waypoint-pc --inventory: FAILED`, `waypoint-pc --addons: FAILED`, `REFUSED (exit 2)` for
`scripts/toc_reader.py`, `addonwell_export: REFUSED (exit 2)`).

## Where it runs

| Reader | Checked before any stat, listing or open | A denied child |
|---|---|---|
| `lua_sv.read_capped`, `lua_sv.parse_file` | the file | n/a |
| `daily_snapshot.check_input_path` (every path flag of daily_snapshot, inventory, addon_integrations, lockouts, source_health, raid_readiness, import_snapshot, gear_upgrades, blizzard_pull) | the path | n/a |
| `daily_snapshot.read_input` | `--input`, `SavedVariables/`, each SV file | refused |
| `wayscribe.find_journals` / `read_for_characters` | `--input`; each tracked character folder, its `SavedVariables/` and `Wayscribe.lua` | realm-level entry: skipped (never stat'ed or listed), like `SavedVariables` and `*.wtf`; tracked character path: refused |
| `inventory.read_input` | `--input`, `SavedVariables/`, each SV file | refused (never a `crosscheck_unreadable` warning) |
| `addon_integrations` (`_account_docs`, `_char_docs`, `_open_sv`) | `--input`, `SavedVariables/`, each account file; tracked character folders and files | realm-level entry: skipped, like `SavedVariables` and `*.wtf`; anything on the way to a file: refused (never a warning) |
| `tracked_items.load` / `load_characters` (and `roster.load` / `load_details`) | the caller-named config file, else the default `config/tracked_*.json`, else the bundled copy's path (the package folder or the path inside the PC zip, via `path_deny.bundled_data`) | n/a |
| `addon_integrations.load_addon_config` (called by `build()` and `load_doc`) | each config candidate (the caller's, then `config/addon_integrations.json`), then the bundled copy's path | refused (never a fall-through to the next candidate) |
| `ah_writs.load_writs`, `schema_check.load_schema` | the default repo file (`research/...`, `contract/...`), then the bundled copy's path | n/a |
| `daily_snapshot._companion` | `scripts/export_companion.py` before it is imported | n/a |
| `inventory.latest` (box: gear_upgrades, raid_readiness) | the inventory folder, before it is listed; each dated file, before it is opened | refused (never skipped like an unusable file) |
| `toc_reader` (file, addon, scan) | the scanned directory, each addon folder, the folder holding a TOC, the TOC (the given path before the `..` rule, the resolved path after it); each scan entry and each TOC candidate on its resolved full path, before its lstat | scan entry with a denied NAME: counted in `skipped_entries` like a plain file, never stat'ed or read; scan entry or TOC candidate with a clean name that RESOLVES into a denied path: refused with `CREDENTIAL_PATH_DENIED` and the rule (not as a mere link); TOC candidate with a denied name: refused |
| `scripts/addonwell_export.py` | `--catalog`, `--collection`, `--plan`, `--trends`; with no `--collection`, the `pc/` folder before it is listed, then the newest `pc/addonwell-collection-*.json` before it is opened | refused |

Not a PC reader: `sv_characters` (only transforms parsed tables; a test checks it has no file
I/O).

## Read-path audit (every module that reads files)

Every read (open, stat/lstat/isfile/isdir/exists/getsize/getmtime, listdir/scandir/glob, sqlite
connect, `pkgutil.get_data`, `spec_from_file_location`) of a caller-supplied, default or derived
path runs the check first, given and resolved, including defaults inside the repo and the path a
bundled copy is read from. A refusal is never turned into a warning, a note or a silent fallback.
`tests/test_read_path_audit.py` covers every row with a clean name ("tracked_items.json",
"Mastercraft.lua", "Foo.toc", a clean folder) that is a symlink into `.codex/`, a `tokens` folder or
a file named `auth.json`, and asserts nothing under the target is touched;
`AuditTableIsComplete` fails when a module that reads files is missing here. The per-site table is
in the slice notes ("Fix round 2: read-path audit").

| Module | Status |
|---|---|
| `waypoint/lua_sv.py`, `waypoint/daily_snapshot.py`, `waypoint/wayscribe.py`, `waypoint/inventory.py`, `waypoint/addon_integrations.py`, `waypoint/tracked_items.py`, `waypoint/toc_reader.py`, `waypoint/ah_writs.py`, `waypoint/schema_check.py` | PC bundle / PC readers: every read guarded (table above), defaults and bundled copies included; box-side reads in them too (`--pc-json`, `--out` folder and the previous report read to compare, `--db`) |
| `waypoint/ah_prices.py`, `waypoint/day_diff.py`, `waypoint/gear_upgrades.py`, `waypoint/import_snapshot.py`, `waypoint/itemdb.py`, `waypoint/leather_prices.py`, `waypoint/lockouts.py`, `waypoint/news_feed.py`, `waypoint/raid_readiness.py`, `waypoint/source_health.py` | box only (not in the zip): every read function checks its path (prices file, database, history folder and files, raw pull files, cache and client tables, connector export, `--snapshot`, `--from-file`, `--changes-dir` children, default roster, collector script, schema folder, `--out` report read to compare, the attunement script) |
| `scripts/addonwell_export.py` | every input (and `load_json` / `sha256_file` / `load_trends` themselves) |
| `scripts/bbb_crosscheck.py` | `--prices` (via `ah_prices.load_prices`), each cached item page under `--cache-dir` |
| `scripts/export_companion.py` | `--db` (exit 2), the attunement script before it is imported |
| `scripts/blizzard_pull.py` | `--tracked-characters` and the default roster (via `tracked_items`), the companion script before it is imported; the rest are its own output tree and database under the repo root (`raw/blizzard-api/`, `reports/gear/`, `waypoint.db`; network data, never a PC folder): not changed |
| `scripts/toc_reader.py` | a wrapper of `waypoint/toc_reader.py` |
| `scripts/build_pc_bundle.py`, `scripts/contract_digest.py`, `scripts/slice_guard.py`, `scripts/write_snapshots.py` | repo / slice tooling over fixed repo files, git output and slice folders on the box (and a one-shot historical import on the box database): never a PC folder, never a caller path under Nathan's folders; not changed (`contract_digest` and `slice_guard` refuse links on their own) |
| `scripts/pc/source-health-collect.ps1` | PowerShell on the PC: its own broader substring check; a full-path parity check is a backlog slice |
