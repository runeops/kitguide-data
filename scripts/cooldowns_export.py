"""Write the cooldowns/v1 App exchange file from a v6 daily snapshot (schema_check.DAILY_VERSION).

Usage:
    python3 scripts/cooldowns_export.py --snapshot snapshots/2026-12-07.json [--generated-at 2026-12-07T15:00:00Z]

Writes exchange/outbox/<CT date of generated_at>/profession-cooldowns-<that date>.json, the gitignored outbox
scripts/addonwell_export.py uses; the player moves it to the App inbox by hand. Built and read back before
anything is written, then replaced atomically: a rerun with the same inputs writes the same bytes. Invalid
input exits 2 with one stderr line naming no character and no path. Paths go through waypoint.guarded_fs.
"""
from __future__ import annotations

import argparse, os, sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from waypoint import cooldowns_exchange as cx, guarded_fs as gfs  # noqa: E402
from waypoint.sv_characters import ct_datetime  # noqa: E402

MAX_BYTES = 32 * 1024 * 1024  # far above a v5 snapshot; a bigger file is refused, never half read


def export(snapshot_path, root, generated_at):
    with gfs.open(snapshot_path, "rb", what="--snapshot") as fh:
        raw = fh.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise cx.CooldownsError("the snapshot is larger than 32 MiB")
    payload = cx.dumps(cx.build(cx.loads(raw), generated_at))
    cx.read(payload)  # the exact bytes about to be written
    day = ct_datetime(cx.epoch(generated_at)).strftime("%Y-%m-%d")
    folder = os.path.join(root, "exchange", "outbox", day)
    gfs.makedirs(folder, exist_ok=True, what="--root")
    fd, temp = gfs.mkstemp(folder, prefix=".profession-cooldowns-", suffix=".tmp", what="--root")
    target = os.path.join(folder, f"profession-cooldowns-{day}.json")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(payload)
        gfs.replace(temp, target, what="--root")
    except BaseException:
        gfs.unlink(temp, what="--root")
        raise
    return target


@gfs.exits_2_on_denial("cooldowns_export: FAILED")
def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("Usage:")[0].strip())
    p.add_argument("--snapshot", required=True, help="a v6 daily snapshot JSON")
    p.add_argument("--root", default=ROOT, help="repo root; writes under <root>/exchange/outbox/")
    p.add_argument("--generated-at", dest="generated_at", help="UTC stamp to freeze (default now)")
    args = p.parse_args(argv)
    stamp = args.generated_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        print(export(args.snapshot, args.root, stamp))
    except (cx.CooldownsError, OSError) as exc:  # an OSError message carries the path: print its kind only
        why = exc if isinstance(exc, cx.CooldownsError) else f"cannot read or write a file ({type(exc).__name__})"
        print(f"cooldowns_export: FAILED: {why}", file=sys.stderr, flush=True)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
