"""Missing vendor recipes for one of the owner's alts (LED-48, Ring 1 Coach, D-035; slice 2 of 2): a Markdown section on
stdout, advice only. Box only; writes no file.

Usage: python3 scripts/vendor_recipes_report.py --pull-dir raw/blizzard-api/<day> --alt <slug> --faction Alliance|Horde
    [--zone Z] [--nearby Z ...] [--catalog <cache>/<pin>/recipe-sources.json] [--roster FILE] [--now ISO]

Opens no file itself: the catalog and the pull come only from scripts/vendor_recipes_inputs.py (guarded reads; decides
what is confirmed), the roster only from waypoint.tracked_items.load_characters. Checks run in order: arguments, slug,
--now, roster (the alt must be a roster character by blizzard_pull's slug rule), catalog, pull, render, write.

Exits (table E): 0 with the section (UTF-8, LF, at most 16,384 bytes) on stdout; otherwise 2 with exactly one stderr line
"vendor_recipes_report: FAILED: <fixed text>" (never a traceback, path, slug, roster name or input text), also when the
section cannot be written in full or flushed, or stderr fails; a failed stream is closed or dropped, so never exit 120.
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [p for p in (HERE, ROOT) if p not in sys.path]
from waypoint import guarded_fs as gfs, questie_recipes, tracked_items, vendor_recipes as vr  # noqa: E402
import vendor_recipes_inputs as vri  # noqa: E402

PREFIX = "vendor_recipes_report: FAILED"
CAP, FIELD = 16384, 80  # section bytes (D-035); characters kept of one catalog or zone text
BAD_ARG = "bad or missing argument value"
BAD_NOW = "--now is not a timezone-aware ISO-8601 time"
BAD_ROSTER = "roster unreadable or invalid"
NOT_OWNER = "--alt is not one of the owner's alts on the roster"
UNEXPECTED = "unexpected error"
NOT_WRITTEN = "could not write the section"
AFTER_NOW = " (age unknown: after --now)"
VALUE = "value: not ranked (endgame and AH value come later)"
DEFAULT_CATALOG = os.path.join(ROOT, "cache", "questiedb", questie_recipes.PIN, "recipe-sources.json")


class Failed(Exception):
    """One fixed message, never a path, slug, name or input text."""


class Args(argparse.ArgumentParser):
    def error(self, message):  # argparse's own text is multi-line and may echo a value
        raise Failed(BAD_ARG)


def slug(name, surname):
    """blizzard_pull.slug_of for a roster character (the schema allows no space in either part)."""
    return f"{name}-{surname}".lower()


def clip(text, cap=FIELD):
    """One printable line: control characters and lone surrogates become spaces, runs collapse, long text is cut."""
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return text if len(text) <= cap else text[:cap - 1] + "\u2026"


def age(now, stamp, unit, seconds):
    value = (now - datetime.fromisoformat(stamp)).total_seconds() / seconds
    return AFTER_NOW if value < 0 else f" ({value:.1f} {unit} old)"


def known_for(catalog, pull, alt):
    """CharacterKnownRecipes for each profession the pull lists names for: by name only (vri.known_ids)."""
    source = f"Armory professions pull {pull.day}"
    return [vr.CharacterKnownRecipes(alt, p, vri.known_ids(catalog, p, k.names), source, pull.observed_at)
            for p, k in pull.professions.items() if k.state == "known"]


def entry_line(e, shared):
    labels = ["faction unknown"] * e.catalog_source.endswith(vri.FACTION_UNKNOWN)  # the row's own source text
    labels += ["name shared (uncertain)"] * ((e.profession, vri.norm(e.name)) in shared)
    where = f" ({e.coords[0]:.1f}, {e.coords[1]:.1f})" if e.coords else ""
    return (f"- {clip(e.name)} ({e.profession}), {clip(e.vendor_name) or 'vendor unknown'}, {clip(e.zone)}{where}, "
            f"{e.proximity}" + (f" [{'; '.join(labels)}]" if labels else ""))


def render(a, now, catalog, pull):
    states = pull.professions
    known = {p for p, k in states.items() if k.state == "known"}
    unavailable = [p for p in vri.PROFESSIONS if states[p].state == "unavailable"]
    zone = a.zone if a.zone and a.zone.strip() else None
    alt = vr.AltContext(a.alt, a.faction, zone, tuple(z for z in a.nearby if z.strip()))
    res = vr.missing_vendor_recipes([r for r in catalog.rows if r.profession in known], known_for(catalog, pull, a.alt),
                                    alt, now=now)
    given = {vri.norm(z) for z in (zone,) + alt.neighboring_zones if z}
    in_zone = any(vri.norm(r.zone) in given for r in catalog.rows)  # every kept row, any faction or profession
    observed = (f"observed {pull.observed_at}{age(now, pull.observed_at, 'h', 3600)}" if pull.observed_at
                else "not confirmed by the pull summary")
    head = [f"**Missing vendor recipes: {a.alt}** ({a.faction}, zone {clip(zone) if zone else 'unknown'})",
            f"Sources: catalog {catalog.source}, pinned {catalog.as_of[:10]}{age(now, catalog.as_of, 'd', 86400)}; "
            f"known recipes Armory professions pull {pull.day}, {observed}; {VALUE}"]
    for p in vri.PROFESSIONS:
        if states[p].state == "not_learned":
            head.append(f"- {p}: not learned")
        elif states[p].state == "unavailable":
            head.append(f"- {p}: known recipes unavailable ({states[p].reason}); not listed as missing")
    head += [f"- zone unknown: {res.note}"] * (res.status == "zone_unknown")
    head += [f"- left out {catalog.dropped} vendor rows with an unrecognized faction code"] * bool(catalog.dropped)
    tail = [f"- truncated: showing {len(res.missing)} of {res.total_matches}"] * res.truncated
    if not zone or res.missing:  # Table Z, first matching row wins: Z1, Z2 print no closing line
        pass
    elif not in_zone:  # Z3
        tail.append(f"- no vendor in the given zones; {len(catalog.rows)} catalog rows are elsewhere "
                    "(possible zone-name mismatch)")
    elif known and not unavailable:  # Z4; otherwise Z5, nothing
        tail.append("- none missing nearby")
    size, lines = sum(len(x.encode("utf-8")) + 1 for x in head + tail) + 64, []  # 64: room for the cut line
    for e in res.missing:
        line = entry_line(e, catalog.shared)
        if size + len(line.encode("utf-8")) + 1 > CAP:
            tail.insert(0, f"- cut at 16 KB: showing {len(lines)} of {len(res.missing)} listed")
            break
        lines.append(line)
        size += len(line.encode("utf-8")) + 1
    return ("\n".join(head + lines + tail) + "\n").encode("utf-8")


def parse_now(text):
    try:
        now = datetime.fromisoformat(text) if text is not None else datetime.now(timezone.utc)
        if now.utcoffset() is None:
            raise ValueError("naive")
        return now.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise Failed(BAD_NOW) from None


def roster_slugs(path):
    try:
        return {slug(n, s) for n, s in tracked_items.load_characters(path)}
    except gfs.CredentialPathDenied:
        raise  # before ValueError: TrackedConfigDenied is both
    except (OSError, ValueError):
        raise Failed(BAD_ROSTER) from None


def emit(data):
    """Write the section's bytes (no newline translation on Windows); False when stdout cannot take them all."""
    out, buf = sys.stdout, getattr(sys.stdout, "buffer", None)
    try:
        out.flush()
        sink, rest = (out.write, data.decode("utf-8")) if buf is None else (buf.write, memoryview(data))
        while rest:  # a write may take only part; a zero, None or impossible count is a failed write
            n = sink(rest)
            if type(n) is not int or not 0 < n <= len(rest):
                raise OSError("short write")
            rest = rest[n:]
        (out if buf is None else buf).flush()
        return True
    except Exception:  # BrokenPipeError, a full device, a closed or absent stdout
        try:
            out.close()  # a closed stdout is skipped by the interpreter's exit flush
        except Exception:
            pass
        return False


@gfs.exits_2_on_denial(PREFIX)
def main(argv=None):
    p = Args(description=__doc__.split("Usage:")[0].strip(), allow_abbrev=False)
    p.add_argument("--pull-dir", required=True, help="one dated pull folder: raw/blizzard-api/<YYYY-MM-DD>")
    p.add_argument("--alt", required=True, help="the alt's slug (<name>-<surname>, lowercase)")
    p.add_argument("--faction", required=True, choices=("Alliance", "Horde"), help="the alt's faction (not cross-checked)")
    p.add_argument("--zone", help="the alt's current zone (missing or blank: zone unknown, nothing listed)")
    p.add_argument("--nearby", action="append", default=[], help="a neighbouring zone; repeat for more")
    p.add_argument("--catalog", default=DEFAULT_CATALOG, help="QuestieDB recipe-sources.json at the pinned commit")
    p.add_argument("--roster", help="tracked characters file (default: the local roster, else the checked-in one)")
    p.add_argument("--now", help="timezone-aware ISO-8601 time for ages (default: the current time)")
    try:
        a = p.parse_args(argv)
        if any(v is not None and not v.strip() for v in (a.pull_dir, a.alt, a.catalog, a.roster, a.now)):
            raise Failed(BAD_ARG)
        if not vri.SLUG_RE.fullmatch(a.alt):
            raise Failed(vri.BAD_SLUG)
        now = parse_now(a.now)
        if a.alt not in roster_slugs(a.roster):
            raise Failed(NOT_OWNER)
        catalog = vri.load_catalog(a.catalog)
        pull = vri.load_pull(a.pull_dir, a.alt)
        data = render(a, now, catalog, pull)
    except gfs.CredentialPathDenied as exc:  # the decorator's text, via fail: a broken stderr exits 2
        return fail(gfs.refusal(exc))
    except (Failed, vri.InputError) as exc:
        return fail(str(exc))
    except Exception:  # anything the checks missed: one fixed line, no traceback, path or name
        return fail(UNEXPECTED)
    return 0 if emit(data) else fail(NOT_WRITTEN)


def fail(message):
    try:  # not print: print(file=None) falls back to stdout
        sys.stderr.write(f"{PREFIX}: {message}\n")
        sys.stderr.flush()
    except Exception:  # a closed, broken or absent stderr: dropped, so the exit flush cannot turn exit 2 into 120
        sys.stderr = None
    return 2


if __name__ == "__main__":
    sys.exit(main())
