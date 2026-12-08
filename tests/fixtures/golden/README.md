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
