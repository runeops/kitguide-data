"""Write the daily report's Cooldowns section (Transmute: Arcanite, Salt Shaker) to reports/cooldowns-<CT date>.md.

Usage:
    python3 scripts/cooldowns_report.py [--snapshots-dir snapshots] [--reports-dir reports]
                                        [--now 2026-12-10T15:39:00Z] [--days 7] [--stdout]

Box-only. Builds the section from scripts/cooldown_timers.py's block() (imported, not copied), adds a heading
and labels every Salt Shaker line ' (71 h saved cooldown, not confirmed)'. Writes one new file per CT date of
--now through a temp file and an atomic replace; prints nothing on success. --stdout prints the same bytes
and writes nothing. Never touches reports/daily-*.md. Errors: exit 2, one fixed stderr line, no path or name.
See docs/cooldowns-report.md.
"""
from __future__ import annotations

import argparse, os, sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from waypoint import guarded_fs as gfs  # noqa: E402
from waypoint.cooldowns_exchange import CooldownsError  # noqa: E402

SCRIPTS = os.path.join(ROOT, "scripts")  # spelled as ROOT, never normcased: it goes on sys.path (Windows CI)
TIMERS = os.path.normcase(os.path.join(SCRIPTS, "cooldown_timers.py"))
MAX_DAYS_DIGITS = 5  # checked before int(): a longer all-digit --days is refused, never a traceback


def landed(module) -> bool:
    return os.path.normcase(os.path.abspath(getattr(module, "__file__", None) or "")) == TIMERS


def load_timers():
    """The landed scripts/cooldown_timers.py by its exact path (review 1 H1), via a plain import from that folder,
    since spec_from_file_location is a raw-fs lint hit. Another module already holding the name is set aside and
    put back; a result from any other file is refused."""
    held = sys.modules.pop("cooldown_timers", None)
    if held is not None and landed(held):
        sys.modules["cooldown_timers"] = held
        return held
    sys.path.insert(0, SCRIPTS)  # a normcased (lowercased) entry made the module add a second, lowercased ROOT
    try:
        import cooldown_timers as module
    finally:
        sys.path.remove(SCRIPTS)
        if held is not None:
            sys.modules["cooldown_timers"] = held
    if not landed(module):
        raise ImportError("cooldowns_report: cooldown_timers did not load from scripts/cooldown_timers.py")
    return module


ctm = load_timers()
PREFIX = "cooldowns_report: FAILED"
HEAD = "**Cooldowns** (paste into the daily report as is)"
SALT, LABEL = "Salt Shaker", " (71 h saved cooldown, not confirmed)"  # Lead 00:01 CT Dec 11: 71 h not confirmed


def label(line: str) -> str:
    return line + LABEL if SALT in line and not line.endswith(LABEL) else line


def section(folder, now, days) -> bytes:
    lines = [HEAD, *(label(line) for line in ctm.block(folder, now, days))]
    return ("\n".join(lines) + "\n").encode("utf-8")  # LF and UTF-8 on every OS


def write(folder, day, payload) -> None:
    gfs.makedirs(folder, exist_ok=True, what="--reports-dir")
    fd, temp = gfs.mkstemp(folder, prefix=".cooldowns-", suffix=".tmp", what="--reports-dir")
    try:
        try:
            out = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)  # fdopen failed and left fd open: Windows cannot unlink an open file
            raise
        with out:
            out.write(payload)
        gfs.replace(temp, os.path.join(folder, f"cooldowns-{day}.md"), what="--reports-dir")
    except BaseException:
        os.unlink(temp)  # raw unlink allowed as in cooldowns_export.py:42 (Lead H3; the lint does not record it)
        raise


@gfs.exits_2_on_denial(PREFIX)
def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("Usage:")[0].strip())
    p.add_argument("--snapshots-dir", default=os.path.join(ROOT, "snapshots"), help="daily snapshot folder")
    p.add_argument("--reports-dir", default=os.path.join(ROOT, "reports"), help="where cooldowns-<date>.md goes")
    p.add_argument("--now", help="UTC stamp like 2026-12-10T15:39:00Z (default: the current time)")
    p.add_argument("--days", default="7", help="look back at most this many days (default 7)")
    p.add_argument("--stdout", action="store_true", help="print the section instead of writing the file")
    args = p.parse_args(argv)
    try:
        try:
            now = ctm.epoch(args.now) if args.now is not None else int(datetime.now(timezone.utc).timestamp())
        except CooldownsError:
            raise CooldownsError("--now must be UTC like 2026-12-10T15:39:00Z, 1970 to 2106") from None
        if not (args.days.isascii() and args.days.isdigit() and len(args.days) <= MAX_DAYS_DIGITS):
            raise CooldownsError("--days must be a whole number, 0 to 99999")
        payload = section(args.snapshots_dir, now, int(args.days))
        if not args.stdout:
            try:
                write(args.reports_dir, ctm.ct_datetime(now).date().isoformat(), payload)
            except OSError as exc:  # an OSError message carries the path: print its kind only
                raise CooldownsError(f"cannot write the report file ({type(exc).__name__})") from None
    except CooldownsError as exc:
        print(f"{PREFIX}: {exc}", file=sys.stderr, flush=True)
        return 2
    if args.stdout:
        sys.stdout.buffer.write(payload)
        sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
