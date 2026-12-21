# D-027 rehearsal: version rows (Ring 0 synthetic fixture)

D-027 (the guild addon version check) says: unknown stays unknown, never a guessed version. `waypoint.toc_reader.version_rows(scan, *, expected_folders=())` turns a `scan_addons_dir` document into version rows for a rehearsal, with synthetic addons only. It is pure: it reads nothing and changes nothing, and it is not part of the CLI or any bundle.

## Rows

Each row is `{"folder": str, "version": str, "reason": str | None}`. A known version is echoed as the reader parsed it, with `reason: null`. Otherwise `version` is the literal `"Unknown"` and `reason` is one of the closed set:

| reason | when |
| --- | --- |
| `not_installed` | the folder is in `expected_folders` but not in the scan (exact, case-sensitive match) |
| `no_toc`, `no_selected_toc`, `toc_too_large` | the addon's record status (no TOC could be read) |
| `missing_version` | status `ok`, no issue on `## Version`, and no non-blank `## Version` value |
| `version_placeholder` | status `ok`, and `## Version` holds an unsubstituted `@...@` packager token |
| `invalid_version` | status `ok`, and `## Version` has another issue (duplicate, too long, conditional, invalid), or its value is `Unknown` in any case (for example `unknown`, ` Unknown `) |

Rows are sorted by `(folder.casefold(), folder)`, the order `scan_addons_dir` uses. Duplicate names in `expected_folders` count once.

Malformed input fails closed with `TocError`: a scan that is not a document with an `addons` list of records, an addon with an invalid folder name or an unrecognized status, a folder listed twice, a status `ok` record without a fields object and an issues list of objects, or an `expected_folders` that is a string or holds an invalid folder name. Refusal messages never echo a folder name.

## Fixture

`tests/fixtures/d027_rehearsal/addons/` holds four synthetic addons:

- `RehearsalKnown`: `RehearsalKnown_Forever.toc` with `## Version: 1.4.2`.
- `RehearsalNoVersion`: a TOC without `## Version`.
- `RehearsalPlaceholder`: `## Version: @project-version@`.
- `RehearsalNoToc`: a folder with only `readme.txt`.

`expected-version-rows.json` is the exact output of `version_rows(scan, expected_folders=("RehearsalKnown", "RehearsalMissing"))`: `RehearsalMissing` is expected but not installed. `tests/test_d027_rehearsal.py` checks the fixture, every reason, sorting, deduplication and the fail-closed cases.
