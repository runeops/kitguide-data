"""Write the skills/v1 App exchange file from a box copy of Mastercraft.lua.

Usage:
    python3 scripts/skills_export.py --mastercraft <copy>/Mastercraft.lua [--tracked-characters PATH]
        [--generated-at 2026-12-07T15:00:00Z]

Writes exchange/outbox/<CT date of generated_at>/profession-skills-<that date>.json, the gitignored outbox
scripts/cooldowns_export.py uses; the player moves it to the App inbox by hand. The copy is read once through
waypoint.lua_sv (credential-name refusal, byte cap); the roster is config/tracked_characters.json by default.
Built and read back before anything is written, then replaced atomically through waypoint.guarded_fs: the same
inputs write the same bytes. Invalid input (an empty option too) exits 2, one stderr line, no character, no path.
"""
from __future__ import annotations

import argparse, os, sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from waypoint import guarded_fs as gfs, lua_sv, skills_exchange as sx, tracked_items  # noqa: E402
from waypoint.sv_characters import ct_datetime  # noqa: E402


def export(mastercraft, roster_path, root, generated_at):
    day = ct_datetime(sx.epoch(generated_at)).strftime("%Y-%m-%d")
    try:  # both errors can carry a file or character name: fixed text instead; a denial passes through
        doc = lua_sv.parse_bytes(lua_sv.read_capped(mastercraft), "Mastercraft.lua")
        roster = tracked_items.load_characters(roster_path)
    except gfs.CredentialPathDenied:
        raise
    except lua_sv.SavedVariablesError:
        raise sx.SkillsError("the Mastercraft file cannot be read or is not SavedVariables") from None
    except tracked_items.TrackedConfigError:
        raise sx.SkillsError("the tracked characters config cannot be read or is not valid") from None
    payload = sx.dumps(sx.build(doc, roster, generated_at))
    sx.read(payload)  # the exact bytes about to be written
    folder = os.path.join(root, "exchange", "outbox", day)
    gfs.makedirs(folder, exist_ok=True, what="--root")
    fd, temp = gfs.mkstemp(folder, prefix=".profession-skills-", suffix=".tmp", what="--root")
    target = os.path.join(folder, f"profession-skills-{day}.json")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(payload)
        gfs.replace(temp, target, what="--root")
    except BaseException:
        gfs.unlink(temp, what="--root")
        raise
    return target


@gfs.exits_2_on_denial("skills_export: FAILED")
def main(argv=None):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # argparse, not a None test, knows "not given"
    p = argparse.ArgumentParser(description=__doc__.split("Usage:")[0].strip())
    p.add_argument("--mastercraft", required=True, help="a box copy of Mastercraft.lua (never the PC's file)")
    p.add_argument("--tracked-characters", dest="roster", help="roster JSON (default config/tracked_characters.json)")
    p.add_argument("--root", default=ROOT, help="repo root; writes under <root>/exchange/outbox/")
    p.add_argument("--generated-at", dest="generated_at", default=now, help="UTC stamp to freeze (default now)")
    args = p.parse_args(argv)
    try:
        if not all(v is None or v.strip() for v in (args.mastercraft, args.roster, args.root)):
            raise sx.SkillsError("an option was given an empty value")  # never read as "not given"
        print(export(args.mastercraft, args.roster, args.root, args.generated_at))
    except (sx.CooldownsError, OSError) as exc:  # an OSError message carries the path: print its kind only
        why = exc if isinstance(exc, sx.CooldownsError) else f"cannot read or write a file ({type(exc).__name__})"
        print(f"skills_export: FAILED: {why}", file=sys.stderr, flush=True)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
