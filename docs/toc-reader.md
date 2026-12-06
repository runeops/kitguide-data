# Addon TOC reader (KGD-C7a1, hardened in C7a2)

`waypoint/toc_reader.py` reads WoW addon `.toc` files and reports what they declare. It is read-only, deterministic and stdlib-only (Python 3.11 or newer, Windows and Linux). It reports facts only and gives no compatibility verdict. Interface numbers are echoed as written and never mapped to an expansion, a flavor or "current": Forever is neither retail nor Classic.

This is a reader for a different file type, not a second SavedVariables parser (D-008, D-023). It is **not in any bundle yet**: `scripts/build_pc_bundle.py` does not include it, so the App can run it only after a later bundling slice adds it. Output format `addon-toc` v1 is box-side and not vendored (`contract/vendor-set.json` `not_vendored`).

## Usage

```
python3 scripts/toc_reader.py file PATH.toc       # one TOC, given directly
python3 scripts/toc_reader.py addon FOLDER        # one addon folder (selects its TOC)
python3 scripts/toc_reader.py scan ADDONS_DIR     # every addon folder in an AddOns directory
```

`--json` is accepted once, anywhere; JSON is the only format. Library API (`waypoint.toc_reader`): `parse_toc_bytes(data, *, file_name)`, `read_file_record(path)`, `read_addon_folder(folder_path)`, `scan_addons_dir(addons_dir)`, `main(argv)`; `cli()` is `main()` for a process (below). Every refusal raises `TocError`; its `.problems` lists every reason found (a scan reads every folder, then refuses once).

## Exit codes

| Exit | Meaning | stdout |
|---|---|---|
| 0 | ok | the document, nothing else |
| 2 | refused (fail closed) | nothing; reasons on stderr as `REFUSED (exit 2): ...` |

Exit 1 is never used. Usage errors, an internal error, a document that fails its own schema and a stdout write failure all exit 2. The document is validated and encoded before the first byte is written; short writes are continued until every byte is taken. A sink that fails after taking a prefix cannot be un-written, so use stdout only on exit 0. Diagnostics go to stderr only, or nowhere when there is no stderr.

**Shutdown flush (`cli()`, the script's entry point).** A failed flush leaves bytes in a stream's buffer; Python would flush them again at exit, fail, and exit 120. `cli()` flushes stdout and stderr itself; a stream whose flush fails is then pointed at `os.devnull` (only after the failure, where a descriptor can still be opened) and closed (its raw layer first, so nothing is written again; closed streams are skipped at exit), or else taken out of `sys`, so the pending bytes go nowhere, the document is never written twice, and no free descriptor is needed (`EMFILE`). A failed stdout flush turns exit 0 into exit 2 (`cannot write to stdout`); a failed stderr flush only loses diagnostics and keeps the code. Exit 120 never happens: tested in real processes with stdout and/or stderr on `/dev/full`, stdout on a pipe without a reader, and every descriptor taken (`RLIMIT_NOFILE`) on POSIX only, and in-process (Windows pending CI, see below). Limit: bytes the sink accepted before a failure cannot be un-written.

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
- **A directory that changes while it is read** (`... changed while it was being read`): the scan directory, each addon folder and the folder holding a TOC (every mode) are `lstat`ed before use and again after their listing and reads; a different identity (device, inode), a different `mtime` (an entry added, removed or renamed moves it), or a link or non-directory refuses. The recheck also runs when the read already refused: the refusal then lists every problem found plus the change.
- **Listing identities:** the identity a listing reported for an entry (an addon folder in a scan, the selected TOC in a folder) must equal the later `lstat` of it. A device or inode of 0 on either side is not compared (Windows `DirEntry.stat()` reports both as 0; some file systems have no inodes), so only what both sides know is compared; never a false refusal or a crash.
- A non-regular TOC, a non-directory folder, a top-level scan entry that is neither a directory nor a regular file (regular files are counted in `skipped_entries`, never read).
- In `file` mode, a TOC over 1 MiB (1,048,576 bytes passes). An opened TOC is read with a cap of 1 MiB + 1 bytes; more refuses.
- Names: a TOC name that is not `*.toc` with something before the suffix, any `FORBIDDEN_NAMES` entry (never opened, never named; see below); a folder or TOC name that is empty or `.`, contains `..`, `/` or `\` (every OS), a control character, U+2028/U+2029 or a lone surrogate. Every candidate meets the name, link and type rules.
- Two folders, or two TOCs in one folder, differing only by case; more than 2000 addon folders; `scan` on a non-directory; an unknown mode or option; an empty path.
- A `..` path segment, in the CLI and every library entry, before `abspath`. Paths split on this OS's own separators only, after the drive or UNC prefix (`C:..\Foo` is refused under `ntpath`); on POSIX a trailing backslash is part of the name, not stripped.

**Location.** The reader adds no location of its own: no absolute path, user, host or drive from the scanned location (`folder`, `file` and `candidates` are bare names). Declared TOC text is third-party publisher text and is echoed verbatim; share/exchange documents are filtered at their exporter (KITGUIDE §6).

**Credential deny rule (R4, KGD-rails-toc-export).** Every path is listed, `lstat`ed and opened only through `waypoint.guarded_fs` (`scandir`, `lstat`, `os_open` with the same `OPEN_FLAGS`; every check above is unchanged), so a path that names or resolves into a credential, token or config location (`docs/credential-deny.md`) is refused before it is touched. A denied `file`/`addon`/`scan` argument, or a folder it leads to, exits 2 with one line: `REFUSED (exit 2): refusing a TOC reader path: CREDENTIAL_PATH_DENIED: <rule>`, no path and no matched name. A named `FORBIDDEN_NAMES` file (`auth.json`, `Config.wtf`..., any case) is refused the same way from its name alone, before any file system call (rule `a path component equals a denied name`, also for a name the deny rule does not know); such a TOC candidate is reported as `<folder>: a TOC candidate: refusing to open a credential/config file`, without its name (KGD-toc-named-auth-refusal). A denied top-level scan entry (kind `dir`) or TOC candidate (kind `file`, `addon` and `scan` mode), a link into a denied place included, is passed over and never `lstat`ed or opened: not a record, not a candidate, not counted in `skipped_entries`; exit stays 0 (Lead ruling 4). After the document, `say()` writes them as ONE stderr JSON line `{"skipped":[{"reason":"CREDENTIAL_PATH_DENIED","rule":...,"kind":...,"scan":"toc_reader"}]}` in listing (name) order: the last stderr write, nothing when none, dropped when there is no stderr. Under `Interface/AddOns` the word rule does not apply, so there only a listed name (`.codex`, `config.wtf`...) is passed over. Changed existing assertion: a scan with `Config.wtf` beside the folders counts `skipped_entries` 1, not 2.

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

## Verified, and how (C7a2)

- **Directory change and listing identity:** each check above is tested by changing a real directory at the point between check and recheck (add, remove and rename an entry, set its `mtime`, replace it by a copy with the same entries and `mtime`, replace it by a symlink where links can be made) in `addon`, `scan` and `file` mode, and by patching the listing's `stat` or the later `lstat` (inode, device, `mtime`, reparse bit; inode 0 must pass). Unchanged trees still give the C7a1 golden byte for byte.
- **Bytecode:** `scripts/toc_reader.py` sets `sys.dont_write_bytecode` before importing `waypoint`; a test runs it without `-B` (and without `PYTHONDONTWRITEBYTECODE`) from a fresh copy of the checkout and finds no `__pycache__`.
Verified here means the suite ran and passed on Linux for this change. Windows is not in this list.

## Windows: pending CI

- **Status:** the only windows-latest run so far is for the base rails PR #37, not this change. The Windows TOC-test result for this change is pending the windows-latest job on this PR's head SHA; until it passes, nothing here is verified on Windows.
- **Real on Windows (once that job runs):** `lstat`/`fstat` identity on NTFS (device and inode 0 are not compared), the directory-change cases by real add, remove, rename, `mtime` and replace, `ntpath` drive-prefix and `..` logic. The symlink cases run only where the runner can create symlinks, otherwise they skip.
- **Mocked, on every OS:** an unreadable file or folder is simulated by patching `os.open`/`os.scandir` to raise `PermissionError`; identity and `mtime` mismatches by patching the listing's `stat` or the later `lstat`. A folder name with a control character below 0x20 (Windows refuses it, WinError 123) is, on Windows only, a real folder `StandIn` that patched `os.lstat` and `os.scandir` report under the bad name; on POSIX the real name is made. `Nul` (a reserved device name) became `NulByte`, unmocked.
- **Skipped on Windows, and why:** the `chmod` unreadable file and folder tests (`chmod` cannot deny reads there; the simulated tests cover the rule); TOC and folder case-collision tests (NTFS is case-insensitive, both names cannot exist); FIFO tests (no `os.mkfifo`); the trailing-backslash name test (a backslash is a separator); the real-process shutdown tests (closed fd 2, `/dev/full`, a pipe without a reader, `RLIMIT_NOFILE` are POSIX only), so on Windows only the in-process flush tests run.

## Accepted limits, not findings

- **[GUESS] Not verified on Windows:** non-link reparse points such as OneDrive placeholders (refused by the `0x400` bit, never opened, but no test has one) and drive-relative paths (`C:Foo`) on a real host beyond the `ntpath` logic. A change inside one `mtime` step of the file system (FAT: 2 s; coarse kernel clocks) that keeps the identity is not seen. Where `st_ctime` is the creation time (Windows) a same-size rewrite that restores `mtime` is not caught. No reader without locks can close these windows; the rechecks make them small.
- Deferred to C7a3 (contract v2, only on request): `title_plain`, `file_count`, `other_keys`, open `x_fields`, key-echo rules, `X-` key counting.
- Rejected: a path-like-text heuristic. It cannot meet an unqualified rule and nulls real text; see Location.
- The stdlib validator has no `maxItems`/`minItems`/`propertyNames`: 2000 addons, one record outside `scan` mode and the flavor-key shape are enforced by the reader, not the schema.
- Folder-to-TOC selection is casefolded (App parity): folder `Straße` selects `STRASSE.toc`. An integral float (`1.0`) where the schema says integer is rejected by the stdlib validator and accepted by jsonschema; the reader never writes a float.
- Game-client TOC semantics (indented `##`, `Dep*` keys, inline conditions per flavor) are [GUESS]; `conditional_value` nulls rather than resolves.

## What the App should do with it

- Once bundled, run the pinned build (D-023); do not re-implement TOC parsing. Exit 2 means "could not read the AddOns folder": show the stderr reason, never an empty list.
- Show `no_toc`, `no_selected_toc` and `toc_too_large` as such, not as errors and not hidden. Show `null` as unknown, never 0 or "no"; show each issue's code by its field. Show the age from `toc.mtime_utc` and the TOC file name as the source (KITGUIDE §3 rule 10). Show `interface` numbers as written; never label them with an expansion.
