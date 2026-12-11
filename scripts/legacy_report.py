"""Write the daily report's Legacy line (earned / 16 spendable, as of its data) to reports/legacy-<CT date>.md.
Box-only, db read-only, --stdout prints instead. Errors exit 2, one fixed stderr line. See docs/legacy-report.md.
taken_at is used as stored CT text (never converted). An own character with no pull or an unknown row makes the count a floor: "X+"."""
import argparse, contextlib, json, os, sqlite3, sys
from datetime import datetime, timezone
from urllib.parse import quote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path: sys.path.insert(0, ROOT)
from waypoint import guarded_fs as gfs, legacy_points as lp  # noqa: E402
from waypoint.cooldowns_exchange import CooldownsError as Failed, epoch  # noqa: E402
from waypoint.sv_characters import ct_datetime  # noqa: E402

PREFIX, HEAD = "legacy_report: FAILED", "**Legacy** (paste into the daily report as is)"
MON = "JanFebMarAprMayJunJulAugSepOctNovDec"  # fixed English month names, not the locale's %b
NEWEST = ("SELECT s.taken_at, s.extra_json, s.id FROM characters c LEFT JOIN snapshots s ON s.id = (SELECT id FROM snapshots WHERE"
          " character_id = c.id AND source = 'blizzard-api' ORDER BY taken_at DESC, id DESC LIMIT 1) WHERE c.owner IS NOT 'guildmate'")  # each own character's newest pull decides; none or null there: unknown

def line(db) -> str:
    total = "?"
    try:
        table = lp.load()
        total = len(set(table["challenge"].values()))
        uri = f"file:{quote(os.path.abspath(db))}?mode=ro"
        with contextlib.closing(gfs.sqlite_connect(uri, uri=True, what="--db")) as con:
            got = con.execute(NEWEST).fetchall()
        rows = [(at, (json.loads(ex) if ex else {}).get("legacy_completed")) for at, ex, sid in got if sid is not None]
        used = [(datetime.strptime(at, "%Y-%m-%d %H:%M:%S"), ids) for at, ids in rows if isinstance(ids, list)]
        unknown = len(got) - len(used)  # no blizzard-api snapshot, or its newest row is null/missing: never counted as 0
        at = max(t for t, _ in used)  # stored CT text; none known -> ValueError
        x = lp.score_entries([e for _, ids in used for e in ids], table)[1]  # union, once per challenge
    except gfs.CredentialPathDenied:
        raise
    except (sqlite3.Error, ValueError, TypeError, AttributeError):  # no db or allowlist, bad row, unknown Legacy id
        return f"Legacy: ? earned / 16 spendable ({total} possible) (as of unknown)"
    floor = f" ({unknown} character{'s' if unknown != 1 else ''} unknown)" if unknown else ""
    more = f"; {x - 16} more count toward account rewards only" if x > 16 else ""
    when = f"{MON[3 * at.month - 3:3 * at.month]} {at.day} {at.hour % 12 or 12}:{at:%M} {'AP'[at.hour > 11]}M CT"
    return f"Legacy: {x}{'+' if unknown else ''} earned / 16 spendable ({total} possible){floor}{more} (as of {when})"

class Args(argparse.ArgumentParser):
    def error(self, message):  # argparse's own text is multi-line and may echo a path
        raise Failed("bad or missing argument value")


@gfs.exits_2_on_denial(PREFIX)
def main(argv=None):
    p = Args(description=__doc__)
    p.add_argument("--db", default=os.path.join(ROOT, "waypoint.db"))
    p.add_argument("--reports-dir", default=os.path.join(ROOT, "reports"))
    p.add_argument("--now", help="UTC like 2026-12-10T15:39:00Z (default: now); picks the file's CT date")
    p.add_argument("--stdout", action="store_true", help="print the bytes instead of writing the file")
    try:
        args = p.parse_args(argv)
        try:
            now = epoch(args.now) if args.now is not None else int(datetime.now(timezone.utc).timestamp())
        except Failed:
            raise Failed("--now must be UTC like 2026-12-10T15:39:00Z, 1970 to 2106") from None
        payload = f"{HEAD}\n{line(args.db)}\n".encode("utf-8")
        if not args.stdout:
            try:
                gfs.makedirs(args.reports_dir, exist_ok=True, what="--reports-dir")
                fd, temp = gfs.mkstemp(args.reports_dir, prefix=".legacy-", suffix=".tmp", what="--reports-dir")
                try:
                    with os.fdopen(fd, "wb") as out:
                        out.write(payload)
                    day = ct_datetime(now).date().isoformat()
                    gfs.replace(temp, os.path.join(args.reports_dir, f"legacy-{day}.md"), what="--reports-dir")
                except BaseException:
                    os.unlink(temp)  # as cooldowns_report.py: raw unlink of our own temp file
                    raise
            except OSError as exc:  # an OSError message carries the path: print its kind only
                raise Failed(f"cannot write the report file ({type(exc).__name__})") from None
    except Failed as exc:
        print(f"{PREFIX}: {exc}", file=sys.stderr, flush=True)
        return 2
    sys.stdout.buffer.write(payload if args.stdout else b"")
    sys.stdout.buffer.flush()
    return 0

if __name__ == "__main__":
    sys.exit(main())
