# Addon checks writer (KGD-C8)

`waypoint/addon_checks.py` (CLI `scripts/addon_checks.py`) writes one `addon-checks` v1 document (`contract/v1/addon-checks.schema.json`, vendored by the App) with one `presence` check per distinct owner addon in the feature catalog. It answers one question per owner: are the folders the catalog names actually installed? Evidence is what you hand it: an `addon-toc` scan (C7, `docs/toc-reader.md`) and/or an Addonwell collection export. Without evidence the answer is `unknown`, never 0 and never false (KITGUIDE §3 rule 10).

Stdlib only, Python 3.11 or newer, Windows and Linux. Box-side: not in the PC bundle. Nothing is ever written to a WoW folder (`--out` there refuses: see [Never in a WoW folder](#never-in-a-wow-folder)); inputs are read where they sit, never changed. On the PC they come only from the folders the coach MODULE §3 allowlist names (the WoW `_forever_` folder, Forever-Addon-Steward and the Kitguide app-data folder); the writer itself refuses credential, token and config paths through the shared check ([Credential paths](#credential-paths)) but does not enforce that folder list. The scan is read from a file the C7 reader produced.

## Usage

```
python3 scripts/toc_reader.py scan <AddOns dir> > scan.json        # C7: the folder evidence
python3 scripts/addon_checks.py --generated-at 2026-12-03T23:40:00Z \
    [--catalog contract/v1/seed/feature-catalog.json] \
    [--toc-scan scan.json] [--collection pc/addonwell-collection-<date>.json] \
    [--out exchange/outbox/<date>/addon-checks.json]
```

- `--generated-at` is required (ISO-8601 UTC: `Z`, `+00:00` or `-00:00`, optional fraction). There is no wall clock: the same inputs and the same stamp give the same bytes.
- `--catalog` defaults to `contract/v1/seed/feature-catalog.json`. There is no default scan or collection: every evidence file is named, so a run can be repeated.
- Without `--out` the document goes to stdout. With `--out`, stdout stays empty and one line on stderr says `wrote N checks (...)` or `unchanged, N checks (...); not rewritten`.
- Each option once; `--opt VALUE` or `--opt=VALUE`; a value starting with `-` is refused (write `./-name`). No positional arguments, no `-h`.

Library: `load_catalog(path)`, `load_toc_scan(path)`, `load_collection(path)`, `build_document(owners, generated_at=, scan=, collection=)`, `render(doc)` (bytes, validated), `write_output(path, data, inputs)`, `in_wow_folder(path)` and `wow_path_parts(path)` (the WoW-folder rule, below), `why_text(keys)`, `private_findings(text)` (the private-data detector, below), `main(argv)`, `cli()`. Every refusal raises `AddonChecksError` (`.problems`), except a credential path: `waypoint.guarded_fs.CredentialPathDenied`, which `main` turns into exit 2.

## Exit codes

| Exit | Meaning | stdout | `--out` |
|---|---|---|---|
| 0 | ok | the document (without `--out`), else nothing | written, or left byte-identical |
| 2 | refused | nothing; `REFUSED (exit 2): ...` on stderr | untouched |

Exit 1 is never used; an internal error is exit 2 without a traceback. A stdout or stderr flush that fails at shutdown is handled as in the TOC reader (`cli()`), so the exit is never 120.

## Checks

One check per distinct owner: owners with the same normalized url (`https://www.` = `https://`, case, trailing `/`) are one addon; an owner without a url (external, e.g. Wayfarer) is keyed by its name (casefolded). Features with `owner: null` are skipped.

| Field | Value |
|---|---|
| `id` | `presence.<slug of the owner name>` (ASCII lowercase, apostrophes dropped, other runs → `-`, at most 80 characters). Two owners with the same id refuse. |
| `kind` | `presence` |
| `addon` | the catalog owner as an addon reference (`addonwell_export.addon_ref`: url, name, folders, external) |
| `feature` | the owner's first feature key in sorted order |
| `character` | `*` |
| `expect` | `installed` |
| `observed`, `status`, `evidence` | below |
| `why` | a fixed template over the owner's sorted feature keys: `Owner of the quest_icons feature in the catalog.`, `Owner of the a, b and c features in the catalog.`, more than 5 keys: `Owner of the a, b, c, d and 3 more features in the catalog.` (at most 5 × 80-character keys: always under 500 characters, never clipped). No catalog free text (`reason`, the feature `name`) is ever copied into the output. |
| `deadline` | `null` |

Checks are sorted by `id`. Output is `json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=True)` plus `\n`, written as bytes, so `\n` on every OS.

## Status rules

| Evidence | Owner | `status` | `observed` |
|---|---|---|---|
| scan | every owner folder is listed in the scan | `pass` | `installed: N of N folders` (`(K by case-insensitive name)` when some matched only that way) |
| scan | any owner folder is absent | `fail` | `missing M of N folders: A, B, C and K more`: whole catalog folder names in catalog order, at most 3 and as many as fit 200 characters (the first always fits: 26 + 80 + 12), then `and K more` |
| collection, no scan | the owner's own publisher url is listed (normalized) | `pass` | `in Addonwell collection` |
| collection, no scan | not listed, listed by name only (another url or none), or external without a url | `unknown` | `unknown` |
| neither | any | `unknown` | `unknown` |

- **A scan decides.** A folder present in the scan with any record status counts as installed: `no_toc`, `no_selected_toc` and `toc_too_large` mean the folder exists but its TOC was not read. They are not hidden: the evidence counts them by status (`without a readable TOC: 1 no_toc`).
- **Folder names** are compared exactly first, then casefolded (Windows folder names are case-insensitive), and case-only matches are counted (`matched by case only: 1`; the scan's own spelling is never output). The C7 reader refuses two folders that differ only by case, and so does this writer for a scan document that has them.
- **Only the publisher url counts in a collection.** A row with the owner's name but another url may be a different project of the same name (a second "Questie"), so a name-only match is `unknown` and the evidence says `name matched but the publisher url did not`. An external owner without a url (Wayfarer) has nothing the collection can match: always `unknown` from the collection alone.
- **The collection never fails a check.** It lists only Addonwell-managed addons, not every installed folder, so "not listed" is `unknown`. When a scan and a collection are both given, the scan decides and the evidence adds whether the collection lists the owner.
- `fail` happens only when a scan was supplied and a folder is absent from it.

## Evidence

Built only from fixed phrases, counts, TOC status codes and the first 12 hex digits of the sha256 of each input file's bytes: never a path, a file name, a folder name or any other input text. The digest names the document that holds the per-folder detail (which folders, how they are spelled on disk). Parts are joined by `; `, zero-count parts are left out and the order is fixed:

```
scan:        addon-toc scan sha256:<12hex>; found F of N folders
             [; matched by case only: K]
             [; without a readable TOC: A no_toc, B no_selected_toc, C toc_too_large]
             [; addonwell-collection sha256:<12hex>: <code>]
collection:  addonwell-collection sha256:<12hex>; <code>; no addon-toc scan supplied
neither:     no evidence: no addon-toc scan or Addonwell collection supplied
<code>:      listed by url
           | name matched but the publisher url did not
           | name matched, external addon with no publisher url
           | not listed (external addon, not managed by Addonwell)
           | not listed (it lists only Addonwell-managed addons, not every installed folder)
```

Nothing is ever shortened. The longest possible evidence (32 folders of 80 characters, the schema's maxima, all matched by case only, all three unreadable statuses, the longest code) is 280 characters, under the schema's 300; the longest `observed` is 200, at its limit. A test computes both from the module and the schema. A field that would still be too long (a changed phrase) fails validation: exit 2, nothing written.

`generated_at` is when the checks were computed (the operator's "now"), not the age of the evidence, and neither input records when it was observed: a TOC record's `mtime_utc` is that TOC file's own age, not the scan's, and the collection export has no time field. Evidence age is a later slice (C8b).

## Inputs (refused with exit 2)

Each input is read once, after an `lstat`, with `O_NOFOLLOW` where it exists; the `fstat` must match the `lstat` (device, inode where known). Refused:

- a path that names or resolves into a credential, token or config location ([Credential paths](#credential-paths), checked before the `lstat`, never opened);
- a symlink or Windows reparse point, a directory or special file, a missing or unreadable file;
- larger than 1 MiB (catalog, collection) or 8 MiB (scan);
- not strict UTF-8 (one leading BOM is allowed), not JSON, not a JSON object, a duplicate key, `NaN`/`Infinity`;
- the wrong `format`, `schema_version` (the type counts: `"1"` is not `1`), `mode` or `game`, naming the expected value (a found `schema_version` is named when it is an integer from 0 to 9999, `expected 1, found 2`; any other found value only by its type and length): the scan must be `addon-toc` v1, `mode: scan`, and valid against `contract/v1/addon-toc.schema.json`; the collection must be `addonwell-collection` v1, `game: wow-forever`, with `addons` an array of objects that each have `name` and `url` ([Collection rows](#collection-rows));
- a catalog without a `features` array, a bad or repeated feature key, an owner that is not an object or null, owner fields of the wrong JSON type (`external`, when present, must be `true` or `false`: the string `"false"` refuses; `name` and `url` strings; `folders` an array of non-empty strings), an owner that fails the addon-reference rules (allowlisted https url unless external, name, folders), an owner with no folders, folders repeated or differing only by case, a folder name that is not a bare name (`/`, `\`, `..`, control characters; `toc_reader.name_problem`), or two features naming the same owner with different details;
- a catalog text the writer reads for an owned feature (feature key, feature `name`, `reason`, owner name, url, folders) that looks like private data (below). The feature `name` and `reason` are only checked, never copied to the output.

Every problem in the catalog is listed in one refusal.

### Credential paths

Every path an option names (`--catalog`, its default, `--toc-scan`, `--collection`, `--out`) reaches the file system only through `waypoint/guarded_fs.py` (the shared check, [docs/credential-deny.md](credential-deny.md) "Guarded file system"), with `what=` the option. Each call runs `path_deny.check_path` (the given path with no file-system call, then its resolved full path) before the real call, so a path that names or resolves into a credential, token or config location is refused before anything opens, stats or creates it: `.codex/` anywhere in the path, `auth.json`, `credentials.json`, `Config.wtf`, `config-cache.wtf`, `cap_sid`, `.sandbox-secrets`, a component containing `token`, `secret` or `credential`, a symlink or junction (of the file or of a folder above it) that resolves into one, or a path that cannot be resolved. This replaces the writer's own basename check (`lua_sv.FORBIDDEN_NAMES`, all of which `path_deny` covers).

| Step | Guarded call |
|---|---|
| read an input (and `--out` when comparing its bytes) | `lstat`, then `os_open` (`O_NOFOLLOW`); `fstat` and `read` use the descriptor |
| `--out`: the WoW-folder rule | `resolved` (parent, then path), `lexists` (the install markers) |
| `--out`: parent, target, temp file, replace | `stat` (parent), `lstat` (target), `mkstemp` (16 names at most, `O_CREAT` and `O_EXCL`, 0600 then the target's mode or 0644), `replace` |

The refusal is exit 2 with one stderr line naming the option and the rule, never the path: `REFUSED (exit 2): refusing --collection: CREDENTIAL_PATH_DENIED: a path component equals .codex; nothing written` (plus ` (in the resolved full path)` when the resolved path matched). Nothing is written; `--out` is untouched. The writer's own module and schema files are not user paths and are read as before: `scripts/addonwell_export.py` is loaded by file path in `_load_export` (one line of the later raw-call lint baseline), and the two schema files are read by `waypoint/schema_check.py` and `scripts/addonwell_export.py`.

### Collection rows

Every row of a collection's `addons` must be an object with both `name` and `url`, each a non-empty string that is not only whitespace (an Addonwell export always has both; every row of the 2026-11-23 snapshot does). A missing key, `null`, another type, `""` or a blank string refuses: `--collection: addons[3].url: expected a non-empty string, found null` (or `found nothing (the field is missing)`, `found a string (length 0)`), never the value, and every bad row is listed. So a row with only a matching url can no longer make a check `pass`. Surrounding spaces in a non-blank name are allowed (names are compared stripped and casefolded).

**No input value or path is ever printed.** A refusal names the option or input kind (`--catalog`, `--toc-scan`, `--collection`, `--out`, `--generated-at`, `argument 3`), the JSON field path (`features[4].owner.external`, `addons[2].folder`) and, for a catalog feature, its key when that is a valid, clean feature key. A found value is described only by its type and length (`found a different string (length 20)`), except a `schema_version` that is an integer from 0 to 9999 (`found 2`); the expected value or shape is named. Validator messages are reduced to the field path, keeping only value-free shapes (`missing required 'mode'`, `longer than 500`). OS errors show the C library text for their errno, never the exception's own text (which can hold a path); an internal error shows only the exception type.

## Private data

`private_findings(text)` returns the kinds of private data a text appears to hold (never the text): a PC path (drive letter `X:\` or `X:/`, UNC `\\host\share`, `/home/`, `/Users/` or `\Users\`, `/root/`, `/workspace`, `/tmp/`, `~/`), a WoW account folder (`WTF/Account`), `waypoint.db`, a credential file name (`lua_sv.FORBIDDEN_NAMES`), a secret-like key name (`BLIZZARD_CLIENT`, `client_secret`, `api_key`/`api-key`/`apikey`), a secret key and value (`password`, `passwd`, `pwd`, `secret`, `token`, `authorization`, `bearer` or `private key`, any case, also inside a longer key such as `db_password`, `userPassword`, `secret_key`, `access_token`, then an optional quote and `:` or `=`: `password: hunter2`, `"access_token": "..."`, `Authorization: Basic ...`; `Bearer <8+ token characters>`; `BEGIN ... PRIVATE KEY`), a GUID, an account id (`Player-<realm>-<hex>`, `#` and 3+ digits, a `WTF` account folder number), a machine name (`DESKTOP-`, `LAPTOP-`, `WIN-` and 5+ characters), and, by sha256 of tokens, the PC identifiers and guildmate names the repo's privacy tests ban.

The catalog texts the writer reads are checked when the catalog is loaded, and every string of every check (`feature`, `addon.name`, `addon.url`, `addon.folders`, `id`, `kind`, `character`, `expect`, `observed`, `evidence`, `why`) again before the document is rendered. A hit refuses (exit 2, nothing written), naming the feature key and the field: `--catalog: feature 'interface' (features[0]): reason: looks like private data (a secret key and value); the value is not shown; nothing written`. The tests use the same detector, plus plain-substring checks too broad for refusing catalog text (`Users`, `WTF`, `Account`), on every fixture and output.

A denylist leaks: a secret in a shape it does not know passes it. That is why `why` is a template (review 2): the only catalog texts that reach the output are the owner reference (`addon.name`, `url`, `folders`, contract fields of the addon itself) and the feature keys, which must match `[a-z0-9_-]{1,80}` and so cannot hold a `key: value` or `key=value` shape at all.

## Output and `--out`

- The document is validated before anything is written: `addonwell_export.validate_document` (stdlib), this module's `own_errors` (the schema's lengths, feature pattern and folder uniqueness, which the stdlib validator does not cover), and `jsonschema` against the schema when it is installed (CI). Any error refuses.
- More than 30 checks (the schema's `maxItems`) refuses: batching is not in this slice. Today's catalog has 21 owners.
- `--out` in a WoW folder refuses first, before anything else (next section).
- `--out` that is a credential, token or config path ([Credential paths](#credential-paths)), a symlink, reparse point, directory or special file, one of the input files (the same device and inode as an input's `lstat`), or in a directory that does not exist refuses. The parent directory is never created.
- A file that already holds exactly the new bytes is not rewritten (mtime and inode kept). Otherwise the bytes go to a temp file in the same directory (`guarded_fs.mkstemp`, at most 16 names tried, the same bound and flags as `scripts/contract_digest.py`), are fsynced, given the old file's mode (or 0644), and moved onto `--out` with `guarded_fs.replace` (`os.replace` after the check) after a last `lstat` shows it unchanged. On any failure the temp file is removed and `--out` is left as it was.

## Never in a WoW folder

KITGUIDE §3 rules 2/3: WoW folders are read, never written. `--out` refuses (exit 2, no temp file, nothing written, `--out` untouched even when its bytes would be unchanged) when `in_wow_folder(path)` holds:

- **A WoW path part.** Any part of the path, split on `/` and `\` on every OS, that equals (casefolded) `AddOns`, `Interface`, `WTF`, `SavedVariables` or `World of Warcraft`, or is a game-flavor folder name `_<letters, digits, _>_` (`_forever_`, `_retail_`, `_classic_`, `_classic_era_`, `_ptr_`, `_beta_`, ...). Windows spellings of the same folder count on every OS: trailing dots and spaces (`AddOns.`), and a `:` stream suffix (`Interface::$INDEX_ALLOCATION`). Similar names do not (`AddOns-backup`, `WTF2`, `my_forever_`, `_forever`).
- **Checked on the resolved path.** The rule runs on the absolute path (`..` resolved lexically, a relative path against the working directory), on the path with its parent resolved by `guarded_fs.resolved` (`os.path.realpath` after the credential check: symlinks, junctions, a link to a link; on Windows also 8.3 short names of existing folders), and on the fully resolved path. So `plain/out.json`, where `plain` is a link into `...\_forever_\Interface\AddOns`, refuses. A parent that cannot be resolved refuses too (the shared check's `the full path could not be resolved`).
- **A renamed install folder.** The parent or any folder above it (lexical or resolved) holding a WoW marker refuses: `.build.info` or `.product.db` (Blizzard install metadata), `Wow.exe`, `WowClassic.exe`, `WowT.exe`, `WowB.exe`, `World of Warcraft Launcher.exe`, or a known game-flavor folder (`_retail_`, `_classic_`, `_classic_era_`, `_forever_`, `_ptr_`, `_beta_`, `_classic_ptr_`, `_xptr_`, `_anniversary_`). This catches `<WOW>\out.json` for an install folder of any name. It only `lstat`s those names.
- **Checked twice.** Once before anything is read back or created, and again right before `os.replace` (the parent could have been swapped for a link meanwhile); a late hit removes the temp file.

The refusal names `--out` and the rule, never the path or the matching part: `--out: refusing to write inside a WoW folder (a path part named AddOns, Interface, WTF, SavedVariables, World of Warcraft or _<flavor>_ in any case, or a folder holding a WoW install marker, checked after resolving links); WoW folders are only ever read; nothing written`. Reads are not limited: `--catalog`, `--toc-scan` and `--collection` may be files in a WoW folder (read-only).

## Limits

- `addon.name`, `url` and `folders` are copied from the catalog (they identify the addon, contract fields); they pass `private_findings`, which is pattern-based, so a private value in a shape it does not know is not caught. `why` copies nothing (template).
- The WoW-folder rule is by name and marker: a WoW folder renamed and stripped of every marker, or reached through a hard link to a file (`os.replace` replaces the directory entry, so a hard-linked file elsewhere is not written through), is not detected. The credential check is a deny list on names and resolved paths (its limits: docs/credential-deny.md); a check-then-use race is out of its threat model. A rename of the parent between the second check and `os.replace` is a race the rule cannot close.
- An owner whose publisher url changed (a moved repository) is not found in an older collection: `unknown`, never `fail`.
- A case-insensitive match uses Python `casefold`, which is close to but not exactly NTFS's case table; Unicode normalization (NFC/NFD) is not applied.
- `scripts/addonwell_export.py` is loaded from `scripts/` by file path (its validator is reused rather than copied), so the writer runs from a checkout, not from the PC bundle.
- **Windows**: pending CI on this PR's head SHA. The symlink tests skip where symlinks cannot be created (`tests/_symlinks.py`).

## Out of scope

`setting`, `freshness`, `drift` and `readiness` checks (later slices); a version matrix (known-good versions); the App import (AW-36); bundling; vendoring or schema changes (the schema and its digest are unchanged).
