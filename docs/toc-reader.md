# Addon TOC reader (KGD-C7a1)

`waypoint/toc_reader.py` reads WoW addon `.toc` files and reports what they declare. It is read-only, deterministic and stdlib-only (Python 3.11 or newer, Windows and Linux). It reports facts only and gives no compatibility verdict. Interface numbers are echoed as written and never mapped to an expansion, a flavor or "current": Forever is neither retail nor Classic.

This is a reader for a different file type, not a second SavedVariables parser (D-008, D-023). It is **not in any bundle yet**: `scripts/build_pc_bundle.py` does not include it, so the App can run it only after a later bundling slice adds it. Output format `addon-toc` v1 is box-side and not vendored (`contract/vendor-set.json` `not_vendored`).

## Usage

```
python3 scripts/toc_reader.py file PATH.toc       # one TOC, given directly
python3 scripts/toc_reader.py addon FOLDER        # one addon folder (selects its TOC)
python3 scripts/toc_reader.py scan ADDONS_DIR     # every addon folder in an AddOns directory
```

`--json` is accepted once, anywhere; JSON is the only format. Library API (`waypoint.toc_reader`): `parse_toc_bytes(data, *, file_name)`, `read_file_record(path)`, `read_addon_folder(folder_path)`, `scan_addons_dir(addons_dir)`, `main(argv)`. Every refusal raises `TocError`; its `.problems` lists every reason found (a scan reads every folder, then refuses once).

## Exit codes

| Exit | Meaning | stdout |
|---|---|---|
| 0 | ok | the document, nothing else |
| 2 | refused (fail closed) | nothing; reasons on stderr as `REFUSED (exit 2): ...` |

Exit 1 is never used. Usage errors, an internal error, a document that fails its own schema and a stdout write failure all exit 2. The document is validated and encoded before the first byte is written; short writes are continued until every byte is taken. A sink that fails after taking a prefix cannot be un-written, so use stdout only on exit 0. Diagnostics go to stderr only, or nowhere when there is no stderr.

## Output

Schema `contract/v1/addon-toc.schema.json`. Sorted-key, 2-space-indented, ASCII-escaped JSON with `\n` newlines on every OS. No timestamp of its own: the same tree gives the same bytes.

```
{"format": "addon-toc", "schema_version": 1, "generated_by": "kitguide-data",
 "mode": "file" | "addon" | "scan", "skipped_entries": <int in scan mode, else null>,
 "addons": [{"folder", "status", "toc", "fields", "issues"}, ...]}   # sorted by (folder.casefold(), folder)
```

| `status` | `toc` | `fields`, `issues` |
|---|---|---|
| `ok` | `file`, `selected_by`, `candidates`, `size_bytes`, `sha256`, `mtime_utc` | parsed |
| `no_toc` (no `*.toc` in the folder) | null | null, `[]` |
| `no_selected_toc` (TOCs, none matches the selection) | `candidates` only; the rest null | null, `[]` |
| `toc_too_large` (selected TOC over 1 MiB by `lstat`; not opened) | `file`, `selected_by`, `candidates`, `size_bytes`; `sha256`, `mtime_utc` null | null, `[]` |

None of these is an error. `toc_too_large` is unknown, not a verdict: the TOC's size is a fact and the App decides what to do (multi-megabyte data TOCs exist). `candidates` are the sorted bare names of every `*.toc` in the folder (in file mode, the given file; `selected_by` is `file`).

**Selection [GUESS].** `<folder><suffix>.toc` is matched case-insensitively (casefold) against `_Camelot`, `_Forever`, `_Mainline`, (plain), `_Vanilla`, in that order; the first match wins (`selected_by` `camelot` ... `vanilla`). This copies the App's `selected_toc` rule (kitguide-app `tools/portable_steward/library.py`); it is not verified against the game client.

### Fields

Every key is always present. **Not declared: `null` for scalars and `interface`, `[]` for lists, never 0 or false.** A declared field that cannot be read exactly is `null` with an issue.

| Field | TOC key | Value |
|---|---|---|
| `title`, `notes`, `author`, `version` | `Title`, `Notes`, `Author`, `Version` | text, escapes kept |
| `x_curse_project_id`, `x_wago_id`, `x_website`, `x_github`, `x_github_repo`, `website`, `url` | `X-Curse-Project-ID`, `X-Wago-ID`, `X-Website`, `X-GitHub`, `X-GitHub-Repo`, `Website`, `URL` | text |
| `interface` | `Interface` | integers 1..99999999, as written (order and repeats kept; `011507` is `11507`) |
| `interface_by_flavor` | `Interface-<Flavor>` | `{flavor: integers}`; flavor is `[A-Za-z0-9_]{1,32}`, lowercased |
| `required_deps` | `Dependencies` and `RequiredDeps` | their union, in file order, de-duplicated |
| `optional_deps`, `saved_variables`, `saved_variables_per_character` | `OptionalDeps`, `SavedVariables`, `SavedVariablesPerCharacter` | list |
| `load_on_demand` | `LoadOnDemand` | `1` true, `0` false, anything else null + `invalid_value` |
| `allow_load_game_type`, `exclude_load_game_type` | `AllowLoadGameType`, `ExcludeLoadGameType` | lowercase words `[a-z0-9_]` |

**[GUESS]** Only `Dependencies` and `RequiredDeps` are read for required deps (`Dep*` prefix keys are not). Every other key (localized `Title-deDE`, `X-Category`, ...) is ignored: **no TOC-supplied key name ever reaches the output**.

| Issue code | When | Field |
|---|---|---|
| `duplicate_field` | a recognised key appears more than once, in any ASCII case | null (never first or last wins) |
| `value_too_long` | a value over 8192 characters | null |
| `conditional_value` | the value ENDS with `[AllowLoadGameType ...]` / `[ExcludeLoadGameType ...]` groups; the same text mid-value is literal | null |
| `version_placeholder` | `Version` holds an unsubstituted `@...@` packager token | null |
| `invalid_value` | a bad Interface token, `LoadOnDemand` not `1`/`0`, a game type that is not a word; or `Interface-<Flavor>` lines with a bad flavor (one issue on `interface_by_flavor` counts them; dropped) | null |

`issues` are sorted by field, code, detail; `detail` is at most 200 characters and never holds a value from the file. Overlapping problems are all reported, one issue per code.

## Parsing rules

- Strict UTF-8; one leading BOM removed; invalid UTF-8 or a NUL byte refuses. Lines end at `\r\n`, `\r` or `\n` only.
- A metadata line starts with `##` and has at least one character before its first `:`: key before, value after (a linear split, not a regex). Metadata may appear anywhere. Other lines are ignored.
- **Keys match ASCII case-insensitively.** A key with a non-ASCII character is never recognised (`## Verſion` is not `Version`): null, no issue.
- **Whitespace is ASCII space and tab only.** Keys, values and list items are trimmed of them; Interface tokens split on commas, spaces and tabs. Every other character, Unicode whitespace included, is data.
- Lists are comma separated; empty items are dropped without an issue (`a,,b` is `["a", "b"]`).
- Interface: a token is 1 to 12 ASCII digits with value 1..99999999; anything else makes the whole field `invalid_value`.

## Safety rules (exit 2)

- Anything that cannot be read, listed or stat'ed, including an error part-way through a listing or on one entry; listing and stat errors are collected for the whole run, then refused once. Unreadable is never treated as absent.
- A symlink or Windows reparse point (`st_file_attributes & 0x400`) as the TOC, the folder holding it (every mode), an addon folder or the scanned directory. TOCs are opened with `O_NOFOLLOW` where it exists, after an `lstat`; the `fstat` must match it (device, inode, size, `mtime`), the `fstat` after the read must equal the one before (size, `mtime`, `ctime`, device, inode) and an `lstat` after the read must still match.
- A non-regular TOC, a non-directory folder, a top-level scan entry that is neither a directory nor a regular file (regular files are counted in `skipped_entries`, never read).
- In `file` mode, a TOC over 1 MiB (1,048,576 bytes passes). An opened TOC is read with a cap of 1 MiB + 1 bytes; more refuses.
- Names: a TOC name that is not `*.toc` with something before the suffix, any `FORBIDDEN_NAMES` entry (never opened); a folder or TOC name that is empty or `.`, contains `..`, `/` or `\` (every OS), a control character, U+2028/U+2029 or a lone surrogate. Every candidate meets the name, link and type rules.
- Two folders, or two TOCs in one folder, differing only by case; more than 2000 addon folders; `scan` on a non-directory; an unknown mode or option; an empty path.
- A `..` path segment, in the CLI and every library entry, before `abspath`. Paths split on this OS's own separators only, after the drive or UNC prefix (`C:..\Foo` is refused under `ntpath`); on POSIX a trailing backslash is part of the name, not stripped.

**Location.** The reader adds no location of its own: no absolute path, user, host or drive from the scanned location (`folder`, `file` and `candidates` are bare names). Declared TOC text is third-party publisher text and is echoed verbatim; share/exchange documents are filtered at their exporter (KITGUIDE §6).

## Rules

Where the packet was ambiguous, the stricter fail-closed reading was taken:

1. `skipped_entries` is an integer in `scan` mode and `null` in `file`/`addon` mode (nothing was scanned: unknown, not 0).
2. A declared list with an issue is `null`, not `[]`. A problem in either `Dependencies` or `RequiredDeps` nulls `required_deps`.
3. `Interface-<Flavor>` is recognised by its ASCII prefix (any case); a flavor that is not `[A-Za-z0-9_]{1,32}` (non-ASCII included) is dropped with one counted `invalid_value` issue, never echoed. `Interface -X` and `InterfaceX` are other keys (ignored).
4. A declared empty text value is `""`, not null; an empty `Interface` is `invalid_value`.
5. `AllowLoadGameType`/`ExcludeLoadGameType` split on commas only; game-type words are checked as ASCII before lowercasing.
6. A line with leading blanks before `##` is not metadata.
7. An oversize selected TOC is judged by the listing's `lstat` size and never opened; an oversize unselected candidate is listed only. A TOC that grows past 1 MiB while read refuses.
8. `-h`/`--help` and any argument starting with `-` (other than `--json`) refuse; write `./-name`. An `mtime` outside years 1..9999 refuses.

## Accepted limits, not findings

- Deferred to C7a2: directory-change and listing-identity rechecks (a folder swapped between listing and read; a listed entry's `stat` is not compared with the later `lstat`); the exit-120 guard and the fresh-checkout bytecode test (`scripts/toc_reader.py` sets `sys.dont_write_bytecode`); verification on a real Windows host (only mocks and `ntpath` here). Where `st_ctime` is the creation time (Windows) a same-size rewrite that restores `mtime` is not caught; no reader without locks can close that window.
- Deferred to C7a3 (contract v2, only on request): `title_plain`, `file_count`, `other_keys`, open `x_fields`, key-echo rules, `X-` key counting.
- Rejected: a path-like-text heuristic. It cannot meet an unqualified rule and nulls real text; see Location.
- The stdlib validator has no `maxItems`/`minItems`/`propertyNames`: 2000 addons, one record outside `scan` mode and the flavor-key shape are enforced by the reader, not the schema.
- Folder-to-TOC selection is casefolded (App parity): folder `Straße` selects `STRASSE.toc`. An integral float (`1.0`) where the schema says integer is rejected by the stdlib validator and accepted by jsonschema; the reader never writes a float.
- Game-client TOC semantics (indented `##`, `Dep*` keys, inline conditions per flavor) are [GUESS]; `conditional_value` nulls rather than resolves.

## What the App should do with it

- Once bundled, run the pinned build (D-023); do not re-implement TOC parsing. Exit 2 means "could not read the AddOns folder": show the stderr reason, never an empty list.
- Show `no_toc`, `no_selected_toc` and `toc_too_large` as such, not as errors and not hidden. Show `null` as unknown, never 0 or "no"; show each issue's code by its field. Show the age from `toc.mtime_utc` and the TOC file name as the source (KITGUIDE §3 rule 10). Show `interface` numbers as written; never label them with an expansion.
