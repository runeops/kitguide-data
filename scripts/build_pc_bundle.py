"""Build the read-only PC bundle: dist-pc/waypoint-pc.zip (+ README.md with its sha256, and
waypoint-pc.zip.sha256: the one sha256sum line "<lowercase hex>  waypoint-pc.zip" + LF).

    python3 scripts/build_pc_bundle.py [--check]

The zip is reproducible: fixed timestamps and permissions, sorted entries and
no compression (ZIP_STORED, so the hash does not depend on the local zlib), so
the same source bytes always give the same sha256 (.gitattributes keeps those
sources LF on every checkout). --check rebuilds in memory, writes nothing and fails
(each problem on stderr) unless all three files are byte-identical to that build (the hash
file is a value to compare against, not a signature). The build refuses a link or folder
in place of any of the three or a link or non-folder at dist-pc/, and writes each of the
three to a new temp file in dist-pc/ that it then renames over the old name (os.replace), so
a hard link at one of those names is replaced, never written through. Every build
checks that the bundled modules only
import bundled modules at load time (BOX_ONLY ones lazily, never on the PC
path). Stdlib only; targets Python 3.12 on the owner's PC. No real Windows user,
account or drive names in this file or the README: PowerShell env vars and
<placeholders> only.
The bundle prints JSON to stdout and writes nothing (see waypoint.daily_snapshot.pc_main).
"""
from __future__ import annotations

import argparse, ast, contextlib, hashlib, io, os, re, stat, sys, tempfile, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "dist-pc")
ZIP_NAME = "waypoint-pc.zip"
HASH_NAME = ZIP_NAME + ".sha256"
HASH_LINE = re.compile(rb"[0-9a-f]{64}  " + re.escape(ZIP_NAME.encode("ascii")) + rb"\n")
# PowerShell forms: $env:LOCALAPPDATA / $env:USERPROFILE expand to C:\Users\<user>\... on the PC.
PY = r"$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
ENGINE = r"$env:USERPROFILE\Waypoint\engine"
WOW_ACCOUNT = r"<WOW>\_forever_\WTF\Account\<ACCOUNT>"
# Imported only inside box-side functions (--prices / --history); not in the zip.
BOX_ONLY = {"ah_prices", "day_diff", "roster", "itemdb"}  # roster/itemdb: box-side only (lazy)

FILES = (  # (path in zip, source path under ROOT)
    ("waypoint/__init__.py", "waypoint/__init__.py"),
    ("waypoint/ah_writs.py", "waypoint/ah_writs.py"),  # reports ah_writs "unavailable" on the PC (no --prices there)
    ("waypoint/daily_snapshot.py", "waypoint/daily_snapshot.py"),
    # The credential/token/config path rail every bundled reader opens through (R2a, R3a).
    ("waypoint/guarded_fs.py", "waypoint/guarded_fs.py"),
    ("waypoint/path_deny.py", "waypoint/path_deny.py"),
    ("waypoint/lua_sv.py", "waypoint/lua_sv.py"),
    ("waypoint/schema_check.py", "waypoint/schema_check.py"),
    ("waypoint/sv_characters.py", "waypoint/sv_characters.py"),
    ("waypoint/cooldowns.py", "waypoint/cooldowns.py"),  # v5 characters[].cooldowns (Mastercraft)
    ("waypoint/daily-snapshot.schema.json", "contract/v6/daily-snapshot.schema.json"),  # v6: durability, bags, Polestar
    ("waypoint/polestar_char.py", "waypoint/polestar_char.py"),  # v6: per-character Polestar.lua (attunement, runs)
    # T-007: per-character Wayscribe journals (read in place, part of the daily snapshot v4).
    ("waypoint/wayscribe.py", "waypoint/wayscribe.py"),
    ("waypoint/tracked_items.py", "waypoint/tracked_items.py"),
    ("waypoint/wtf_roster.py", "waypoint/wtf_roster.py"),  # LED-67: tracked_items.load_character_keys(wtf_root=...)
    # T-003 tracked items: the default config and its schema, read with pkgutil inside the zip.
    ("waypoint/tracked_items.json", "config/tracked_items.json"),
    ("waypoint/tracked-items.schema.json", "contract/v1/tracked-items.schema.json"),
    # T-003 tracked characters (WAYPOINT.md roster): default config and its schema.
    ("waypoint/tracked_characters.json", "config/tracked_characters.json"),
    ("waypoint/tracked-characters.schema.json", "contract/v1/tracked-characters.schema.json"),
    # Writ item ids for characters[].writs (held writs); read with pkgutil inside the zip.
    ("waypoint/writs-data-craftmanshelper-1.11.1.json", "research/writs-data-craftmanshelper-1.11.1.json"),
    # Full inventory + equipped gear (--inventory): a separate format (not part of the daily snapshot).
    ("waypoint/inventory.py", "waypoint/inventory.py"),
    ("waypoint/inventory.schema.json", "contract/v1/inventory.schema.json"),
    # Addon integrations (--addons): a separate format (not part of the daily snapshot).
    ("waypoint/cbor_lite.py", "waypoint/cbor_lite.py"),
    ("waypoint/addon_integrations.py", "waypoint/addon_integrations.py"),
    ("waypoint/addon-integrations.schema.json", "contract/v1/addon-integrations.schema.json"),
    ("waypoint/addon_integrations.json", "config/addon_integrations.json"),
)
MAIN = (
    '"""Waypoint PC bundle: read-only daily snapshot, JSON to stdout. Writes nothing."""\n'
    "import sys\n"
    "if sys.version_info < (3, 11):\n"  # guarded_fs and the readers it guards need 3.11+
    '    sys.exit("waypoint-pc needs Python 3.11+ (built for 3.12)")\n'
    "if '--addons' in sys.argv[1:]:\n"
    "    from waypoint.addon_integrations import pc_main\n"
    "elif '--inventory' in sys.argv[1:]:\n"
    "    from waypoint.inventory import pc_main\n"
    "else:\n"
    "    from waypoint.daily_snapshot import pc_main\n"
    "sys.exit(pc_main())\n"
)


class BundleError(Exception):
    pass


def check_imports(entries) -> None:
    """Every `from . import x` / `from .x import` in a bundled module must name a
    bundled module, or a BOX_ONLY one imported inside a function (lazy)."""
    bundled = {arc[len("waypoint/"):-3] for arc, _ in entries if arc.startswith("waypoint/") and arc.endswith(".py")}
    for arc, data in entries:
        if not arc.endswith(".py"):
            continue
        tree = ast.parse(data.decode("utf-8"), arc)
        top = {id(n) for n in tree.body}
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or node.level != 1:
                continue
            names = [node.module.split(".")[0]] if node.module else [a.name for a in node.names]
            for name in names:
                if name in bundled:
                    continue
                if name in BOX_ONLY and id(node) not in top:
                    continue
                raise BundleError(f"{arc}:{node.lineno} imports .{name}, which is not in the zip"
                                  + (" (BOX_ONLY modules must be imported lazily)" if name in BOX_ONLY else ""))


def build_bytes() -> bytes:
    buf = io.BytesIO()
    entries = [("__main__.py", MAIN.encode("utf-8"))]
    for arc, src in FILES:
        with open(os.path.join(ROOT, src), "rb") as fh:
            entries.append((arc, fh.read()))
    check_imports(entries)
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for arc, data in sorted(entries):
            info = zipfile.ZipInfo(arc, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED
            info.external_attr = 0o644 << 16
            info.create_system = 3
            zf.writestr(info, data)
    return buf.getvalue()


def hash_line(sha: str) -> str:
    return f"{sha}  {ZIP_NAME}\n"


def read_file(path):
    """(bytes, None), or (None, why) for a missing, non-regular (link, folder) or unreadable path."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None, "is not a regular file (a link, folder or device)"
        with open(path, "rb") as fh:
            return fh.read(), None
    except OSError as e:
        return None, "is missing" if isinstance(e, FileNotFoundError) else f"cannot be read ({e.strerror or e})"


def check(want: dict) -> list:
    """What in OUT_DIR differs from `want` ({name: built bytes}, the zip first); [] if nothing. Writes nothing."""
    problems, got = [], {}
    for name, blob in want.items():
        got[name], why = read_file(os.path.join(OUT_DIR, name))
        if name == HASH_NAME and not why and not HASH_LINE.fullmatch(got[name]):
            why = f"is not one line '<64 lowercase hex>  {ZIP_NAME}' ending in LF (no CR, no '*', nothing else)"
        if name == HASH_NAME and not why and got[ZIP_NAME] is not None \
                and got[name][:64].decode("ascii") != hashlib.sha256(got[ZIP_NAME]).hexdigest():
            problems.append(f"{name} does not match {ZIP_NAME} on disk")
        if why or got[name] != blob:
            problems.append(f"{name} " + (why or (f"is not what the source builds (sha256 {blob[:64].decode()})"
                                                  if name == HASH_NAME else "is stale (not what the source builds)")))
    return problems


def readme(sha: str, size: int) -> str:
    zip_path = ENGINE + "\\" + ZIP_NAME
    return f"""# Waypoint PC bundle (T-002, tracked items and roster T-003, Wayscribe journals T-007)

Read-only daily snapshot for the player's PC, schema_version 6. Stdlib only,
Python 3.12, no pip, no network. From `--input` it opens only
`SavedVariables\\Mastercraft.lua`, `SavedVariables\\Polestar.lua` and (v5,
Merchant's Favor only) `SavedVariables\\EllesmereUIBags_Alts.lua` (exact
names; never `Syndicator.lua`; it does call `os.listdir` on the SavedVariables folder once as a
readability probe and ignores the listing), plus (T-007) each tracked
character's `<realm>\\<Name>-<Surname>\\SavedVariables\\Wayscribe.lua`
journal and (v6) `<realm>\\<Name>-<Surname>\\SavedVariables\\Polestar.lua`, read in
place (it lists the realm folders to find them; the
account-level `SavedVariables\\Wayscribe.lua` is never opened). The roster and tracked-items
configs are read from inside the zip; the only other files it opens are the local
roster (below) and one you name with `--tracked-characters` / `--tracked-items`. It refuses any
`--input`, `--tracked-characters` or `--tracked-items` path with a
credential/config name in it (Config.wtf, config-cache.wtf, auth.json, cap_sid, .sandbox-secrets,
.codex, token, secret, credential), and prints one JSON document to stdout.
The output names input files only (`SavedVariables/Mastercraft.lua`), never
the folder path. It writes no files: run from the zip it compiles in memory,
and `-B` stops `.pyc` files in any case.

- File: `{ZIP_NAME}` ({size} bytes, stored, not compressed)
- sha256: `{sha}`
- Install location: `{zip_path}` (copy the zip only; do not unzip)
- Built by `python3 scripts/build_pc_bundle.py` (reproducible; `--check` verifies).

`$env:USERPROFILE` / `$env:LOCALAPPDATA` are PowerShell's own variables for
`C:\\Users\\<user>` and `C:\\Users\\<user>\\AppData\\Local`. Replace `<WOW>`
with the WoW install folder and `<ACCOUNT>` with the account folder name; read
both on the PC and never write them into the repo.

## Verify

```powershell
(Get-FileHash "{zip_path}" -Algorithm SHA256).Hash.ToLower()
```

Must equal the sha256 above.

## Run (PowerShell)

Primary, full interpreter path:

```powershell
& "{PY}" -B "{zip_path}" --input "{WOW_ACCOUNT}"
```

Alternative, Python launcher:

```powershell
py -3.12 -B "{zip_path}" --input "{WOW_ACCOUNT}"
```

In cmd.exe drop the leading `& ` and use `%LOCALAPPDATA%` / `%USERPROFILE%`.
`--date YYYY-MM-DD` is optional (default: today in CT). The characters
reported (WAYPOINT.md roster) and the tracked items (T-003, e.g. Rugged
Leather 8170) come from the configs inside the zip; `--tracked-characters
<file>` and `--tracked-items <file>` override them (same credential-name guard).
Roster order: `--tracked-characters`, else `tracked_characters.local.json` in the
Waypoint folder above `engine\\` (else `$env:USERPROFILE\\Waypoint`), which a reinstall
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
python3 -m waypoint.daily_snapshot --date <date> --pc-json /workspace/waypoint/cache/pc/<date>.json \\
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
roster characters. It opens only `SavedVariables\\Mastercraft.lua` and
`SavedVariables\\EllesmereUIBags_Alts.lua` (exact names; regular files directly in
SavedVariables, never a symlink), reads each once, and prints no GUIDs, not even in
error text. Only roster characters are parsed. A problem in EllesmereUIBags_Alts (the
cross-check) is a warning, never a failure. In both modes an optional `--tracked-characters`
/ `--tracked-items` override must be a regular file named exactly `tracked_characters.json` /
`tracked_items.json` (never a symlink); the copies inside the zip are the default.

```powershell
& "{PY}" -B "{zip_path}" --inventory --input "{WOW_ACCOUNT}"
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
files are opened by exact name under `SavedVariables\\`; Wayscribe and Polestar
character saves only under tracked `<Name>-<Surname>\\SavedVariables\\` folders.
A missing or unreadable addon is a note, never a failure. No GUIDs, not even in
error text. Quillmere is skipped (retired).

```powershell
& "{PY}" -B "{zip_path}" --addons --input "{WOW_ACCOUNT}"
```

Save the output on the box (e.g. `/workspace/waypoint/cache/pc/addons-<date>.json`), then:

```sh
python3 -m waypoint.addon_integrations --date <date> --pc-json /workspace/waypoint/cache/pc/addons-<date>.json \
    --inventory-json /workspace/waypoint/cache/pc/inventory-<date>.json \
    --prices /workspace/waypoint/cache/ah/us-111-latest.json --print-lines
```

Those lines go in the daily report. Offline days: running `--addons` is optional.
"""


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    data = build_bytes()
    sha = hashlib.sha256(data).hexdigest()
    text = readme(sha, len(data))
    want = {ZIP_NAME: data, "README.md": text.encode("utf-8"), HASH_NAME: hash_line(sha).encode("ascii")}
    if args.check:
        problems = check(want)
        print(f"dist-pc {'STALE: rerun scripts/build_pc_bundle.py' if problems else 'up to date'} (sha256 {sha})")
        for line in problems + ["rerun python3 scripts/build_pc_bundle.py"] * bool(problems):
            print(f"dist-pc: {line}", file=sys.stderr)
        return 1 if problems else 0
    try:
        if os.path.lexists(OUT_DIR) and not stat.S_ISDIR(os.lstat(OUT_DIR).st_mode):
            raise BundleError("dist-pc is a link or not a folder; remove it")  # never write through it
        os.makedirs(OUT_DIR, exist_ok=True)
        for name in want:  # refuse before any write: never through a link or onto a folder
            if os.path.lexists(path := os.path.join(OUT_DIR, name)) and not stat.S_ISREG(os.lstat(path).st_mode):
                raise BundleError(f"{name} is not a regular file (a link, folder or device); remove it")
        for name, blob in want.items():  # the hash line is from the same bytes as the zip
            fd, tmp = tempfile.mkstemp(dir=OUT_DIR, prefix=f".{name}.", suffix=".tmp")  # O_EXCL create
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(blob)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.chmod(tmp, 0o644)  # mkstemp makes it 0600
                os.replace(tmp, os.path.join(OUT_DIR, name))  # swaps the entry: a hard link is never written through
            except BaseException:
                with contextlib.suppress(OSError):
                    os.remove(tmp)
                raise
    except (OSError, BundleError) as e:
        print(f"dist-pc: {e}; fix that and rerun python3 scripts/build_pc_bundle.py", file=sys.stderr)
        return 1
    print(f"{os.path.join(OUT_DIR, ZIP_NAME)} {len(data)} bytes sha256 {sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
