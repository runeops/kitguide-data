# T-004 leather price fixtures (synthetic)

- `snapshot-2026-11-23.json`: a daily-snapshot v3 document made from
  `tests/fixtures/daily_snapshot/prev_snapshots/expected-full-2026-11-23.json`
  with every character renamed (Testa Banker / Second / Third / Fourth / Fifth),
  config and source sha256 values zeroed, and the first character's Rugged
  Leather (8170) counts set by hand to bags 37 + bank 100 + mail 0 = 137 / 600.
  Validates against `contract/v3/daily-snapshot.schema.json`.
- `us-111-leather.json`: hand-written us-111 prices file (contract v1 ah-prices)
  for 8170 Rugged Leather and 15407 Cured Rugged Hide. Prices are made up.
- `us-111-no-hide.json`: the same without 15407 (no listing).
- `us-110-wrong-house.json`: the same file labelled us-110 (PvP Alliance); must be rejected.
