"""Missing vendor recipes for one of the owner's alts (LED-48, Ring 1 Coach, D-035): a Markdown section on stdout.
Usage: python3 scripts/vendor_recipes_report.py --pull-dir raw/blizzard-api/<day> --alt <slug> --faction Alliance|Horde
    [--zone Z] [--nearby Z ...] [--catalog <cache>/<pin>/recipe-sources.json] [--roster FILE] [--now ISO] [--all-recipes]
Box only; reads through waypoint.guarded_fs, writes nothing. Known recipes join BY NAME (Armory ids are SkillLineAbility
ids, catalog ids QuestieDB item ids). No professions.json or known-recipe list is unknown, never zero known; a profession
absent from a present professions.json is not learned. Errors exit 2 with one fixed stderr line, no path and no name."""
import argparse, json, os, re, sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path: sys.path.insert(0, ROOT)
from waypoint import guarded_fs as gfs, questie_recipes as qr, tracked_items, vendor_recipes as vr  # noqa: E402

PREFIX, BAD_CATALOG, CAP = "vendor_recipes_report: FAILED", "catalog unreadable or wrong format", 16384  # CAP: D-035
PROFS, SLUG = ("Tailoring", "Enchanting"), re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
FACTION = {"A": "Alliance", "H": "Horde", "AH": "Neutral", None: "Neutral"}  # null: Neutral, labelled; other: dropped

class Failed(Exception): """One fixed message, never a path or a name."""
class Args(argparse.ArgumentParser):
    def error(self, message): raise Failed("bad or missing argument value")  # argparse's text may echo a value
def _t(text, cap=80):
    text = " ".join(str(text).split())
    return text if len(text) <= cap else text[:cap - 1] + "\u2026"
def _norm(text): return text.strip().casefold()
def _utc(dt): return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
def _read_json(path, what, fail):  # -> (document, the opened file's modification time as UTC "Z")
    try:
        with gfs.open(path, encoding="utf-8-sig", what=what) as fh:
            return json.load(fh), _utc(datetime.fromtimestamp(os.fstat(fh.fileno()).st_mtime, timezone.utc))
    except gfs.CredentialPathDenied:
        raise
    except (OSError, ValueError, OverflowError):  # their text can carry a path
        raise Failed(fail) from None
def load_catalog(path):  # -> ([(VendorRecipe, faction_unknown)], skipped, source, observed_at, shared (profession, name) keys)
    doc, observed = _read_json(path, "--catalog", BAD_CATALOG)
    if not (isinstance(doc, dict) and doc.get("format") == "questie-recipe-sources" and type(doc.get("schema_version")) is int
            and doc["schema_version"] == 1 and isinstance(doc.get("pin"), str) and re.fullmatch(r"[0-9a-f]{7,40}", doc["pin"])
            and isinstance(doc.get("recipes"), list)):
        raise Failed(BAD_CATALOG)
    source, rows, skipped, ids = f"QuestieDB recipe-sources cache {doc['pin'][:7]}", [], 0, {}
    for r in doc["recipes"]:  # ids: item ids per name over EVERY item, vendor rows or not; non-list vendors: one bad row
        if isinstance(r, dict) and isinstance(r.get("recipe"), str) and isinstance(r.get("profession"), str):
            ids.setdefault((_norm(r["profession"]), _norm(r["recipe"])), set()).add(json.dumps(r.get("item_id")))
        for v in r["vendors"] if isinstance(r, dict) and isinstance(r.get("vendors"), list) else [None]:
            try:  # no "faction" key is malformed (the cache writes null), never a KeyError
                if (f := v.get("faction", "absent")) not in FACTION or r.get("profession") not in PROFS: raise ValueError("drop")
                xy = (v.get("x"), v.get("y"))
                xy = xy if all(type(c) in (int, float) and 0 <= c <= 100 for c in xy) else None
                rows.append((vr.VendorRecipe(r.get("item_id"), r.get("recipe"), r["profession"], None, v.get("npc"), v.get("zone"),
                                             xy, FACTION[f], False, True, source, observed), f is None))
            except (AttributeError, TypeError, ValueError):
                skipped += 1
    return rows, skipped, source, observed, {k for k, s in ids.items() if len(s) > 1}
def load_known(pull, slug):
    """-> {profession: None (unknown) or set of normalized known names}; a profession not in it is not learned."""
    if not gfs.isfile(path := os.path.join(pull, slug, "professions.json"), what="--pull-dir"): return dict.fromkeys(PROFS)
    doc, found = _read_json(path, "--pull-dir", "professions unreadable")[0], {}
    try:
        for e in (doc.get("primaries") or []) + (doc.get("secondaries") or []):
            if (name := (e.get("profession") or {}).get("name")) not in PROFS:
                continue
            lists = [x for x in [e.get("known_recipes")] + [t.get("known_recipes") for t in e.get("tiers") or []] if x is not None]
            if not all(isinstance(x, list) for x in lists): raise TypeError("known_recipes")
            names = {_norm(k["name"]) for x in lists for k in x if isinstance(k, dict) and isinstance(k.get("name"), str)}
            found[name] = (found.get(name) or set()) | names if lists else found.get(name)
    except (AttributeError, TypeError):
        raise Failed("professions unreadable or wrong shape") from None
    return found
def pulled_at(pull):
    if not gfs.isfile(path := os.path.join(pull, "summary.json"), what="--pull-dir"): return None
    doc = _read_json(path, "--pull-dir", "summary unreadable")[0]
    try:
        return _utc(datetime.strptime(doc.get("pulled_at_ct"), "%Y-%m-%d %H:%M:%S").replace(tzinfo=ZoneInfo("America/Chicago")))
    except (AttributeError, TypeError, ValueError, KeyError):  # odd or absent stamp: observed time unknown
        return None
def render(a, now, rows, skipped, csrc, cobs, shared, found, observed, day):
    groups = {}  # shared: names on two or more catalog items (any, with or without vendor rows): never known, labelled
    for r, _ in rows: groups.setdefault((_norm(r.profession), _norm(r.name)), set()).add(r.recipe_id)
    ksrc = f"Armory professions pull {_t(day, 40) or 'unknown day'}"
    known = [vr.CharacterKnownRecipes(a.alt, p, None if names is None else frozenset(
        i for (pn, nn), ids in groups.items() if pn == _norm(p) and nn in names and (pn, nn) not in shared for i in ids),
        ksrc, observed) for p, names in found.items()]
    alt = vr.AltContext(a.alt, a.faction, a.zone, tuple(z for z in a.nearby if z.strip()))
    res = vr.missing_vendor_recipes([r for r, _ in rows if r.profession in found], known, alt, now=now,
                                    endgame_only=not a.all_recipes)
    null_faction = {(r.recipe_id, r.vendor_name, r.zone, r.coords) for r, unknown in rows if unknown}
    age = lambda s: "" if s is None else f" ({(now - datetime.fromisoformat(s[:-1] + '+00:00')).total_seconds() / 3600:.1f} h old)"
    head = [f"**Missing vendor recipes: {a.alt}** ({a.faction}, zone {_t(a.zone) if a.zone and a.zone.strip() else 'unknown'})",
            f"Sources: catalog {csrc}, observed {cobs}{age(cobs)}; known recipes {ksrc}, observed {observed or 'unknown'}"
            f"{age(observed)}; value: not ranked (endgame and AH value come later)"]
    head += [f"- {p}: not learned" if p not in found else f"- {p}: known recipes unavailable; not listed as missing"
             for p in PROFS if found.get(p) is None]  # decided from our own inputs, not the core's unknown_characters
    head += [f"- zone unknown: {res.note}"] * (res.status == "zone_unknown")
    head += [f"- skipped {skipped} malformed catalog rows"] * bool(skipped)
    tail = [f"- truncated: showing {len(res.missing)} of {res.total_matches}"] * res.truncated
    if res.status != "zone_unknown" and not res.missing:
        tail += [f"- no vendor in the given zones; {res.unmatched_zone_count} catalog rows are elsewhere "
                 "(possible zone-name mismatch)"] * bool(res.unmatched_zone_count)
        tail += ["- none missing nearby"] * bool(found and all(v is not None for v in found.values()))
    size, lines = sum(len(x.encode()) + 1 for x in head + tail) + 80, []  # 80: room for the cut line
    for e in res.missing:
        labels = ["faction unknown"] * ((e.recipe_id, e.vendor_name, e.zone, e.coords) in null_faction)
        labels += ["name shared (uncertain)"] * ((_norm(e.profession), _norm(e.name)) in shared)
        where = f" ({e.coords[0]:.1f}, {e.coords[1]:.1f})" if e.coords else ""
        line = (f"- {_t(e.name)} ({e.profession}), {_t(e.vendor_name) or 'vendor unknown'}, {_t(e.zone)}{where}, {e.proximity}"
                + (f" [{'; '.join(labels)}]" if labels else ""))
        if size + len(line.encode()) + 1 > CAP:
            tail.insert(0, f"- cut at 16 KB: showing {len(lines)} of {len(res.missing)} listed")
            break
        lines.append(line)
        size += len(line.encode()) + 1
    return "\n".join(head + lines + tail) + "\n"

@gfs.exits_2_on_denial(PREFIX)
def main(argv=None):
    p = Args(description=__doc__.split("Usage:")[0].strip())
    for flag, kw in (("--pull-dir", {"required": True}), ("--alt", {"required": True}), ("--zone", {}), ("--roster", {}),
                     ("--faction", {"required": True, "choices": ("Alliance", "Horde")}), ("--now", {}),
                     ("--nearby", {"action": "append", "default": []}), ("--all-recipes", {"action": "store_true"}),
                     ("--catalog", {"default": os.path.join(ROOT, "cache", "questiedb", qr.PIN, "recipe-sources.json")})):
        p.add_argument(flag, **kw)  # --roster default: the local roster when present, else the checked-in one
    try:
        a = p.parse_args(argv)
        if not SLUG.fullmatch(a.alt): raise Failed("--alt must be a lowercase slug")
        try:
            now = datetime.fromisoformat(a.now) if a.now else datetime.now(timezone.utc)
            if now.utcoffset() is None: raise ValueError("naive")
        except ValueError:
            raise Failed("--now is not a timezone-aware ISO-8601 time") from None
        try:
            roster = {f"{n}-{s}".lower().replace(" ", "-") for n, s in tracked_items.load_characters(a.roster)}
        except gfs.CredentialPathDenied:
            raise
        except (OSError, ValueError):
            raise Failed("roster unreadable or invalid") from None
        if a.alt not in roster: raise Failed("--alt is not one of the owner's alts on the roster")
        if not gfs.isdir(a.pull_dir, what="--pull-dir"): raise Failed("pull folder missing")
        catalog, found, observed = load_catalog(a.catalog), load_known(a.pull_dir, a.alt), pulled_at(a.pull_dir)
        text = render(a, now, *catalog, found, observed, os.path.basename(os.path.normpath(a.pull_dir)))
    except Exception as exc:  # anything the checks missed is still one fixed line: no traceback, path or name
        if isinstance(exc, gfs.CredentialPathDenied): raise  # exits_2_on_denial prints the refusal
        print(f"{PREFIX}: {exc if isinstance(exc, Failed) else 'unexpected malformed input'}", file=sys.stderr, flush=True)
        return 2
    if hasattr(sys.stdout, "reconfigure"): sys.stdout.reconfigure(encoding="utf-8", newline="\n")  # also on Windows
    sys.stdout.write(text)
    return 0

if __name__ == "__main__":
    sys.exit(main())
