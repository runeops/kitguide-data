# Addon checks writer (KGD-C8)

`waypoint/addon_checks.py` (CLI `scripts/addon_checks.py`) writes one `addon-checks` v1 document (`contract/v1/addon-checks.schema.json`, vendored by the App) with one `presence` check per distinct owner addon in the feature catalog. It answers one question per owner: are the folders the catalog names actually installed? Evidence is what you hand it: an `addon-toc` scan (C7, `docs/toc-reader.md`) and/or an Addonwell collection export. Without evidence the answer is `unknown`, never 0 and never false (KITGUIDE §3 rule 10).

Stdlib only, Python 3.11 or newer, Windows and Linux. Box-side: not in the PC bundle. Nothing is ever written to a WoW folder; the scan is read from a file the C7 reader produced.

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

Library: `load_catalog(path)`, `load_toc_scan(path)`, `load_collection(path)`, `build_document(owners, generated_at=, scan=, collection=)`, `render(doc)` (bytes, validated), `write_output(path, data, inputs)`, `private_findings(text)` (the private-data detector, below), `main(argv)`, `cli()`. Every refusal raises `AddonChecksError` (`.problems`).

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
| `why` | `Catalog owner of <sorted feature keys>.` plus that first feature's catalog `reason`, whitespace collapsed, at most 500 characters |
| `deadline` | `null` |

Checks are sorted by `id`. Output is `json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=True)` plus `\n`, written as bytes, so `\n` on every OS.

## Status rules

| Evidence | Owner | `status` | `observed` |
|---|---|---|---|
| scan | every owner folder is listed in the scan | `pass` | `installed: N of N folders` (`(K by case-insensitive name)` when some matched only that way) |
| scan | any owner folder is absent | `fail` | `missing M of N folders: A, B, C and K more` |
| collection, no scan | the owner's own publisher url is listed (normalized) | `pass` | `in Addonwell collection` |
| collection, no scan | not listed, listed by name only (another url or none), or external without a url | `unknown` | `unknown` |
| neither | any | `unknown` | `unknown` |

- **A scan decides.** A folder present in the scan with any record status counts as installed: `no_toc`, `no_selected_toc` and `toc_too_large` mean the folder exists but its TOC was not read. They are not hidden: the evidence lists them (`without a readable TOC: Spoken (no_toc)`).
- **Folder names** are compared exactly first, then casefolded (Windows folder names are case-insensitive), and a case-only match is reported (`case-insensitive: openmap for OpenMap`). The C7 reader refuses two folders that differ only by case, and so does this writer for a scan document that has them.
- **Only the publisher url counts in a collection.** A row with the owner's name but another url (or no url) may be a different project of the same name (a second "Questie"), so a name-only match is `unknown` and the evidence says `name matched but the publisher url did not`. An external owner without a url (Wayfarer) has nothing the collection can match: always `unknown` from the collection alone.
- **The collection never fails a check.** It lists only Addonwell-managed addons, not every installed folder, so "not listed" is `unknown`. When a scan and a collection are both given, the scan decides and the evidence adds whether the collection lists the owner.
- `fail` happens only when a scan was supplied and a folder is absent from it.

## Evidence

At most 300 characters, parts joined by `; `. It names the source kind and the first 12 hex digits of the sha256 of the input file's bytes, never a path or file name:

- `addon-toc scan sha256:073541074b3a; found 14 of 14 folders[; case-insensitive: ...][; without a readable TOC: ...][; addonwell-collection sha256:...: listed by url]`
- `addonwell-collection sha256:1756034f875c; listed by url; no addon-toc scan supplied`
- `addonwell-collection sha256:...; not listed (it lists only Addonwell-managed addons, not every installed folder); no addon-toc scan supplied`
- `addonwell-collection sha256:...; name matched but the publisher url did not; no addon-toc scan supplied`
- `addonwell-collection sha256:...; name matched; external addon with no publisher url, so the collection cannot establish presence; no addon-toc scan supplied`
- `no evidence: no addon-toc scan or Addonwell collection supplied`

The age of the evidence is the age of the input files (the scan's TOC `mtime_utc`, the collection's export time); `generated_at` is when the checks were computed.

## Inputs (refused with exit 2)

Each input is read once, after an `lstat`, with `O_NOFOLLOW` where it exists; the `fstat` must match the `lstat` (device, inode where known). Refused:

- a symlink or Windows reparse point, a directory or special file, a missing or unreadable file, a credential/config file name (`lua_sv.FORBIDDEN_NAMES`, never opened);
- larger than 1 MiB (catalog, collection) or 8 MiB (scan);
- not strict UTF-8 (one leading BOM is allowed), not JSON, not a JSON object, a duplicate key, `NaN`/`Infinity`;
- the wrong `format`, `schema_version` (the type counts: `"1"` is not `1`), `mode` or `game`, naming expected and found: the scan must be `addon-toc` v1, `mode: scan`, and valid against `contract/v1/addon-toc.schema.json`; the collection must be `addonwell-collection` v1, `game: wow-forever`, with `addons` an array of objects whose `url`/`name` are strings;
- a catalog without a `features` array, a bad or repeated feature key, an owner that is not an object or null, owner fields of the wrong JSON type (`external`, when present, must be `true` or `false`: the string `"false"` refuses; `name` and `url` strings; `folders` an array of non-empty strings), an owner that fails the addon-reference rules (allowlisted https url unless external, name, folders), an owner with no folders, folders repeated or differing only by case, a folder name that is not a bare name (`/`, `\`, `..`, control characters; `toc_reader.name_problem`), or two features naming the same owner with different details;
- a catalog text the writer reads (feature key, `reason`, owner name, url, folders) that looks like private data (below).

Every problem in the catalog is listed in one refusal.

**No input value or path is ever printed.** A refusal names the option or input kind (`--catalog`, `--toc-scan`, `--collection`, `--out`, `--generated-at`, `argument 3`), the JSON field path (`features[4].owner.external`, `addons[2].folder`) and, for a catalog feature, its key when that is a valid, clean feature key. A found value is described only by its type and length (`found a different string (length 20)`), the expected value or shape is named. Validator messages are reduced to the field path, keeping only value-free shapes (`missing required 'mode'`, `longer than 500`). OS errors show the C library text for their errno, never the exception's own text (which can hold a path); an internal error shows only the exception type.

## Private data

`private_findings(text)` returns the kinds of private data a text appears to hold (never the text): a PC path (drive letter `X:\` or `X:/`, UNC `\\host\share`, `/home/`, `/Users/` or `\Users\`, `/root/`, `/workspace`, `/tmp/`, `~/`), a WoW account folder (`WTF/Account`), `waypoint.db`, a credential file name (`lua_sv.FORBIDDEN_NAMES`), a secret-like key name (`BLIZZARD_CLIENT`, `client_secret`, `api_key`, `token=`, `password=`, `secret=`), a GUID, an account id (`Player-<realm>-<hex>`, `#` and 3+ digits, a `WTF` account folder number), a machine name (`DESKTOP-`, `LAPTOP-`, `WIN-` and 5+ characters), and, by sha256 of tokens, the PC identifiers and guildmate names the repo's privacy tests ban.

The catalog texts the writer reads are checked when the catalog is loaded, and every string of every check (`feature`, `addon.name`, `addon.url`, `addon.folders`, `id`, `kind`, `character`, `expect`, `observed`, `evidence`, `why`) again before the document is rendered. A hit refuses (exit 2, nothing written), naming the feature key and the field: `--catalog: feature 'interface' (features[0]): reason: looks like private data (a PC path); the value is not shown; nothing written`. The tests use the same detector, plus plain-substring checks too broad for refusing catalog text (`Users`, `WTF`, `Account`), on every fixture and output.

## Output and `--out`

- The document is validated before anything is written: `addonwell_export.validate_document` (stdlib), this module's `own_errors` (the schema's lengths, feature pattern and folder uniqueness, which the stdlib validator does not cover), and `jsonschema` against the schema when it is installed (CI). Any error refuses.
- More than 30 checks (the schema's `maxItems`) refuses: batching is not in this slice. Today's catalog has 21 owners.
- `--out` that is a symlink, reparse point, directory or special file, a credential/config file name, one of the input files, or in a directory that does not exist refuses. The parent directory is never created.
- A file that already holds exactly the new bytes is not rewritten (mtime and inode kept). Otherwise the bytes go to a temp file in the same directory (`make_temp_file`, at most 16 names tried, the same code as `scripts/contract_digest.py`), are fsynced, given the old file's mode (or 0644), and `os.replace`d onto `--out` after a last `lstat` shows it unchanged. On any failure the temp file is removed and `--out` is left as it was.

## Limits

- The catalog is box data; `why` copies catalog reason text, which may name the plan's owner (not a guildmate). It passes `private_findings` like every output text; the detector is pattern-based, so a private value in a shape it does not know is not caught.
- An owner whose publisher url changed (a moved repository) is not found in an older collection: `unknown`, never `fail`.
- A case-insensitive match uses Python `casefold`, which is close to but not exactly NTFS's case table; Unicode normalization (NFC/NFD) is not applied.
- `scripts/addonwell_export.py` is loaded from `scripts/` by file path (its validator is reused rather than copied), so the writer runs from a checkout, not from the PC bundle.
- **Windows**: pending CI on this PR's head SHA. The symlink tests skip where symlinks cannot be created (`tests/_symlinks.py`).

## Out of scope

`setting`, `freshness`, `drift` and `readiness` checks (later slices); a version matrix (known-good versions); the App import (AW-36); bundling; vendoring or schema changes (the schema and its digest are unchanged).
