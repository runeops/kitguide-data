# Contract v4

- `daily-snapshot.schema.json`: `waypoint-daily-snapshot`, schema_version 4 (T-007).
  Changes from v3 (`../v3/daily-snapshot.schema.json`):
  - `characters[].wayscribe` (required; null with `missing.wayscribe` when the
    character has no `Wayscribe.lua`: unknown, never 0). Read in place from
    `WTF/Account/<ACCOUNT>/<realm>/<Name>-<Surname>/SavedVariables/Wayscribe.lua`
    by `waypoint.wayscribe` (box and PC bundle). Fields: `addon_version`,
    `schema` (1), `source` (file, sha256, bytes, modified_ct),
    `legacy_point_spends` (always null), `totals` (through the report date:
    sessions, played_seconds, open_sessions, skill_ups, first_session_ct) and
    `days` (CT days report_date-6 .. report_date with activity: played_seconds,
    sessions with start/end and seconds_this_day (end and seconds clipped at
    the end of the report date, like totals), open_sessions, skill_ups per
    skill line with kind profession/weapon, skill_ups_total, deaths,
    legacy_completions).
  - top-level `wayscribe_note` (const, every snapshot):
    "Wayscribe does not record Legacy point spends. Legacy completions are listed as Wayscribe saved them; no spend is inferred from completions or journals. Spends stay whatever Nathan reports."
  - `day_diff.characters[].wayscribe`: played_seconds / sessions / skill_ups
    totals from -> to with delta (null when unchanged); `not_compared` may
    list `wayscribe` (null on either day).
  - Top-level `sources` is unchanged (Mastercraft / Polestar only, so T-005's
    `taken_at` keeps its meaning); the journal's file hash is in
    `characters[].wayscribe.source`.
  A v3 snapshot is read as history (`day_diff`, `import_snapshot`,
  `leather_prices`; validated against `../v3/`, never rewritten; see
  `../v3/README.md`). A v2 or v1 snapshot is never diffed against and v3 PC
  output is never read with `--pc-json`: both exit 2 naming both versions.

Version rule: see `../v1/README.md` ("Waypoint-internal formats").

## Optional `skipped` (R3b1, 2026-12-05)

Top-level `skipped` is optional and left out when empty, so a run where nothing was denied prints the
same bytes as before. Each entry is `{reason: "CREDENTIAL_PATH_DENIED", rule, kind: "file" | "dir", scan}`
(`scan` is `wayscribe` today): a scan child the credential/token/config deny rule refused, never statted or
opened. `kind` is what the scan looks for there; `rule` has the matched name or word removed; never a path
or a component name. `--pc-json` carries only well-formed entries (`rule` is one of `safe_rule`'s fixed texts,
an enum; `scan` is `wayscribe`), else exits 2. The writer omits the key when empty; the stdlib validator cannot
express minItems. schema_version stays 4:
Lead's ruling 3 of 2026-12-05 14:44 CT ("a minor, additive contract bump that old readers can ignore") is an
exception to the v1 version rule, which is otherwise unchanged.

## Wayscribe 0.1.1 / schema 1, as found on the PC (2026-11-27)

Inspected read-only in place (no copy out of the WoW folder); identifiers
replaced by placeholders. Per character, `WayscribeCharDB`:

| Key | Shape | T-007 reads |
|---|---|---|
| `schema` | integer 1 | yes: anything else exits 2 |
| `meta` | `addonVersion` "0.1.1", `name`, `class`, `guid`, `created`, `seq`, `clientBuild`, `interface`, `rollup` | `addonVersion` only (never `guid`) |
| `months[YYYYMM].sessions` | array of `{s = start, e = end}` (Unix epoch seconds) | yes |
| `months[YYYYMM].days[YYYYMMDD]` | key = America/Chicago calendar day; `records` + `counters` | yes |
| `…days[D].counters.skill[skillLine]` | profession skill-ups that day | yes |
| `…days[D].counters.weaponSkill[skillLine]` | weapon skill-ups that day | yes |
| `…days[D].counters` other | `jumps`, `travel`, `gold`, `quests`, `gather`, `nodes` | no |
| `…days[D].records[]` | `{ts, id, type, data, v, first?, bf?}`; types seen: LEGACY_CHALLENGE (`data.challenge`, `data.name`; `bf = true` = back-filled at 23:59:59 CT of its day), DEATH, LEVEL_UP, FIRST_VISIT, PROFESSION_LEARNED, PROFESSION_RANK, REPUTATION, TELEPORT, HOME, FLIGHT_PATH, GEAR | DEATH (count), LEGACY_CHALLENGE |
| `months[M].rollup` | per-month sums of the above | no (recomputed from days) |
| `state` | current `professions` / `weaponSkills` (`name`, `rank`, `max`), `legacy.done`, `level`, `gold`, `gear`, `reputation`, `session`, … | skill-line names only |
| `players` | other players met | never |
| `firsts`, `notes`, `charted` | misc | no |

`WayscribeFootstepsDB` (same file) holds compressed paths: never read out.
Account-level `SavedVariables/Wayscribe.lua` (`WayscribeDB`: schema 1,
`characters` keyed by GUID with name / savedAt / seq, `log`, `settings`) is
not opened.

Live data on 2026-11-27: Runestorm 16 sessions (Nov 23–27 CT, 18 h 45 m),
Rootweaver 6, Soulmender 5; Galefang and Oathforge have no file yet. Every
saved session had an end time; an open session (no `e`) is still handled
(counted, never given a length). Wayscribe keeps no played-time total
(`/played` stays Mastercraft's `played_seconds`): session time covers only
time since Wayscribe was installed (Nov 23).

## Deploy (after Nathan merges; T-003 pattern)

0. Before merging: back up `waypoint.db`, then import every v3 day not yet in
   it (`python3 -m waypoint.import_snapshot`, T-005). (Since KG-WP-reportfix
   `import_snapshot` also reads v3 days, so a v3 day left unimported can
   still be imported later.)
1. On the box, before any run dated after the merge, move every v3
   `snapshots/<date>.json` into `snapshots/v3-archive/` (subfolders do not
   match `<date>.json`). The v3 files need PC data to regenerate, so archive
   rather than regenerate; the first v4 day gives `day_diff` `first_run`.
   (Since KG-WP-reportfix this step is optional: v3 days left in
   `snapshots/` are read as history, and the first v4 day diffs against the
   last v3 day with `wayscribe` in `not_compared`.)
2. Copy the new zip to the PC and check its sha256 (dist-pc/README.md)
   before any PC run. Output of the old v3 zip passed as `--pc-json` exits 2.
3. Waypoint updates the routine prompt for `characters[].wayscribe`,
   `wayscribe_note` and `day_diff…wayscribe`.
