# T-005 import fixtures (synthetic)

`snapshots/2026-11-23.json` is a daily-snapshot v3 document made from
`tests/fixtures/daily_snapshot/prev_snapshots/expected-full-2026-11-23.json`
with every character renamed (Testa Banker / Second / Third / Fourth / Fifth)
and config / source sha256 values zeroed. Testa Fourth has no saved data
(`sources: []`), like a character neither addon has seen yet. No real player
names, GUIDs or machine identifiers. Validates against
`contract/v3/daily-snapshot.schema.json`.
