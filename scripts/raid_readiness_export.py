"""Write the raid-readiness/v1 App exchange file from a v6 daily snapshot (schema_check.DAILY_VERSION).

Usage:
    python3 scripts/raid_readiness_export.py --snapshot snapshots/2026-12-07.json [--generated-at 2026-12-07T15:00:00Z]

Writes exchange/outbox/<CT date of generated_at>/raid-readiness-<that date>.json, the gitignored outbox
scripts/cooldowns_export.py uses; the player moves it to the App inbox by hand. Runs on the box only (not in the PC
bundle). Built and read back before anything is written, then replaced atomically: a rerun with the same inputs
writes the same bytes. Invalid input (a v5 day too) exits 2 with one stderr line naming no character and no path.
Paths go through waypoint.guarded_fs.
"""
from __future__ import annotations

import argparse, os, sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from waypoint import guarded_fs as gfs, raid_readiness_exchange as rx  # noqa: E402
from waypoint.sv_characters import ct_datetime  # noqa: E402

MAX_BYTES = 32 * 1024 * 1024  # far above a v6 snapshot; a bigger file is refused, never half read


def export(snapshot_path, root, generated_at):
    with gfs.open(snapshot_path, "rb", what="--snapshot") as fh:
        raw = fh.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise rx.CooldownsError("the snapshot is larger than 32 MiB")
    payload = rx.dumps(rx.build(rx.loads(raw), generated_at))
    rx.read(payload)  # the exact bytes about to be written
    day = ct_datetime(rx.epoch(generated_at)).strftime("%Y-%m-%d")
    folder = os.path.join(root, "exchange", "outbox", day)
    gfs.makedirs(folder, exist_ok=True, what="--root")
    fd, temp = gfs.mkstemp(folder, prefix=".raid-readiness-", suffix=".tmp", what="--root")
    target = os.path.join(folder, f"raid-readiness-{day}.json")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(payload)
        gfs.replace(temp, target, what="--root")
    except BaseException:
        gfs.unlink(temp, what="--root")
        raise
    return target


@gfs.exits_2_on_denial("raid_readiness_export: FAILED")
def main(argv=None):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # argparse, not a falsy test, knows "not given"
    p = argparse.ArgumentParser(description=__doc__.split("Usage:")[0].strip())
    p.add_argument("--snapshot", required=True, help="a v6 daily snapshot JSON")
    p.add_argument("--root", default=ROOT, help="repo root; writes under <root>/exchange/outbox/")
    p.add_argument("--generated-at", dest="generated_at", default=now, help="UTC stamp to freeze (default now)")
    args = p.parse_args(argv)
    try:
        if not all(v.strip() for v in (args.snapshot, args.root)):  # '' --root would write under the cwd
            raise rx.CooldownsError("an option was given an empty value")
        print(export(args.snapshot, args.root, args.generated_at))  # '' --generated-at: refused by epoch()
    except (rx.CooldownsError, OSError) as exc:  # an OSError message carries the path: print its kind only
        why = exc if isinstance(exc, rx.CooldownsError) else f"cannot read or write a file ({type(exc).__name__})"
        print(f"raid_readiness_export: FAILED: {why}", file=sys.stderr, flush=True)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
