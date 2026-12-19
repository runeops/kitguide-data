# Patch impact (patch-impact/v1, Coach)

`waypoint/patch_impact.py` matches the headings and titles of saved Forever news items against an addon list and
writes evidence rows. It is pure and offline: `build(items_doc, addons_doc, generated_at)` reads nothing from the
network, disk, a database, the environment or the clock (`generated_at` is a parameter). `dumps(doc)` gives the same
bytes for the same inputs; `read(raw)` validates bytes. Every refusal is a `PatchImpactError` with fixed text.

The output is **evidence only**: a name match, never a judgement on whether an addon works. An addon with no match has
no row; unknown stays unknown. The no-judgement wording rule covers the text the matcher writes (keys, `confidence`,
`evidence_note`, `reason`); source titles and headings are quoted as published. The three schemas are dicts in the module and are **box-internal**, not vendored
contracts (nothing under `contract/`). Promoting the output to a contract is a later paired slice.

## Inputs
- News items: `{"format": "patch-impact-news-items", "schema_version": 1, "items": [{"id", "url", "title",
  "published_at", "headings": [...]}]}`. `url` must be https on an official news host
  (`news_feed.is_official_url`); `published_at` is UTC `2026-12-01T18:00:00Z` and not after `generated_at`; `headings`
  come from the saved hotfix page and may be `[]`.
- Addons: `{"format": "patch-impact-addons", "schema_version": 1, "addons": [{"name": "Goldfix Bars",
  "folders": ["GoldfixBars", "GoldfixBars_Options"]}]}`. Folder names hold no `/` or `\`.
- Limits: 500 items, 200 headings per item, 500 addons, 20 folders per addon, 300 characters per text (id 80).
  Refused: a repeated JSON key, NaN or Infinity, bytes that are not UTF-8 JSON, a wrong `format` or `schema_version`,
  an extra or missing key, a duplicate item id, a duplicate addon name or folder (case-insensitive), and an addon
  name, folder, title or heading that is empty after trimming.

## Matching rule
Tokens are the lowercase NFKC alphanumeric runs of a text, also split at CamelCase, `_`, `-` and digits
(`GoldfixBars_Options` -> `goldfix bars options`). STOP words (`bars`, `frames`, `tooltips`, `ui`, `map`, ... 25 in
all, `patch_impact.STOP`) never match alone. Each item's headings and its title are matched (`heading_from`).
- `likely`: the tokens of an addon folder (`matched_on: folder`) or of its name (`name`) appear as a contiguous run in
  the heading, and the run has a non-STOP token. The longest run wins; a folder beats the name at equal length.
- `possible`: no likely match, but one non-STOP token of 5+ characters from the addon's name or folders is a whole
  token of the heading (`matched_on: token`). `Goldfix` alone gives possible; `Test` (4 characters) or `Bars` alone
  gives nothing.
- One row per (addon, item, heading text): the strongest, and the first seen on a tie (headings before the title).

## Output
`{"format": "patch-impact", "schema_version": 1, "generated_at", "evidence_note", "counts": {"items", "addons",
"matches"}, "matches": [{"addon", "source": {"id", "url", "title", "published_at", "age_days"}, "heading",
"heading_from", "confidence", "matched_on", "matched_text", "reason"}]}`. `evidence_note` is a fixed constant;
`reason` is fixed text per `matched_on` and quotes nothing; the matched text is in `matched_text`. `age_days` is whole days from `published_at` to
`generated_at`. Rows are sorted by addon (case-folded), `published_at` newest first, item id, `heading_from`, heading;
keys in schema order, 2-space indent, LF, trailing newline. `read()` also checks counts, order, reasons and ages.

Tests: `tests/test_patch_impact.py`; golden `tests/fixtures/patch_impact/expected.json`, refreshed with
`python3 -B tests/test_patch_impact.py --write`.
