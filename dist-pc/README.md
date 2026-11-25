# Waypoint PC bundle (T-002, tracked items and roster T-003)

Read-only daily snapshot for Nathan's PC, schema_version 3. Stdlib only,
Python 3.12, no pip, no network. From `--input` it opens only
`SavedVariables\Mastercraft.lua` and `SavedVariables\Polestar.lua` (exact
names; it does call `os.listdir` on the SavedVariables folder once as a
readability probe and ignores the listing). The roster and tracked-items
configs are read from inside the zip; the only other file it opens is one you
name with `--tracked-characters` / `--tracked-items`. It refuses any
`--input`, `--tracked-characters` or `--tracked-items` path with a
credential/config name in it (Config.wtf, config-cache.wtf, auth.json, cap_sid, .sandbox-secrets,
.codex, token, secret, credential), and prints one JSON document to stdout.
The output names input files only (`SavedVariables/Mastercraft.lua`), never
the folder path. It writes no files: run from the zip it compiles in memory,
and `-B` stops `.pyc` files in any case.

- File: `waypoint-pc.zip` (188217 bytes, stored, not compressed)
- sha256: `c23ee60851626cff8e5e7c6582a200ef852ca1d1d2417731ae8db6c5eabddca3`
- Install location: `$env:USERPROFILE\Waypoint\engine\waypoint-pc.zip` (copy the zip only; do not unzip)
- Built by `python3 scripts/build_pc_bundle.py` (reproducible; `--check` verifies).

`$env:USERPROFILE` / `$env:LOCALAPPDATA` are PowerShell's own variables for
`C:\Users\<user>` and `C:\Users\<user>\AppData\Local`. Replace `<WOW>`
with the WoW install folder and `<ACCOUNT>` with the account folder name; read
both on the PC and never write them into the repo.

## Verify

```powershell
(Get-FileHash "$env:USERPROFILE\Waypoint\engine\waypoint-pc.zip" -Algorithm SHA256).Hash.ToLower()
```

Must equal the sha256 above.

## Run (PowerShell)

Primary, full interpreter path:

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -B "$env:USERPROFILE\Waypoint\engine\waypoint-pc.zip" --input "<WOW>\_forever_\WTF\Account\<ACCOUNT>"
```

Alternative, Python launcher:

```powershell
py -3.12 -B "$env:USERPROFILE\Waypoint\engine\waypoint-pc.zip" --input "<WOW>\_forever_\WTF\Account\<ACCOUNT>"
```

In cmd.exe drop the leading `& ` and use `%LOCALAPPDATA%` / `%USERPROFILE%`.
`--date YYYY-MM-DD` is optional (default: today in CT). The characters
reported (WAYPOINT.md roster) and the tracked items (T-003, e.g. Rugged
Leather 8170) come from the configs inside the zip; `--tracked-characters
<file>` and `--tracked-items <file>` override them (same credential-name guard).

Exit 0: JSON on stdout (UTF-8), `pc_status` "ok", "offline" (folder missing or
unreadable) or "no_data" (no Mastercraft.lua/Polestar.lua). Exit 2: malformed
SavedVariables, unexpected data, or a refused path; message on stderr, nothing
on stdout.

## Back on the box

The PC output has characters only (`ah_writs` unavailable, `day_diff`
skipped). Do NOT save it as `snapshots/<date>.json`. Save it anywhere else on
the box (e.g. `/workspace/waypoint/cache/pc/<date>.json`) and build the day's
snapshot from it:

```sh
python3 -m waypoint.ah_prices --out /workspace/waypoint/cache/ah/us-111-latest.json
python3 -m waypoint.daily_snapshot --date <date> --pc-json /workspace/waypoint/cache/pc/<date>.json \
    --prices /workspace/waypoint/cache/ah/us-111-latest.json
```

That writes `/workspace/waypoint/snapshots/<date>.json` with `ah_writs` and
`day_diff` (against the newest earlier snapshot in `snapshots/`).

## Inventory (`--inventory`)

Same zip, same read-only rules, a second JSON document (`waypoint-inventory`
v1): full bags / bank / mail item counts, auctions, and equipped gear for the
roster characters. It opens only `SavedVariables\Mastercraft.lua` and
`SavedVariables\EllesmereUIBags_Alts.lua` (exact names; regular files directly in
SavedVariables, never a symlink), reads each once, and prints no GUIDs, not even in
error text. Only roster characters are parsed. A problem in EllesmereUIBags_Alts (the
cross-check) is a warning, never a failure. In both modes an optional `--tracked-characters`
/ `--tracked-items` override must be a regular file named exactly `tracked_characters.json` /
`tracked_items.json` (never a symlink); the copies inside the zip are the default.

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -B "$env:USERPROFILE\Waypoint\engine\waypoint-pc.zip" --inventory --input "<WOW>\_forever_\WTF\Account\<ACCOUNT>"
```

Save the output on the box (e.g. `/workspace/waypoint/cache/pc/inventory-<date>.json`), then:

```sh
python3 -m waypoint.inventory --date <date> --pc-json /workspace/waypoint/cache/pc/inventory-<date>.json
python3 -m waypoint.gear_upgrades --date <date> --fetch-ah --lines
```

Offline days: running `waypoint.inventory` with the offline output is optional (it is recorded,
but never replaces that day's good scan); always run `waypoint.gear_upgrades`, which uses the
newest file on or before the date whose pc_status is "ok".
