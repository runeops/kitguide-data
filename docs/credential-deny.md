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
`daily_snapshot.InputCredentialDenied` (an `InputRefused`) and `toc_reader.TocCredentialDenied` (a
`TocError`). The shared check runs before every older name guard, so a name both match is refused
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
| `tracked_items.load` / `load_characters` | a caller-named config file | n/a |
| `inventory.latest` (box: gear_upgrades, raid_readiness) | the inventory folder, before it is listed; each dated file, before it is opened | refused (never skipped like an unusable file) |
| `toc_reader` (file, addon, scan) | the scanned directory, each addon folder, the folder holding a TOC, the TOC (the given path before the `..` rule, the resolved path after it) | scan entry: counted in `skipped_entries` like a plain file, never stat'ed or read; TOC candidate: refused |
| `scripts/addonwell_export.py` | `--catalog`, `--collection`, `--plan`, `--trends`; with no `--collection`, the `pc/` folder before it is listed, then the newest `pc/addonwell-collection-*.json` before it is opened | refused |

Not a PC reader: `sv_characters` (only transforms parsed tables; a test checks it has no file
I/O). Box-side modules that read only repo, cache or database files, or the network, are listed
in the slice notes.
