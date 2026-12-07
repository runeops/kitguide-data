"""Daily report data snapshot (T-002; tracked items and roster config T-003).

    python3 -m waypoint.daily_snapshot --date YYYY-MM-DD [--input DIR] [--out DIR] [--blizzard-dir DIR] [--stdout]

Run from the repo root. Writes <out>/<date>.json (default
/workspace/waypoint/snapshots/), validated against
contract/v6/daily-snapshot.schema.json (schema_version 6). Idempotent: the output depends only
on --date and the input files (no wall-clock time), and an unchanged file is
not rewritten.

--input is a WoW ``WTF/Account/<ACCOUNT>`` folder or a copy of one (default:
$WAYPOINT_SV_DIR, else /workspace/waypoint/pc/wtf/account). Only
SavedVariables/Mastercraft.lua and SavedVariables/Polestar.lua are opened
from it, plus (T-007, waypoint.wayscribe) each tracked character's
<realm>/<Name>-<Surname>/SavedVariables/Wayscribe.lua, and (v5, Merchant's Favor only, not a top-level
source) SavedVariables/EllesmereUIBags_Alts.lua, and (v6, waypoint.polestar_char) each tracked character's
<realm>/<Name>-<Surname>/SavedVariables/Polestar.lua; the characters reported and the tracked items come from
config/tracked_characters.json and config/tracked_items.json (inside the
PC zip; --tracked-characters / --tracked-items override them).
A missing or unreadable folder gives pc_status "offline"; a readable folder
without those files gives "no_data". Either way nothing is guessed.
Malformed SavedVariables or a schema failure exit with status 2 and write
nothing. --stdout prints the JSON and writes no file (for read-only runs).

Sections: characters (item 1); ah_writs (item 2, offline from --prices, a
cached us-111 prices file written by `python3 -m waypoint.ah_prices`);
day_diff (item 3, against the newest earlier snapshot in --history, default
--out). Live flow: the PC bundle prints the characters; save that and pass
it as --pc-json so the box adds ah_writs and day_diff. The box compares the
PC output's roster and tracked-items config with its own and adds a
pc_config_mismatch warning when they differ (an old zip on the PC).
--blizzard-dir (box only, both modes): a dated raw Blizzard API pull; a supply faction Mastercraft left null
is filled from <DIR>/<slug>/reputations.json (apply_blizzard).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import date as _date, datetime

from . import guarded_fs as gfs, path_deny, sv_characters
from .lua_sv import SavedVariablesError, parse_file
from .schema_check import DAILY_FORMAT, DAILY_SCHEMA, DAILY_VERSION, SchemaError, validate_or_raise
from .wayscribe import NOTE as WAYSCRIBE_NOTE, safe_rule  # T-007: every snapshot states it


def _late_errors():
    """Errors from the AH modules, imported only when present (the PC bundle has no ah_prices)."""
    errs = []
    try:
        from .day_diff import DiffError
        errs.append(DiffError)
    except ImportError:
        pass
    try:
        from .ah_prices import PricesError
        errs.append(PricesError)
    except ImportError:
        pass
    try:
        from .ah_writs import PricesInvalid, WritsDataError
        errs += [WritsDataError, PricesInvalid]
    except ImportError:
        pass
    try:
        from .tracked_items import TrackedConfigError
        errs.append(TrackedConfigError)
    except ImportError:
        pass
    return tuple(errs)

LIVE_ROOT = "/workspace/waypoint"
DEFAULT_INPUT = os.path.join(LIVE_ROOT, "pc", "wtf", "account")
DEFAULT_OUT = os.path.join(LIVE_ROOT, "snapshots")
SCHEMA = DAILY_SCHEMA

# addon -> SavedVariables file, opened by exact name only.
SV_FILES = (("Mastercraft", "Mastercraft.lua"), ("Polestar", "Polestar.lua"))


class _BundledCompanion:
    """Same slug_of/_dump as scripts/export_companion.py, for the PC bundle (a zip
    without scripts/). tests/test_daily_snapshot.py checks they stay identical."""

    @staticmethod
    def slug_of(name, surname):
        return f"{name}-{surname}".lower().replace(" ", "-") if surname else (name or "").lower()

    @staticmethod
    def _dump(obj):
        return json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _companion():
    """slug_of/_dump, one naming + JSON style with scripts/export_companion.py (no code is loaded from
    scripts/; tests/test_daily_snapshot.py checks the two stay identical)."""
    return _BundledCompanion


# Path parts that mark credential/config locations. An --input path containing
# any of them is refused before anything is opened.
FORBIDDEN_PATH_PARTS = ("config.wtf", "config-cache.wtf", "auth.json", "cap_sid",
                        ".sandbox-secrets", ".codex", "token", "secret", "credential")


class InputRefused(ValueError):
    """A path argument points at (or through) a credential/config location."""


class InputDenied(InputRefused, gfs.CredentialPathDenied):
    """A path argument, or a file read from --input, the deny rule refuses: the refusal text only."""

    def __init__(self, what, rule, resolved=False):
        super().__init__(what, safe_rule(rule), resolved)


def _guard(what):
    return {"what": what, "error": InputDenied}


def check_input_path(path, flag="--input"):
    """Refuse any path argument (--input, --prices, --pc-json, --history, --out)
    with a credential/config name in it, before anything is opened."""
    parts = [p.lower() for p in re.split(r"[\\/]+", os.path.normpath(path)) if p]
    for part in parts:
        for bad in FORBIDDEN_PATH_PARTS:
            if bad in part:
                raise InputRefused(f"refusing {flag}: path part {part!r} looks like a credential/config location")


def read_input(input_dir):
    """-> (pc_status, pc_reason, sources, docs). Raises SavedVariablesError on bad files."""
    check_input_path(input_dir)
    if not gfs.isdir(input_dir, **_guard("--input")):
        return "offline", "Input folder not found (--input).", [], {}  # never the path: it holds the Windows user and account names
    sv_dir = os.path.join(input_dir, "SavedVariables")
    try:
        if gfs.isdir(sv_dir, **_guard("--input")):
            gfs.listdir(sv_dir, **_guard("--input"))  # readability probe; the listing is not used
        else:
            gfs.listdir(input_dir, **_guard("--input"))
    except OSError as exc:
        return "offline", f"Input folder unreadable (--input): {exc.strerror}.", [], {}
    sources, docs = [], {}
    for addon, fname in SV_FILES:
        path = os.path.join(sv_dir, fname)
        if not gfs.isfile(path, **_guard("SavedVariables file")):
            continue
        with gfs.open(path, "rb", **_guard("SavedVariables file")) as fh:
            raw = fh.read()
        docs[addon] = parse_file(path)
        sources.append({
            "addon": addon,
            "file": f"SavedVariables/{fname}",
            "sha256": hashlib.sha256(raw).hexdigest(),
            "bytes": len(raw),
            "modified_ct": sv_characters.ct_time(int(gfs.getmtime(path, **_guard("SavedVariables file")))),
        })
    eui = os.path.join(sv_dir, "EllesmereUIBags_Alts.lua")  # v5, Merchant's Favor only (never Syndicator.lua)
    if gfs.isfile(eui, **_guard("SavedVariables file")):
        try:
            docs["EllesmereUIBags_Alts"] = parse_file(eui)
        except gfs.CredentialPathDenied:
            raise
        except SavedVariablesError:  # a reason, never the parser text (it can quote a saved GUID key)
            docs["EllesmereUIBags_Alts"] = "EllesmereUIBags_Alts.lua could not be parsed."
    if not sources:
        return "no_data", "No Mastercraft.lua or Polestar.lua under SavedVariables/.", [], {}
    return "ok", None, sources, docs


def section_characters(ctx):
    if ctx.get("pc_doc") is not None:  # characters computed on the PC by the bundle
        ctx["warnings"] = ctx["pc_doc"]["warnings"]
        return ctx["pc_doc"]["sections"]["characters"], ctx["pc_doc"]["characters"]
    if ctx["pc_status"] != "ok":
        return ctx["pc_status"], []
    rows, ctx["warnings"] = sv_characters.build_characters_full(
        ctx["docs"], ctx["slug_of"], tracked_config=ctx["tracked"]["config"], report_date=ctx["date"],
        characters=ctx["characters"])
    from . import wayscribe  # T-007: per-character journals, read in place like the files above
    wayscribe.attach(rows, wayscribe.read_for_characters(ctx["input_dir"], ctx["characters"], ctx["date"], ctx["skipped"]))
    from . import polestar_char  # v6: per-character Polestar.lua, the same walk
    polestar_char.attach(rows, polestar_char.read_for_characters(ctx["input_dir"], ctx["characters"], ctx["skipped"]),
                         ctx["warnings"])
    errors = sv_characters.check_missing_reasons(rows)
    errors += [f"{r['slug']}.{k} is null without a reason" for r in rows for k in ("wayscribe",) + polestar_char.FIELDS
               if r[k] is None and k not in r["missing"]]
    if errors:
        raise SchemaError("characters: " + "; ".join(errors))
    return "ok", rows


def apply_blizzard(rows, blizzard_dir, warnings):
    """Box only (--blizzard-dir, a dated raw Blizzard API pull): fill each supply faction Mastercraft left null
    from <DIR>/<slug>/reputations.json, opened by exact name (nothing listed). Mastercraft always wins."""
    g = _guard("--blizzard-dir")
    for r in rows:
        path = os.path.join(blizzard_dir, r["slug"], "reputations.json")
        if not (nulls := [k for k, v in r["supply_factions"].items() if v is None]):
            continue
        doc, note = None, "; no Blizzard API reputations file."
        if gfs.isfile(path, **g):
            try:
                with gfs.open(path, encoding="utf-8", **g) as fh:
                    if not isinstance(doc := json.load(fh), dict) or not isinstance(doc.get("reputations"), list):
                        raise json.JSONDecodeError("not {\"reputations\": [...]}", "", 0)  # same warning as bad JSON
                mtime, note = int(gfs.getmtime(path, **g)), "; not usable in the Blizzard API reputations file."
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):  # never a CredentialPathDenied
                warnings.append({"section": "characters", "code": "blizzard_reputations_unreadable", "text":
                                 f"{r['slug']}: Blizzard API reputations.json unreadable or not the expected JSON; left as is."})
                continue
        for k in nulls:
            hit = sv_characters.api_supply_faction(doc, int(k), mtime) if doc is not None else None
            if hit:
                r["supply_factions"][k] = hit
                del r["missing"][f"supply_factions.{k}"]
            else:
                r["missing"][f"supply_factions.{k}"] = (r["missing"][f"supply_factions.{k}"].rstrip(".") + note)[:300]


def section_ah_writs(ctx):
    """Item 2. Offline: reads a cached prices file (waypoint.ah_prices writes it).
    No --prices -> "unavailable". A --prices file that is missing or malformed,
    or for a house other than us-111, is an error (exit 2), never a guess."""
    from . import ah_writs
    path = ctx.get("prices_path")
    if not path:
        return "unavailable", ah_writs.unavailable("No --prices file given.")
    if not gfs.isfile(path, **_guard("--prices")):
        raise ah_writs.PricesInvalid(f"--prices file not found: {os.path.basename(path)} "
                                     "(fix the path, or leave --prices / WAYPOINT_AH_PRICES unset for 'unavailable')")
    from .ah_prices import load_prices
    doc, raw = load_prices(path)
    section = ah_writs.build(doc, raw, ctx["date"], ctx["doc"].get("characters") or [])
    return section["ah_status"], section


def section_day_diff(ctx):
    """Item 3. Diff against the newest earlier snapshot in --history (default: --out)."""
    if not ctx.get("history_dir"):
        return "skipped", {"status": "skipped", "previous_date": None, "previous_sha256": None,
                           "skipped_previous": [], "characters": [], "added": [], "removed": []}
    from . import day_diff
    path_deny.check_path(ctx["history_dir"], **_guard("--history"))  # day_diff lists and reads it
    return day_diff.build(ctx["history_dir"], ctx["date"], ctx["doc"])


def load_pc_json(path, report_date):
    """A snapshot the PC bundle printed (characters only). Validated, same date."""
    try:
        with gfs.open(path, encoding="utf-8", **_guard("--pc-json")) as fh:
            doc = json.load(fh)
    except gfs.CredentialPathDenied:
        raise
    except (OSError, ValueError) as exc:
        raise SchemaError(f"--pc-json {os.path.basename(path)}: unreadable ({exc})") from exc
    if not isinstance(doc, dict) or doc.get("format") != DAILY_FORMAT:
        raise SchemaError(f"--pc-json {os.path.basename(path)}: not a {DAILY_FORMAT} document")
    if doc.get("schema_version") != DAILY_VERSION:
        raise SchemaError(f"--pc-json {os.path.basename(path)} is schema_version {doc.get('schema_version')!r}; "
                          f"this build reads schema_version {DAILY_VERSION}. Rebuild the PC bundle output with the current zip.")
    doc.pop("skipped", None)  # the PC's stderr line is not a v6 field: dropped unread, never carried or quoted
    validate_or_raise(doc, SCHEMA)
    if doc["date"] != report_date:
        raise SchemaError(f"--pc-json is for {doc['date']}, not {report_date}")
    return doc


# section name -> (output key, builder). Items 2 and 3 replace their builders.
SECTIONS = (
    ("characters", "characters", section_characters),
    ("ah_writs", "ah_writs", section_ah_writs),
    ("day_diff", "day_diff", section_day_diff),
)


def _tracked(path):
    """T-003 tracked-items config: default checked-in file (bundled in the zip) or --tracked-items."""
    from . import tracked_items
    if path:
        check_input_path(path, "--tracked-items")
    config = tracked_items.load(path)
    raw = json.dumps(config, sort_keys=True).encode("utf-8")
    return {"config": config, "info": {"file": os.path.basename(path) if path else "tracked_items.json (default)",
                                       "sha256": hashlib.sha256(raw).hexdigest(),
                                       "item_ids": [i["item_id"] for i in config["items"]]}}


def _tracked_characters(path, characters=None):
    """T-003 tracked-characters config (WAYPOINT.md roster): default checked-in
    file (bundled in the zip), --tracked-characters, or explicit (name, surname)
    pairs from a caller (tests)."""
    from . import tracked_items
    if characters is not None:
        chars, label = tuple(tuple(c) for c in characters), "characters argument"
    else:
        if path:
            check_input_path(path, "--tracked-characters")
        chars = tracked_items.load_characters(path)
        label = os.path.basename(path) if path else "tracked_characters.json (default)"
    names = [f"{n} {sn}" for n, sn in chars]
    return chars, {"file": label, "sha256": hashlib.sha256(json.dumps(names).encode("utf-8")).hexdigest(),
                   "characters": names}


def _pc_config_mismatch(pc_chars, pc_items):
    """--pc-json: the PC zip carries its own copies of both configs. Any
    difference from the box's means an outdated zip on the PC: say so loudly."""
    box_items = _tracked(None)["info"]
    box_chars = _tracked_characters(None)[1]
    out = []
    for what, pc, box, key in (("tracked-items", pc_items, box_items, "item_ids"),
                               ("tracked-characters", pc_chars, box_chars, "characters")):
        if pc["sha256"] != box["sha256"]:
            out.append({"section": "characters", "code": "pc_config_mismatch", "text": (
                f"PC/BOX CONFIG MISMATCH: the PC output used a different {what} config "
                f"(sha256 {pc['sha256'][:12]}, {key} {pc[key]}) than the box (sha256 {box['sha256'][:12]}, "
                f"{key} {box[key]}). The zip on the PC is out of date: copy the current zip and rerun.")[:300]})
    return out


def build(report_date: str, input_dir: str, prices_path: str | None = None,
          history_dir: str | None = None, pc_json: str | None = None, tracked_items_path: str | None = None,
          characters=None, tracked_characters_path: str | None = None, skipped=None, blizzard_dir=None) -> dict:
    """characters: (name, surname) pairs to report, overriding the tracked-characters
    config (tests pass synthetic ones)."""
    comp = _companion()
    pc_doc = None
    if blizzard_dir and not gfs.isdir(blizzard_dir, **_guard("--blizzard-dir")):
        raise InputRefused("--blizzard-dir is not a folder (a dated raw Blizzard API pull)")
    if pc_json:
        for flag, value in (("--tracked-items", tracked_items_path),
                            ("--tracked-characters", tracked_characters_path or characters)):
            if value:
                raise SchemaError(f"{flag} applies where the SavedVariables are read: pass it to the PC run, "
                                  "not with --pc-json")
        pc_doc = load_pc_json(pc_json, report_date)
        status, reason, sources, docs = pc_doc["pc_status"], pc_doc["pc_reason"], pc_doc["sources"], {}
        tracked = {"config": None, "info": pc_doc["tracked_items_config"]}
        characters, chars_info = (), pc_doc["tracked_characters_config"]
    else:
        path_deny.check_path(input_dir, **_guard("--input"))
        check_input_path(input_dir)
        tracked = _tracked(tracked_items_path)
        characters, chars_info = _tracked_characters(tracked_characters_path, characters)
        status, reason, sources, docs = read_input(input_dir)
    ctx = {"date": report_date, "pc_status": status, "docs": docs, "slug_of": comp.slug_of, "input_dir": input_dir,
           "prices_path": prices_path, "history_dir": history_dir, "pc_doc": pc_doc,
           "tracked": tracked, "characters": tuple(characters), "warnings": [], "skipped": skipped}
    doc = {
        "format": DAILY_FORMAT,
        "schema_version": DAILY_VERSION,
        "date": report_date,
        "timezone": "America/Chicago",
        "pc_status": status,
        "pc_reason": reason,
        "sources": sources,
        "sections": {},
    }
    ctx["doc"] = doc
    for name, key, fn in SECTIONS:
        doc["sections"][name], doc[key] = fn(ctx)
        if name == "characters" and blizzard_dir:  # before ah_writs and day_diff read the characters
            apply_blizzard(doc[key], blizzard_dir, ctx["warnings"])
    doc["tracked_characters_config"] = chars_info
    doc["tracked_items_config"] = tracked["info"]
    doc["wayscribe_note"] = WAYSCRIBE_NOTE
    doc["warnings"] = list(ctx["warnings"])
    if pc_doc is not None:
        doc["warnings"] += _pc_config_mismatch(chars_info, tracked["info"])
    validate_or_raise(doc, SCHEMA)
    return doc


def dumps(doc) -> str:
    return _companion()._dump(doc)


def write(doc, out_dir) -> tuple[str, bool]:
    """Atomic write; returns (path, changed). Unchanged content is left alone. Every path is checked
    first (guarded_fs): a denied --out raises InputDenied before anything is written."""
    out = _guard("--out")
    gfs.makedirs(out_dir, exist_ok=True, **out)
    path = os.path.join(out_dir, f"{doc['date']}.json")
    text = dumps(doc)
    if gfs.isfile(path, **out):
        with gfs.open(path, encoding="utf-8", **out) as fh:
            if fh.read() == text:
                return path, False
    fd, tmp = gfs.mkstemp(out_dir, f".{doc['date']}.", ".tmp", **out)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(tmp, 0o644)
    gfs.replace(tmp, path, **out)
    return path, True


def _iso_date(value):
    try:
        return _date.fromisoformat(value).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError("expected YYYY-MM-DD")


def _today_ct():
    return sv_characters.ct_datetime(datetime.now().timestamp()).date().isoformat()


def _emit(doc):
    """UTF-8 to stdout regardless of the console code page (Windows cp1252)."""
    data = dumps(doc).encode("utf-8")
    buf = getattr(sys.stdout, "buffer", None)
    if buf is None:
        sys.stdout.write(data.decode("utf-8"))
    else:
        sys.stdout.flush(); buf.write(data); buf.flush()


def _emit_skipped(skipped):
    """After a successful run's output: ONE stderr JSON line {"skipped": [...]}, none if empty (Lead 2026-12-05)."""
    if skipped:
        sys.stderr.write(json.dumps({"skipped": skipped}) + "\n")


def check_pc_config_file(path, flag, expected):
    """PC overrides open only a regular file with the expected name (never an arbitrary path,
    never through a symlink); the resolved path also passes the credential/config denylist."""
    path_deny.check_path(path, **_guard(flag))
    check_input_path(path, flag)
    if (os.path.basename(path) != expected or gfs.islink(path, **_guard(flag)) or not gfs.isfile(path, **_guard(flag))):
        raise InputRefused(f"{flag} must be a regular file named {expected}")
    check_input_path(gfs.resolved(path, **_guard(flag)), flag)


@gfs.exits_2_on_denial("waypoint-pc: FAILED")
def pc_main(argv=None):
    """Read-only PC entry (the zip's __main__): JSON to stdout, writes nothing.

    python -B waypoint-pc.zip --input "<WOW>\\_forever_\\WTF\\Account\\<ACCOUNT>" [--date YYYY-MM-DD]
    """
    ap = argparse.ArgumentParser(prog="waypoint-pc", description="Waypoint daily snapshot, read-only, JSON to stdout.")
    ap.add_argument("--date", type=_iso_date, default=_today_ct())
    ap.add_argument("--input", required=True, help="WTF\\Account\\<ACCOUNT> folder")
    ap.add_argument("--tracked-items", default=None,
                    help="tracked-items JSON (default: the copy inside the zip)")
    ap.add_argument("--tracked-characters", default=None,
                    help="tracked-characters JSON (default: the copy inside the zip)")
    args = ap.parse_args(argv)
    try:
        if args.tracked_items:
            check_pc_config_file(args.tracked_items, "--tracked-items", "tracked_items.json")
        if args.tracked_characters:
            check_pc_config_file(args.tracked_characters, "--tracked-characters", "tracked_characters.json")
        doc = build(args.date, args.input, tracked_items_path=args.tracked_items,
                    tracked_characters_path=args.tracked_characters, skipped=(skipped := []))
    except (InputRefused, SavedVariablesError, sv_characters.DataError, SchemaError) + _late_errors() as exc:
        print(f"waypoint-pc: FAILED: {exc}", file=sys.stderr)
        return 2
    _emit(doc)
    _emit_skipped(skipped)
    return 0


@gfs.exits_2_on_denial("daily_snapshot: FAILED, nothing written")
def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m waypoint.daily_snapshot", description=__doc__.split("\n\n")[0])
    ap.add_argument("--date", type=_iso_date,
                    default=_today_ct(),
                    help="report date YYYY-MM-DD (default: today in America/Chicago)")
    ap.add_argument("--input", default=os.environ.get("WAYPOINT_SV_DIR", DEFAULT_INPUT),
                    help="WTF/Account/<ACCOUNT> folder or a copy of one")
    ap.add_argument("--out", default=os.environ.get("WAYPOINT_SNAPSHOT_DIR", DEFAULT_OUT))
    ap.add_argument("--prices", default=os.environ.get("WAYPOINT_AH_PRICES"),
                    help="cached us-111 prices JSON from `python3 -m waypoint.ah_prices` (offline read)")
    ap.add_argument("--history", default=None,
                    help="folder of earlier <date>.json snapshots for day_diff (default: --out, i.e. snapshots/); "
                         "must exist (missing -> exit 2)")
    ap.add_argument("--pc-json", default=None,
                    help="use characters from a snapshot the PC bundle printed instead of --input")
    ap.add_argument("--tracked-items", default=None,
                    help="tracked-items JSON (default: config/tracked_items.json); not with --pc-json")
    ap.add_argument("--tracked-characters", default=None,
                    help="tracked-characters JSON (default: config/tracked_characters.json); not with --pc-json")
    ap.add_argument("--blizzard-dir", default=None,
                    help="dated raw Blizzard API pull (<DIR>/<slug>/reputations.json): fills a null supply faction")
    ap.add_argument("--stdout", action="store_true", help="print JSON, write no file")
    args = ap.parse_args(argv)
    try:
        for flag, value in (("--prices", args.prices), ("--pc-json", args.pc_json), ("--blizzard-dir", args.blizzard_dir),
                            ("--history", args.history), ("--out", args.out), ("--tracked-items", args.tracked_items),
                            ("--tracked-characters", args.tracked_characters)):
            if value:
                path_deny.check_path(value, **_guard(flag))
                check_input_path(value, flag)
        doc = build(args.date, args.input, args.prices, args.history or args.out, args.pc_json, args.tracked_items,
                    tracked_characters_path=args.tracked_characters, skipped=(skipped := []), blizzard_dir=args.blizzard_dir)
    except (InputRefused, SavedVariablesError, sv_characters.DataError, SchemaError) + _late_errors() as exc:
        print(f"daily_snapshot: FAILED, nothing written: {exc}", file=sys.stderr)
        return 2
    if args.stdout:
        _emit(doc)
        _emit_skipped(skipped)
        return 0
    path, changed = write(doc, args.out)
    print(f"daily_snapshot: {path} ({'written' if changed else 'unchanged'}; pc_status={doc['pc_status']}; "
          f"{len(doc['characters'])} characters)")
    _emit_skipped(skipped)
    return 0


if __name__ == "__main__":
    sys.exit(main())
