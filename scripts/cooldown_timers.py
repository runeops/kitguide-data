"""Print the profession cooldown timers (Transmute: Arcanite, Salt Shaker) from the newest daily snapshot.

Usage:
    python3 scripts/cooldown_timers.py [--snapshots-dir snapshots] [--now 2026-12-10T15:39:00Z] [--days 7]

Box-only, read-only, stdout only (reads via waypoint.guarded_fs). Times are America/Chicago, from Mastercraft's saved
ready_at, never a duration; bad or missing data is "unknown (<reason>)". Errors: exit 2, one fixed stderr line, no path
or name. See docs/cooldown-timers.md.
"""
from __future__ import annotations

import argparse, os, re, sys
from datetime import date, datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from waypoint import guarded_fs as gfs  # noqa: E402
from waypoint.cooldowns_exchange import CooldownsError, epoch, loads  # noqa: E402
from waypoint.display_name import display_name  # noqa: E402
from waypoint.sv_characters import ct_datetime, ct_time  # noqa: E402

TARGETS = (("Transmute: Arcanite", "spell_id", 17187), ("Salt Shaker", "item_id", 15846))  # printed in this order
FORMAT, VERSIONS, GROUP, PREFIX = "waypoint-daily-snapshot", (5, 6), "310", "cooldown_timers: FAILED"
DAY_FILE = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2})\.json")
MAX_BYTES = 32 * 1024 * 1024  # as scripts/cooldowns_export.py: a bigger file is refused, never half read
FOOT = "Ready times are as saved at the last logout or /reload; a use after that is not recorded."

def one_line(text) -> str:
    return " ".join(text.split())

def fmt(t: datetime) -> str:
    return f"{t:%a %b} {t.day}, {t.hour % 12 or 12}:{t:%M %p} CT"

def saved(scanned):
    """scanned_at ("YYYY-MM-DD HH:MM CT", already CT: reformatted, not converted); None stays None; bad: Type/ValueError"""
    return None if scanned is None else fmt(datetime.strptime(scanned, "%Y-%m-%d %H:%M CT"))

def status(entry, now):
    """One target entry -> its status text. TypeError or ValueError when a field it reads is malformed."""
    at = entry.get("ready_at")
    if type(at) is not int or not 0 <= at < 2 ** 32 or entry.get("ready_at_ct") != ct_time(at):
        raise ValueError("ready_at")
    when = saved(entry.get("scanned_at"))
    save = f"the {when} save" if when else "the last save, save time unknown"
    if at == 0:
        return f"ready as of {save}"
    return f"ready since {fmt(ct_datetime(at))} (as of {save})" if at <= now else f"ready {fmt(ct_datetime(at))}"

def hit(entry, key, ident) -> bool:
    return isinstance(entry, dict) and type(entry.get(key)) is int and entry[key] == ident

def character_rows(people, now, saves):
    """-> [(label, target order, line)]. Characters without a target entry are left out unless no one has one."""
    people = [p for p in people if isinstance(p, dict)]
    rows = []
    shown = [p for p in people if p.get("cooldowns") is not None and (not isinstance(p["cooldowns"], list)
             or any(hit(e, k, i) for e in p["cooldowns"] for _, k, i in TARGETS))]
    for person in shown or people:
        label, cds = one_line(display_name(person)) or "unnamed character", person.get("cooldowns")
        why = person.get("missing").get("cooldowns") if isinstance(person.get("missing"), dict) else None
        why = one_line(why).rstrip(".") if isinstance(why, str) and why.strip() else "not saved by Mastercraft"
        for order, (title, key, ident) in enumerate(TARGETS):
            hits, note = [e for e in cds if hit(e, key, ident)] if isinstance(cds, list) else [], ""
            if not isinstance(cds, list):
                text = f"unknown ({why})" if cds is None else "unknown (unreadable)"
            elif len(hits) != 1:
                text = "unknown (not saved by Mastercraft)" if not hits else "unknown (saved more than once)"
            else:
                try:
                    text = status(hits[0], now)
                except (TypeError, ValueError):
                    text = "unknown (unreadable)"
                else:
                    saves.add(hits[0].get("scanned_at"))
                    mates = sorted({one_line(e["name"]) for e in cds if isinstance(e, dict) and not hit(e, key, ident)
                                    and e.get("shared_group") == GROUP and isinstance(e.get("name"), str)})
                    if key == "spell_id" and hits[0].get("shared_group") == GROUP and mates:
                        note = f" (shares a timer with {', '.join(mates)})"
            rows.append((label, order, f"- {label}: {title}: {text}{note}"))
    return rows

def file_day(name):
    match = DAY_FILE.fullmatch(name)
    try:
        return date.fromisoformat(match[1]) if match else None
    except ValueError:  # 2026-13-40.json: not a day
        return None

def read(path):
    try:
        with gfs.open(path, "rb", what="--snapshots-dir") as fh:
            raw = fh.read(MAX_BYTES + 1)
        return loads(raw if len(raw) <= MAX_BYTES else b"")  # too big: refused like invalid JSON
    except (OSError, CooldownsError):  # an OSError message carries the path: never printed
        raise CooldownsError("a snapshot file is unreadable or not valid JSON") from None

def block(folder, now, days) -> list[str]:
    today = ct_datetime(now).date()
    try:
        names = gfs.listdir(folder, what="--snapshots-dir")
    except OSError as exc:
        raise CooldownsError(f"cannot list the snapshots folder ({type(exc).__name__})") from None
    found = [(day, name) for name in names if (day := file_day(name)) and 0 <= (today - day).days <= days]
    for day, name in sorted(found, reverse=True):  # newest first; a broken newer file stops the run (exit 2)
        doc = read(os.path.join(folder, name))
        people = doc.get("characters") if isinstance(doc, dict) else None
        if isinstance(people, list) and people:
            break
    else:
        why = f"no snapshot with character data in the last {days} days"
        return [f"Profession cooldowns (Mastercraft; {why})", *(f"- {t}: unknown ({why})" for t, _, _ in TARGETS), FOOT]
    saves, version = set(), doc.get("schema_version")
    if doc.get("format") == FORMAT and type(version) is int and version in VERSIONS:
        rows = character_rows(people, now, saves)
    else:
        why = f"snapshot is not a {FORMAT} v5 or v6: schema_version {repr(version)[:40]}"
        rows = [("", order, f"- {title}: unknown ({why})") for order, (title, _, _) in enumerate(TARGETS)]
    times = [f"saved {saved(s)}" for s in sorted(s for s in saves if s)]
    times += ["save time unknown"] * (None in saves or not times)
    stale = ", older than today; stale if used since" if day < today else ""
    head = f"Profession cooldowns (Mastercraft, {' / '.join(times)}; snapshot {day.isoformat()}{stale})"
    return [head, *(line for *_, line in sorted(rows)), FOOT]


@gfs.exits_2_on_denial(PREFIX)
def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("Usage:")[0].strip())
    p.add_argument("--snapshots-dir", default=os.path.join(ROOT, "snapshots"), help="daily snapshot folder")
    p.add_argument("--now", help="UTC stamp like 2026-12-10T15:39:00Z (default: the current time)")
    p.add_argument("--days", type=int, default=7, help="look back at most this many days (default 7)")
    args = p.parse_args(argv)
    try:
        try:
            now = epoch(args.now) if args.now is not None else int(datetime.now(timezone.utc).timestamp())
        except CooldownsError:
            raise CooldownsError("--now must be UTC like 2026-12-10T15:39:00Z, 1970 to 2106") from None
        if args.days < 0:
            raise CooldownsError("--days must be 0 or more")
        text = "\n".join(block(args.snapshots_dir, now, args.days)) + "\n"
    except CooldownsError as exc:
        print(f"{PREFIX}: {exc}", file=sys.stderr, flush=True)
        return 2
    sys.stdout.buffer.write(text.encode("utf-8"))  # bytes: LF and UTF-8 on every OS and console
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
