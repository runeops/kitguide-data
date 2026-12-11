# Tracked characters (LED-52)

- `config/tracked_characters.json` is a synthetic example with placeholder names (Testa Banker and so on). The test `tests/test_tracked_characters_hygiene.py` fails if it holds any other name.
- The real roster lives in `config/tracked_characters.local.json` (gitignored, same format and schema). Keep it out of commits.
- Loading order (`waypoint.tracked_items.characters_path`): an explicit `--tracked-characters` path as given, else the local file when it exists, else the committed example, else the copy bundled in the PC zip.
- A local file that exists but is invalid (bad JSON, schema error, a folder, a dangling link) stops the run. It never falls back to the example.
- `source_health` reports the file name and sha256 of the roster it actually read.
- The PC zip carries only the synthetic example. On the PC the order is `--tracked-characters`, else `tracked_characters.local.json` in the Waypoint folder (the parent of `engine\`, else `%USERPROFILE%\Waypoint`; `tracked_items.pc_local_path`), else the placeholders with one `WAYPOINT WARNING` line on stderr. The owner places the local file once; a reinstall of `engine\` keeps it. Until then the box flags `pc_config_mismatch`.
- Tests that use the real-character fixture saves rebuild that roster from `tests/fixtures/daily_snapshot/full/expected.json` (`hyg.pin_fixture_roster`), so they pass with or without a local file.
- Older commits still hold the real names. A history rewrite is the owner's call.
