# Verified facts: overrides loader and confidence labels

KITGUIDE goal: facts the player can trust.

`scripts/verified_facts.py` reads the verified-facts overrides file and prints each key fact with its value,
its source and a confidence label.

## Where the overrides file is
The path comes from `config/verified_facts.json`, key `overrides_path` (committed value
`history/verified-facts.jsonl`). A relative path is relative to the repo root; an absolute path is used as
given. `--config PATH` names another config file. No path is hardcoded in the code. If the config file or the
overrides file is missing, the run uses no overrides and prints one line:
`VERIFIED FACTS: overrides file not found; continuing with no overrides`. That is the normal case on the PC,
which has no `history/` folder. A config file that exists but is not valid JSON, has another `format`, or has
no usable `overrides_path` exits 2 with one fixed line and no path. `history/` is gitignored, so the real
overrides file is never committed.

## File shape and malformed lines
Append-only JSONL, schema `verified-facts/v1`. Fields: `schema`, `recorded_at`, `kind`, `profession`,
`recipe`, `field`, `value`, `confidence`, `evidence`, `overrides` (list of `{source, value}`), `reported_by`.
A key is (`kind`, `profession`, `recipe`, `field`); the newest (last) valid line in the file wins
(`recorded_at` is not used for ordering). Blank lines are ignored. Every line goes through one parse
chokepoint, and ANY exception there (including RecursionError), a bad schema, key field, value, confidence,
`recorded_at` or `overrides` entry, `NaN`, `Infinity`, a non-finite number such as `1e999`, a repeated member
name, or JSON nested deeper than 8 container levels (the line object is level 1) makes the line malformed: it
is skipped and counted in `skipped_malformed`, never replaces a valid fact, and file content never crashes the
loader. A UTF-8 BOM and CRLF are accepted. `evidence` and `reported_by` are never in the output or the log.

## Trust order and confidence
Trust order, highest first: in-game confirmation > saved addon data > Wowhead Forever >
warcraft-forever MCP/Polestar > Mastercraft static DB > ForeverDB > unconfirmed override (last).
Mastercraft counts as the static DB. A closed table maps a label only after strip and casefold, and only
if every character is then ASCII (no ligature or lookalike matches); there is no substring or token
matching, and only labels it marks in-game can give `confirmed_in_game`. Any other label is kept as written,
ranks after all known sources, never confirms and never votes for `two_sources_agree`.
Confidence labels: `confirmed_in_game`, `two_sources_agree`, `single_source`.
- With an override, the override value wins and its recorded confidence is the label. Its source is
  in-game confirmation when confirmed in game, else the highest-ranked listed source with the same value,
  else `unconfirmed override`.
- Without an override, `--facts` supplies source values. The highest-ranked source gives the value. The label
  describes that value: `confirmed_in_game` if an in-game source states it, `two_sources_agree` if two
  different sources state it, otherwise `single_source`.
- Disagree rule: `values` lists every value with its source, the override first, then the sources in trust
  order. `disagreement` is true when any listed value differs from the fact value.

## Output
`{"format": "verified-facts", "schema_version": 1, "skipped_malformed": N, "facts": [...]}` on stdout, or to
`--out PATH`, same bytes (ASCII, LF). Each fact: `kind`, `profession`, `recipe`, `field`, `value`, `source`,
`confidence`, `disagreement`, `recorded_at` (the age basis: the override line's time, or null, never 0) and
`values` (`{value, source, override, recorded_at}`), sorted by key. Not a contract/v1 file. One summary line
goes to stderr; an unexpected error prints its type only and exits 2; a refused `--facts` path prints a fixed line. Tests: `tests/test_verified_facts.py`, fixtures in `tests/fixtures/verified_facts/`.
