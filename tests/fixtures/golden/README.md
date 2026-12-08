# Golden App exchange fixtures (KGD-e2e-golden-exchange-v1)

A real-data end-to-end gate: the two App exchange files below are produced by the real builders from one
anonymized real daily snapshot. `tests/test_golden_exchange.py` regenerates both and fails on any byte of drift.

## Files

| File | What it is |
| --- | --- |
| `snapshot.json` | Input. A projection of the real 2026-12-07 daily snapshot (a v5 day), anonymized and upgraded to v6: only `format`, `schema_version` (6), `date` and per character `name`, `surname`, `display_name`, `slug`, `cooldowns`, `professions`. Not a full daily snapshot and not validated against the v6 schema. Box-side only: the App must not read it as a contract. |
| `profession-cooldowns.json` | cooldowns/v1 (`contract/v1/profession-cooldowns.schema.json`), written by `scripts/cooldowns_export.py` `export()`. |
| `profession-skills.json` | skills/v1 (`contract/v1/profession-skills.schema.json`), written by `waypoint.skills_exchange` `build()` and the shared `dumps()`. |
| `MANIFEST.json` | Source date and schema_version, `upgraded_from_v5`, the frozen `generated_at` and the sha256 of the snapshot and both fixtures. |

## Format

- UTF-8 JSON, LF only, two-space indent, one trailing newline, key order as the shared `dumps()` writes it.
- Envelope `{format, schema_version 1, generated_by "waypoint", generated_at, characters[]}`; `generated_at` is
  frozen at `2026-12-07T19:00:00Z`, so no wall-clock time appears anywhere.
- `characters[]` holds five placeholders in roster order: `Goldfix Alpha`, `Bravo`, `Charlie`, `Delta`, `Echo`
  (`display_name` is the join key). Unknown is null, never 0 and never [].

## Anonymization and the v5-to-v6 upgrade

- Characters are renamed by roster index. No guild, GUID, hostname, email, gear, day diff or auction data.
- Real values are copied unchanged: cooldowns and professions (name, skill, max). Unknown stays null.
- In `snapshot.json` the last two characters keep `display_name` null, as in the real day, so the cooldowns
  golden exercises the shared fallback (`waypoint/display_name.py`, name and surname). The exchange files
  still name them `Goldfix Delta` and `Goldfix Echo` (KGD-display-name-helper-v1: no fixture byte changed).
- The cooldowns exporter reads v6 only, so the v5 day was upgraded to v6 by the box-only anonymizer (the four
  v6 character fields null with the reason "not in a v5 day (golden upgrade)"). The full anonymized snapshot,
  with every missing reason, stays on the box; only the projection is committed, and the exporter gives the
  same bytes from both. No test or product module performs the upgrade.
- Skills: no Mastercraft save copy exists on the box, so the skills file is built from an in-memory Mastercraft
  table holding only the snapshot's professions (icon null). `updated`, `updated_ct` and `history` are null.

## Refresh from a v6 day

1. Anonymize the newest real v6 day with the box-only anonymizer (outside the repo); never commit a raw day
   or a full snapshot.
2. Replace `snapshot.json` with the projection of its output (the keys above, unchanged values). Set `SOURCE`
   in `tests/test_golden_exchange.py` to the day's date and schema_version (`upgraded_from_v5` false).
3. Run `python3 -B tests/test_golden_exchange.py --write`, then `python3 -B -m unittest tests.test_golden_exchange`.
4. Review the diff: only real values may change. Tell the App: its copies of the fixtures change too.

## Raid readiness (KGD-golden-raid-readiness-v1)

| File | What it is |
| --- | --- |
| `snapshot-v6.json` | Second input, used only for raid-readiness: the full anonymized real 2026-12-08 day (the first v6 day) minus its top-level `wayscribe_note`. That required v6 const names the player, so it is never committed: the test reads it from `contract/v6/daily-snapshot.schema.json` and adds it in memory to a temp copy. The file alone is therefore not valid against the v6 schema (asserted), and valid once the const is added (asserted). Every null character field has a missing reason. |
| `raid-readiness.json` | raid-readiness/v1 (`contract/v1/raid-readiness-exchange.schema.json`), written by `scripts/raid_readiness_export.py` `export()` at `MANIFEST.json` `raid_readiness.generated_at` (`2026-12-08T12:00:00Z`, frozen). |

- Design choice (a): a second input, so `snapshot.json`, `profession-cooldowns.json` and `profession-skills.json`
  are unchanged and the App's asserted cooldowns and skills values do not move. Moving every golden to a v6
  day is a later refresh slice.
- Values are the real day's, copied unchanged; unknown stays null. The two characters whose `display_name` is
  null in the day get the exporter's shared fallback (name + surname). The exchange file carries no reason
  text: null means unknown.
- Drift is per input: an edit of `snapshot-v6.json` or `raid-readiness.json` drifts only `raid-readiness.json`.
  Both inputs are pinned by their `MANIFEST.json` sha256, so an input edit the exporters do not read (gold,
  date, whitespace) still drifts every fixture built from that input.
- Refresh: replace `snapshot-v6.json` with the anonymizer's output minus `wayscribe_note`, set `RAID_SOURCE` in
  the test, then run the `--write` and unittest steps above and review the diff.

## FORWARD TO APP

Real values in `raid-readiness.json` the App can assert (all change with a new real day or a rebuild; the
names, levels and xp of past runs do not):

1. `characters[0].durability_min.fraction` is `0.9866666666666667`.
2. `characters[0].bags`: `free` 28, `total` 90.
3. `characters[0].attune_guide_steps_raw.entries`: 4 entries; first `blackrock-depths:prison-cell-key` with
   no stops, second `blackrock-depths:shadowforge-key` with stops `q3801`, `q3802`.
4. `characters[0].instance_runs.runs`: 20 runs; first `The Hall of Thanes` level 20 xp 5943, last
   `Blackrock Depths` level 58 xp 83338.
5. `characters[3]` and `characters[4]`: all four fields null (the unknown state; characters 2 and 3 have
   null `attune_guide_steps_raw` and `instance_runs`), `display_name` `Goldfix Delta` and `Goldfix Echo`
   via the fallback. Stable until the roster changes.
