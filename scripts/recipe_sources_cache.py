"""Write <cache>/<pin>/recipe-sources.json (Tailoring and Enchanting recipe vendors from QuestieDB's Forever data).
Usage: python3 scripts/recipe_sources_cache.py [--cache cache/questiedb]
Box only, private use only. The first run fetches the pinned commit and exports it under unshare -rn; later runs read the
cache only. Prints one summary line. Errors exit 2, one fixed stderr line, no path. See docs/recipe-sources.md."""
import argparse, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path: sys.path.insert(0, ROOT)
from waypoint import guarded_fs as gfs, questie_recipes as qr  # noqa: E402

PREFIX = "recipe_sources_cache: FAILED"

class Args(argparse.ArgumentParser):
    def error(self, message):  # argparse's own text is multi-line and may echo a path
        raise qr.QuestieError("bad or missing argument value")

def write(folder, payload):
    fd, temp = gfs.mkstemp(folder, prefix=".recipe-sources-", suffix=".tmp", what="--cache")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(payload)
        gfs.replace(temp, os.path.join(folder, "recipe-sources.json"), what="--cache")
    except BaseException:
        os.unlink(temp)  # as legacy_report.py: raw unlink of our own temp file
        raise

@gfs.exits_2_on_denial(PREFIX)
def main(argv=None):
    p = Args(description=__doc__.split("Usage:")[0].strip())
    p.add_argument("--cache", default=os.path.join(ROOT, "cache", "questiedb"), help="box-only cache folder (gitignored)")
    try:
        args = p.parse_args(argv)
        try:
            dest = qr.ensure_cache(args.cache, qr.run)
            doc = qr.load(dest)
            write(dest, qr.dump(doc))
        except gfs.CredentialPathDenied:
            raise
        except (OSError, ValueError) as exc:  # their messages can carry a path: print the kind only
            raise qr.QuestieError(f"cannot read or write the QuestieDB cache ({type(exc).__name__})") from None
    except qr.QuestieError as exc:
        print(f"{PREFIX}: {exc}", file=sys.stderr, flush=True)
        return 2
    rec = doc["recipes"]
    print(f"recipe sources: {len(rec)} recipes, {sum(len(r['vendors']) for r in rec)} vendor rows (QuestieDB {qr.PIN[:7]})")
    return 0

if __name__ == "__main__":
    sys.exit(main())
