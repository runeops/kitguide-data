# Waypoint PC bundle (T-002, tracked items and roster T-003, Wayscribe journals T-007)

Read-only daily snapshot for the player's PC, schema_version 6. Stdlib only,
Python 3.12, no pip, no network. From `--input` it opens only
`SavedVariables\Mastercraft.lua`, `SavedVariables\Polestar.lua` and (v5,
Merchant's Favor only) `SavedVariables\EllesmereUIBags_Alts.lua` (exact
names; never `Syndicator.lua`; it does call `os.listdir` on the SavedVariables folder once as a
readability probe and ignores the listing), plus (T-007) each tracked
character's `<realm>\<Name>-<Surname>\SavedVariables\Wayscribe.lua`
journal and (v6) `<realm>\<Name>-<Surname>\SavedVariables\Polestar.lua`, read in
place (it lists the realm folders to find them; the
account-level `SavedVariables\Wayscribe.lua` is never opened). The roster and tracked-items
configs are read from inside the zip; the only other files it opens are the local
roster (below) and one you name with `--tracked-characters` / `--tracked-items`. It refuses any
`--input`, `--tracked-characters` or `--tracked-items` path with a
credential/config name in it (Config.wtf, config-cache.wtf, auth.json, cap_sid, .sandbox-secrets,
.codex, token, secret, credential), and prints one JSON document to stdout.
The output names input files only (`SavedVariables/Mastercraft.lua`), never
the folder path. It writes no files: run from the zip it compiles in memory,
and `-B` stops `.pyc` files in any case.

- File: `waypoint-pc.zip` (370737 bytes, stored, not compressed)
- sha256: `9e43c0b34bad1b72de5cdf32039431dcf3de56e64f63ecad495f6fc1a7fb2192`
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
Roster order: `--tracked-characters`, else `tracked_characters.local.json` in the
Waypoint folder above `engine\` (else `$env:USERPROFILE\Waypoint`), which a reinstall
keeps: place the real roster there once. Else the zip's PLACEHOLDER characters
and one WARNING line on stderr. An invalid local file exits 2.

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
`day_diff` (against the newest earlier snapshot in `snapshots/`). Add
`--blizzard-dir /workspace/waypoint/raw/blizzard-api/<date>` to fill a supply
faction (2586 / 2587) Mastercraft has not scanned from the Blizzard API pull.

## Wayscribe journals (T-007, in the daily snapshot)

`characters[].wayscribe` holds each character's Wayscribe journal (Wayscribe
0.1.1, `WayscribeCharDB.schema` 1): played time per session and per CT day
(a session is split at CT midnight), skill-ups per day (Wayscribe's own
counters: professions and weapon skills), deaths and Legacy completions, for
the 7 CT days up to `--date`, plus totals through `--date`. A character
without `Wayscribe.lua` gets `null` with a `missing.wayscribe` reason:
unknown, not 0. Any other Wayscribe schema, or a journal this build does not
recognise, exits 2 naming both schema versions and prints nothing.
Wayscribe does not record Legacy point spends; the snapshot says so in
`wayscribe_note` and never infers a spend from completions or journals.
`players` (other players met) and the footsteps table are never read out.

## Character fields (v6, in the daily snapshot)

From Mastercraft.lua: `characters[].durability_min` (the lowest equipped-slot
durability, 0 to 1) and `characters[].bags` (free and total bag slots). From each
character's own Polestar.lua: `characters[].attune_guide_steps_raw` (Polestar's saved
to-do list from its last guide build, raw, status "unverified": not progress) and
`characters[].instance_runs` (the runs Polestar kept, in saved order). Each is `null`
with a `missing` reason when not saved or not readable. A per-character Polestar.lua
that will not parse costs only those two fields (one warning), never exit 2; a linked
or denied one is passed over unopened.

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

## Addon integrations (`--addons`)

Same zip, same read-only rules, a third JSON document (`waypoint-addon-integrations`
v1): ForeverLevelingBiS spec / off-specs / wish-list ids (never its weight tables),
Auctionator PvE Alliance 21-day prices, Questie completed quests, Wayscribe Legacy
and mounts, Craftman's Helper writs, and Polestar guide progress. Account-level
files are opened by exact name under `SavedVariables\`; Wayscribe and Polestar
character saves only under tracked `<Name>-<Surname>\SavedVariables\` folders.
A missing or unreadable addon is a note, never a failure. No GUIDs, not even in
error text. Quillmere is skipped (retired).

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -B "$env:USERPROFILE\Waypoint\engine\waypoint-pc.zip" --addons --input "<WOW>\_forever_\WTF\Account\<ACCOUNT>"
```

Save the output on the box (e.g. `/workspace/waypoint/cache/pc/addons-<date>.json`), then:

```sh
python3 -m waypoint.addon_integrations --date <date> --pc-json /workspace/waypoint/cache/pc/addons-<date>.json     --inventory-json /workspace/waypoint/cache/pc/inventory-<date>.json     --prices /workspace/waypoint/cache/ah/us-111-latest.json --print-lines
```

Those lines go in the daily report. Offline days: running `--addons` is optional.
