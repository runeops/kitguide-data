# Contract digest guard (KGD-C1)

`scripts/contract_digest.py` computes one sha256 digest over the **official vendored contract set** (coach MODULE §2.1: the v1 exchange formats and their examples, plus the companion `latest.json` schemas) and checks it in three places:

1. this repo's tree (`contract/` and `companion/schema/`) against the digest pinned in `contract/vendor-set.json`;
2. a git revision of this repo (the pinned source SHA), read from the commit, never the working tree;
3. the App's vendored copy (`contract/waypoint-v1/` in `runeops/kitguide-app`).

It replaces hand-checking the vendored copy. KITGUIDE §6 makes a contract change a paired change with pinned SHAs and a fixture digest; this is that digest. Stdlib only, Python 3.11 or newer. The script itself opens no network connection. In `--rev` mode it runs git with only the read-only verbs `rev-parse`, `ls-tree` and `cat-file`. Every caller `GIT_*` variable is removed, and git gets `GIT_OPTIONAL_LOCKS=0` (no lock or index refresh), `GIT_NO_LAZY_FETCH=1` and `GIT_TERMINAL_PROMPT=0`. With git 2.44 or newer, a blob missing from a partial clone is therefore refused (exit 2), never fetched from the promisor remote, and nothing is written to the repository. Older git ignores `GIT_NO_LAZY_FETCH` and may lazy-fetch (network, object-store write) in a partial clone, so run `--rev` on a full clone there.

## The manifest: `contract/vendor-set.json`

- `format` `kitguide-vendor-set`, `version` 1. Anything else is refused.
- `files`: every vendored file as `{source, vendor, role}`. `source` is the path in this repo, `vendor` is the path under the App's vendor root, `role` is `schema` or `example`.
- `not_vendored`: `{source, reason}` for every other schema. Every `*.schema.json` under `contract/` and every `*.json` under `companion/schema/` (the companion schemas are named `vN.json`) must be in `files` or `not_vendored`.
- `digest`: the pinned digest, `sha256:<64 lowercase hex>`.
- `description`: optional text. No other keys.

Paths use `/` only. Absolute paths, `..`, `.`, empty segments, backslashes, `:`, NUL, other control characters (Unicode category Cc: C0 such as tab and newline, DEL, and C1 such as U+0085), the Unicode line and paragraph separators U+2028 and U+2029, and text that is not valid UTF-8 are refused. The same character rule applies to every file name the guard lists (in a tree, a commit or a vendor root). A `source` may appear once across both lists, and a `vendor` once (also case-insensitively, for Windows checkouts).

The vendored set today: the six `contract/v1/*.schema.json` files for `waypoint-suggestions`, `feature-owner-map`, `feature-plan-proposals`, `addon-checks`, `profession-cooldowns` and `profession-skills` (vendor path: the same file name), their six `contract/v1/examples/*.json` (vendor path `examples/<name>.json`), `contract/v1/raid-readiness-exchange.schema.json` and `contract/v1/examples/raid-readiness-exchange.json` (vendor paths `raid-readiness.schema.json` and `examples/raid-readiness.json`), and `companion/schema/v2.json` and `v3.json` (vendor path `companion/schema/v2.json` and `companion/schema/v3.json`). The companion vendor path is a proposal; App slice C2 confirms it.

`profession-cooldowns` (cooldowns/v1, KGD-cooldowns-exchange-v1) joined the set on 2026-12-06; the pin moved from `sha256:b4e0e9f8...0e6e` to `sha256:13c5b295...f77a`. It is derived from the v5 daily snapshot's `characters[].cooldowns`; the v5 daily snapshot itself stays `not_vendored`. Reader and builder: `waypoint/cooldowns_exchange.py`; export: `scripts/cooldowns_export.py`.

`profession-skills` (skills/v1, KGD-profession-history-exchange-v1) joined the set on 2026-12-07; the pin moved from `sha256:13c5b295...f77a` to `sha256:a388db1e...47e7`. It holds each tracked character's current profession skill and daily skill and gold history, read from a box copy of Mastercraft.lua (`MastercraftDB.chars[GUID].professions` and `.updated`, `MastercraftDB.history[GUID]`); no GUID or guild is output. Reader and builder: `waypoint/skills_exchange.py`; export: `scripts/skills_export.py`.

`raid-readiness` (raid-readiness/v1, KGD-raid-readiness-exchange-v1) joined the set on 2026-12-07; the pin moved from `sha256:a388db1e...47e7` to `sha256:58743191...f397`. Its source files are named `-exchange` because `contract/v1/raid-readiness.schema.json` is the box-internal T-008 report (format `waypoint-raid-readiness`, still `not_vendored`); the App vendors them as `raid-readiness.schema.json` and `examples/raid-readiness.json`. Per character it holds `display_name` and the v6 daily snapshot fields `durability_min`, `bags`, `attune_guide_steps_raw` and `instance_runs`, copied unchanged (its block `$defs` equal contract/v6's); no cooldowns, GUID or guild. The v6 daily snapshot itself stays `not_vendored`. Reader and builder: `waypoint/raid_readiness_exchange.py`; export (box only): `scripts/raid_readiness_export.py`.

KGD-contract-v1-names-paired (2026-12-11) replaced one real name with a placeholder in `addon-checks.schema.json`, `examples/waypoint-suggestions.json` and `seed/feature-catalog.json` (the seed is a carried extra, not in the set); the pin moved from `sha256:58743191...f397` to `sha256:ffb1b91a...bc8f`. The App re-vendors in a paired slice.

## Algorithm

```
digest = sha256( b"kitguide-contract-digest v1\n"
                 + for each entry, sorted by vendor (UTF-8 bytes):
                     "<vendor>\t<sha256 hex of the file's raw bytes>\n" )
```

Raw bytes only: no newline or whitespace normalisation, and the files are never parsed. Any single-byte change, a CRLF vs LF change, a renamed `vendor` path, or an added or removed entry changes the digest. The order of entries in the manifest does not. The digest depends on `vendor` paths, not `source` paths, so this repo and the App's copy give the same digest.

## Usage

```
python3 scripts/contract_digest.py compute|check|update
    [--source-root DIR | --rev REV [--repo DIR]] [--vendor-root DIR [--strict]]
    [--manifest FILE] [--digest sha256:HEX] [--json]
```

- **Reference** (the expected bytes): `--source-root DIR` (default: this repo), or `--rev REV`, a commit of `--repo` (default: this repo). With `--rev`, the manifest and every `source` file come from that commit.
- **Checked side:** the reference itself, or `--vendor-root DIR`, which reads each file at its `vendor` path and compares it with the reference byte for byte.
- **Roots:** `--source-root`, `--vendor-root` and `--repo` must each itself be a directory that can be listed. It is checked with `lstat` and never followed, so a root that is a symlink is refused, also when spelled `link/` or `link/.`. Below a root, no path component may be a symlink. The directories *above* a root are the caller's responsibility: the guard does not inspect them.
- **Path arguments are never normalised.** `--source-root`, `--vendor-root`, `--repo` and `--manifest` are used as given, so the OS resolves them. A `..` segment anywhere in them is refused (exit 2), because collapsing it as text can pick another tree (`absent/..` is not `.`, and `link/..` is the parent of the link's target). Give an absolute path, or one without `..`. For a root only, trailing `/` and `/.` are removed before the `lstat`, because the result must itself be a real directory. Nothing else is rewritten, so `--manifest file.json/.` or `file.json/` is refused, not read as `file.json`.
- **Each option at most once.** Repeating any option (`--digest X --digest Y`, `--strict --strict`) is a usage error (exit 2). Otherwise argparse would keep only the last value, and a bad first value would never be checked.
- `--manifest FILE`: default `<source-root>/contract/vendor-set.json`. It cannot be combined with `--rev`, because the commit's own manifest is used. An explicit `--manifest` must not be a symlink, and its immediate directory follows the same rule as a root (a directory, not a symlink, can be listed). `update` writes only through that checked path. If the `--manifest` file sits inside `--vendor-root`, that one path is not reported as EXTRA. It is matched by path only: a hard link to it under another name is EXTRA.
- `--digest sha256:HEX` (`check` only): the expected digest, for example the App's pin. It overrides the manifest pin: the computed digest is compared with `--digest` only, and a stale manifest pin is not reported. Without `--digest`, `check` compares with the manifest pin.
- `--strict` (with `--vendor-root`): files under the vendor root that are not in the manifest become drift. With or without `--strict`, every EXTRA file is checked like a listed one: a symlink, a non-regular file, a file over 1 MiB or an unreadable one is refused.
- `--json`: deterministic JSON (sorted keys). File entries use manifest paths relative to their root. A refusal's `error` text can contain a path: a root, `--repo` or `--manifest` as typed, or this repo's absolute path when the default was used.
- **Report output:** the report (text or JSON) is written and flushed before the exit code is returned. If stdout is closed, full (`/dev/full`) or a pipe with no reader, the exit is 2 and stderr says `REFUSED (exit 2): cannot write the report to stdout: ...`. It is never 0 with no report, and never 120 from the interpreter's shutdown flush. If `update` had already rewritten the pin, that message says the manifest digest was updated.

Commands:

- `compute`: print each file's sha256 and the digest. No pin comparison.
- `check`: `compute`, then the computed digest must equal `--digest` if given (otherwise `DIGEST_MISMATCH`), or else the manifest pin (otherwise `STALE_PIN`).
- `update`: source-root mode only. Rewrites only the manifest's `digest` value (the rest of the file stays byte-identical) with an atomic replace. It writes nothing if anything else is wrong, if any file is missing on any side (no digest), or if the pin is already current. Right before writing it checks the manifest's directory again and re-reads the manifest; if either changed, it refuses. It records the identity of the file it re-read (device, inode, size, mtime in ns) and compares it with an `lstat` immediately before `os.replace`. Any difference refuses with nothing written and the temp file removed. If any step of the write fails, it refuses with the manifest unchanged and removes its temp file. If even that removal fails, the error names the leftover file. See "Known limits" for the race window that remains.

The test suite runs `check` on this repo (`tests/test_contract_digest.py`), so CI fails on an in-place edit of a vendored file or a new unclassified schema.

Output names every problem. Per file: `ok`, `MISSING` (which side: `source`, `vendor` or `both`) or `MISMATCH` (expected and actual sha256, plus a hint when only CRLF vs LF differs; nothing is ever normalised). Also `EXTRA` vendor files (reported, and drift only with `--strict`), `UNCLASSIFIED` schemas, `NOT_VENDORED_MISSING` entries, `STALE_PIN` and `DIGEST_MISMATCH`.

## Exit codes

| Exit | Meaning |
|---|---|
| 0 | ok |
| 1 | drift: a file missing, a byte difference, an unclassified schema, a `not_vendored` entry that does not exist, a stale pin, a `--digest` mismatch, or EXTRA with `--strict` |
| 2 | refused (fail closed): unreadable or malformed manifest (strict JSON: no duplicate keys, no NaN), unknown format or version, duplicate `source` or `vendor`, bad path, symlink (also a symlinked parent directory, also dangling), non-regular file (directory, FIFO, device, git submodule), file over 1 MiB, unreadable file, a directory that cannot be listed, a file name that is not UTF-8 or has a control character or a Unicode line or paragraph separator, a root, `--repo` or `--manifest` directory that is a symlink, not a directory or cannot be listed (at open or at any entry while listing), an empty or all-whitespace `--source-root`, `--vendor-root`, `--repo`, `--manifest`, `--rev` or `--digest` (`--<flag> must not be empty`; a blank value is never "not given", so it never falls back to this repo or the current directory), a `..` segment in `--source-root`, `--vendor-root`, `--repo` or `--manifest`, an option given more than once, bad `--digest`, unknown rev or no manifest at that rev, git missing or failing, git output that is truncated or not of the expected shape, a tree that changed while it was being checked, a failed `update` write, a manifest changed during `update`, a report that cannot be written to stdout, conflicting flags, and any unexpected internal error (`REFUSED (exit 2): internal error: ...`). This applies to every file the guard touches: `files`, `not_vendored` entries, EXTRA files under a vendor root, and every schema found under `contract/` and `companion/schema/` (in a tree or a commit), unclassified ones included |

An unreadable file or directory is never treated as absent or empty. Only a path where nothing exists is absent (`MISSING` or `NOT_VENDORED_MISSING`, exit 1). The digest is computed only when both sides of every listed file were read. If a file is missing on either side, the digest is `null` and `update` never pins. Each file the guard read must also appear in the directory listing taken afterwards, and each file found absent must not. Otherwise the tree changed while it was being checked, and the run is refused. This applies to every listed vendor path and, in source and `--rev` mode, to every manifest path under `contract/` and `companion/schema/`. Every schema found under `contract/` and `companion/schema/` is read with the same guards as a listed file. Other files there (a README, seed data) are not read, but the listing still refuses a symlink, a non-regular file or a bad name among them.

Conflicting flags: `--rev` with `--source-root`, `--repo` without `--rev`, `--rev` with `--manifest`, `--strict` without `--vendor-root`, `--digest` with any command but `check`, and `update` with `--vendor-root` or `--rev`.

## How the App pins it

The App records two values for its vendored copy: the kitguide-data **source SHA** it copied from, and the **digest** at that SHA (the `digest` in `contract/vendor-set.json` at that commit). Its CI (App slice C2, a separate paired slice) checks out kitguide-data at the source SHA and runs:

```
python3 scripts/contract_digest.py check --rev <source SHA> \
    --vendor-root <app>/contract/waypoint-v1 --digest sha256:<pinned digest> --strict
```

That proves the bytes the App ships equal the files at the source SHA, and that their digest is the App's own pin. `--digest` overrides the commit's manifest pin. This repo's own CI already enforces that pin at every commit (`RealRepo` in `tests/test_contract_digest.py`). To check the pin explicitly as well, run the same command once without `--digest`. A Windows checkout with CRLF line endings fails as `MISMATCH` with a CRLF hint. Fix the checkout (for example `.gitattributes` `-text` on the vendored files); never normalise the files.

## How to update (a deliberate, paired contract change)

1. In a paired contract slice (KITGUIDE §6, MODULE §2): add the new contract version (never edit a merged file in place, MODULE §2.2), and add it to `files` or `not_vendored` in `contract/vendor-set.json`.
2. Run `python3 scripts/contract_digest.py update`, then `check`.
3. Commit the change and the new pin together. The App slice then copies the files from that SHA and updates its `{source SHA, digest}` pin.

## Known limits

These are not fixed. They are documented so that nobody relies on them.

- **Ancestors of a root, and parent swaps.** The guard checks each root itself and every component below it with `lstat`. It does not inspect the directories above a root; those are the caller's responsibility. A file is checked with `lstat` component by component, then opened by path with `O_NOFOLLOW` on the last component only. A concurrent writer who swaps a parent directory for a symlink between those two steps is not detected. The guard is for a checkout nobody else is writing to.
- **`update` race window.** The manifest's identity is compared with an `lstat` immediately before `os.replace`. A change in the instant between that `lstat` and the replace is still overwritten. So is a writer that rewrites the file in place with the same size within one mtime tick of the filesystem, or one that writes through a descriptor it opened earlier (its bytes go to the replaced file). Closing that window would need a lock that every writer honours, and there is none. Run `update` only when nothing else edits the manifest.
- **An escaped `digest` key.** A manifest that spells the key with a JSON escape (for example `"diges\u0074"`) parses as `digest`, but `update` cannot find the literal `"digest": "sha256:..."` text to rewrite. It refuses (exit 2) and writes nothing. `check` and `compute` are not affected.
- **`--repo` need not be a repository top level.** git discovers the repository upward from `--repo`, so a subdirectory of a repository works and reads that repository. The rev still has to exist there, so this cannot verify a different repository's commit.
- **git older than 2.44** ignores `GIT_NO_LAZY_FETCH`. See the top of this document.

## Failure audit

Every filesystem, git and write call in the script, and how a failure there ends. None of them ends in a traceback, in exit 0 or exit 1, or in "absent". Only a path where nothing exists (`FileNotFoundError` on a component) is absent. All tests are in `tests/test_contract_digest.py`.

| Call site | Failure | Exit | Test |
|---|---|---|---|
| `check_dir` `os.lstat` (source / vendor root, `--repo`, `--manifest` directory) | missing, I/O error, NUL in the path | 2 | `test_missing_source_root`, `RootsGuarded.test_root_lstat_failure_is_refused`, `test_nul_in_any_path_argument_is_refused` |
| `check_dir` result | symlink (also `link/`, `link/.`), not a directory | 2 | `test_symlinked_source_root_is_refused`, `test_symlinked_vendor_root_is_refused`, `test_symlinked_repo_is_refused`, `test_root_that_is_a_file_is_refused`, `ExplicitManifestGuarded.test_symlinked_parent_is_refused_for_check_and_update`, `ExplicitManifestGuarded.test_parent_that_is_a_file_is_refused` |
| `check_dir` `os.scandir` | cannot be listed | 2 | `test_root_that_cannot_be_listed_is_refused`, `test_root_without_read_permission_is_refused` (skips as root) |
| `check_dir` listing iterated to the end (source / vendor root, `--repo`, `--manifest` directory, `update` re-check) | I/O error at any entry after a successful open | 2, nothing written | `ListingsIteratedFully.*` |
| argument values (`--source-root`, `--vendor-root`, `--repo`, `--manifest`, `--rev`, `--digest`) | empty or all-whitespace (also `--flag=`); given means `is not None`, never truthiness | 2, before anything is read | `EmptyArgumentsRefused.*` |
| path arguments (`--source-root`, `--vendor-root`, `--repo`, `--manifest`) | a `..` segment (`absent/..`, `link/..`, `..`); `--manifest file/.` or `file/` (never normalised, so the OS refuses it) | 2, nothing read or written | `WrongTreeArguments.*`, `ManifestExclusionByPath.test_manifest_given_by_another_spelling_is_still_skipped` |
| argparse (`Once` action) | any option given twice, also `--flag=` spellings and `--strict` / `--json` | 2 (usage error, `given more than once`) | `RepeatedOptions.*` |
| `DirTree._resolve` `os.lstat` per component | I/O error, permission; symlink or file parent | 2 | `ReadPathsFailClosed.test_lstat_failure_on_a_parent`, `test_unreadable_contract_subtree_is_refused`, `test_symlinked_manifest_parent_is_refused`, `test_parent_that_is_a_file_is_refused` |
| `read_file` `os.lstat` | I/O error; symlink, non-regular, over 1 MiB | 2 | `test_lstat_failure_on_a_file`, `test_symlinked_source_file`, `test_non_regular_files`, `test_oversize_file` |
| `read_file` `os.open` (`O_NOFOLLOW`, `O_NONBLOCK`) | permission, I/O error | 2 | `test_unreadable_file_is_refused_not_missing` (skips as root), `ReadPathsFailClosed.test_open_failure`, `UnclassifiedRead.test_open_failure_on_unclassified_is_refused` |
| `read_file` `os.fstat` | I/O error; not regular after open (swap race) | 2 | `test_fstat_failure`, `test_fstat_says_not_regular` |
| `read_file` `read` | I/O error; grew past 1 MiB | 2 | `test_read_failure`, `test_oversize_file` |
| unclassified schema read (tree and `--rev`) | unreadable, over 1 MiB, open failure, `cat-file` failure | 2 | `UnclassifiedRead.*`, `GitPathsFailClosed.test_oversize_unclassified_blob`, `test_cat_file_failure_on_unclassified_schema` |
| `DirTree.files` `os.scandir` | cannot open or iterate | 2 | `test_scandir_failure_is_refused`, `test_vendor_scandir_failure_is_refused_with_or_without_strict`, `test_unreadable_vendor_subtree_is_refused` (skips as root) |
| `DirTree.files` `DirEntry.stat` | I/O error; symlink, non-regular, bad name | 2 | `test_entry_stat_failure_while_listing`, `test_symlinked_directory_under_scan_root_is_refused`, `test_non_utf8_or_control_names_are_refused` |
| `name_problem` (manifest paths, listed names in a tree, commit or vendor root) | C0, DEL, C1 (U+0080 to U+009F, such as U+0085), U+2028, U+2029 | 2 | `PathCharacters.*`, `UnicodeControls.*` |
| `reconcile` (read results against the listing taken afterwards) | a file read OK is not in the listing, or a file found absent is (deleted or created meanwhile) | 2 (`changed while it was being checked`) | `ChangedWhileChecking.*` |
| per-file result | source, vendor or both missing | 1, side named (`source`, `vendor`, `both`), digest `null`, `update` never pins | `MissingSides.*`, `test_missing_vendor_file_is_drift_and_no_digest` |
| `DirTree.files` walk depth | very deep tree (iterative walk, no recursion limit) | 1 or 0 as the tree says | `test_deep_tree_is_listed_without_recursion_limit` |
| `os.path.realpath(..., strict=True)` (manifest inside a vendor root, vendor root) | OSError, also an `lstat` error inside the stdlib on an ancestor (the default `strict=False` would swallow it) | 2 | `test_realpath_failure`, `RealpathStrict.*` |
| `git` `subprocess.run` | git missing or cannot start, NUL in an argument | 2 | `test_git_missing`, `test_nul_in_any_path_argument_is_refused` |
| `git` environment | caller `GIT_*` removed; `GIT_NO_LAZY_FETCH=1`, `GIT_TERMINAL_PROMPT=0` set: a blob missing from a partial clone is not fetched (git 2.44 or newer) | 2, nothing fetched or written | `GitEnvironment.*` (the partial-clone test skips on git older than 2.44) |
| `git rev-parse` | non-zero exit, garbage output, anything but exactly one object id and a newline | 2 (unknown rev) | `test_unknown_rev`, `test_rev_parse_prints_garbage`, `GitOutputStrict.test_rev_parse_*` |
| `git ls-tree` | non-zero exit, malformed or non-UTF-8 output; output not ending in NUL (truncated), an empty record, a record naming a path other than the one requested (or not under it with `-r`), a name twice | 2 | `test_ls_tree_fails`, `test_ls_tree_garbage_or_non_utf8`, `GitOutputStrict.test_ls_tree_*` |
| `git ls-tree` entries | symlink, submodule (gitlink), tree where a file is expected, blob over 1 MiB | 2 | `test_rev_symlink_refused`, `test_gitlink_at_a_listed_source_is_refused`, `test_gitlink_under_a_scan_root_is_refused`, `test_symlinked_parent_is_refused_not_missing`, `test_rev_oversize_refused` |
| `git cat-file` | non-zero exit, blob shorter or longer than listed, bytes whose git object id is not the listed one | 2 | `test_cat_file_fails`, `test_short_blob`, `GitOutputStrict.test_cat_file_same_length_other_bytes` |
| `write_pin` re-check (`check_dir`, `read_file`) | directory swapped for a symlink, manifest changed since it was read | 2, nothing written | `test_parent_swapped_for_a_symlink_after_it_was_read`, `test_manifest_changed_after_it_was_read` |
| `write_pin` re-read (`lstat`, `open`, `fstat`), temp file (`make_temp_file`: mkstemp's contract and retry rule, at most `TEMP_NAME_ATTEMPTS` = 16 names, where `tempfile.mkstemp` on Windows tries `tempfile.TMP_MAX` names in a directory whose ACL denies creating files) | I/O error, read-only directory, no usable temp name | 2, nothing written (`manifest: cannot prepare the update: ...; nothing written`) | `UpdateFailsClosed.test_lstat_fails`, `test_temp_file_creation_fails`, `test_temp_names_exhausted_is_bounded`, `test_read_only_directory` (skips as root), `tests/test_bounded_temp.py` |
| `write_pin` identity check (`os.lstat` right before `os.replace`) | manifest rewritten or replaced after the re-read (device, inode, size or mtime differ) | 2, nothing written, temp removed | `UpdateRace.*` |
| `write_pin` write, `os.fsync`, `os.fchmod` (`os.chmod` without `fchmod`), `os.replace` | I/O error | 2, manifest unchanged, temp removed | `test_fsync_fails`, `test_chmod_fails`, `test_replace_fails` |
| `write_pin` `os.unlink` of the temp file | fails after a failed write | 2, manifest unchanged, the leftover temp file is named | `test_replace_and_cleanup_fail` |
| `emit` of the report or `--json` refusal (write and flush inside `main`) | stdout `None` (closed at start), write or flush error (`/dev/full`, pipe with no reader) | 2 (stderr says so, and says if `update` already wrote the pin); the command-line entry point then points the descriptor at `os.devnull` so the shutdown flush cannot turn it into 120 | `test_output_failure_is_refused_not_ok`, `OutputFailures.*` (real processes) |
| anything else in `main` | unexpected exception | 2 (`internal error`); `KeyboardInterrupt` is not caught | `test_unexpected_exception_is_refused`, `test_keyboard_interrupt_is_not_swallowed` |
