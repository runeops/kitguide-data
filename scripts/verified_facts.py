"""Verified-facts overrides loader with source and confidence labels (KGD-verified-facts-loader).
Usage: python3 scripts/verified_facts.py [--config PATH] [--facts PATH] [--out PATH]
The overrides file (append-only JSONL, newest line per key wins) is found only through the config key
"overrides_path" (relative to the repo root, or absolute); a missing config or overrides file means no
overrides and one stderr log line. Prints each key fact with value, source and confidence label as JSON.
Errors exit 2 with one fixed stderr line, no path. See docs/verified-facts.md."""
import argparse, json, math, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path: sys.path.insert(0, ROOT)
from waypoint import guarded_fs as gfs  # noqa: E402

PREFIX = "verified_facts: FAILED"
DEFAULT_CONFIG = os.path.join(ROOT, "config", "verified_facts.json")
CONFIG_FORMAT = "waypoint-verified-facts"
LINE_SCHEMA = "verified-facts/v1"
MISSING_LOG = "VERIFIED FACTS: overrides file not found; continuing with no overrides"
KEY_FIELDS = ("kind", "profession", "recipe", "field")

# Trust order, highest first (data-accuracy standards, 2026-12-11).
UNCONFIRMED = "unconfirmed override"  # an override not confirmed in game that no source backs; ranks last (Lead 14:50 CT)
IN_GAME = "in-game confirmation"
TRUST_ORDER = (IN_GAME, "saved addon data", "Wowhead Forever",
               "warcraft-forever MCP/Polestar", "Mastercraft static DB", "ForeverDB", UNCONFIRMED)
CONFIDENCE = ("confirmed_in_game", "two_sources_agree", "single_source")
_ALIASES = (("in-game", IN_GAME), ("in game", IN_GAME),
            ("savedvariables", "saved addon data"), ("saved addon", "saved addon data"),
            ("mastercraft", "Mastercraft static DB"), ("polestar", "warcraft-forever MCP/Polestar"),
            ("wowhead", "Wowhead Forever"), ("warcraft-forever", "warcraft-forever MCP/Polestar"),
            ("mcp", "warcraft-forever MCP/Polestar"), ("foreverdb", "ForeverDB"))


class VerifiedFactsError(Exception):
    """One fixed message, never a path."""


def trust_name(source):
    """Map a free-text source label to a trust-order word; unknown labels are kept as written."""
    s = str(source).strip()
    if s in TRUST_ORDER:
        return s
    low = s.lower()
    for needle, name in _ALIASES:
        if needle in low:
            return name
    return s


def rank(source):
    name = trust_name(source)
    return TRUST_ORDER.index(name) if name in TRUST_ORDER else len(TRUST_ORDER)


def _same(a, b):
    return isinstance(a, bool) == isinstance(b, bool) and a == b


def _sig(value):
    return json.dumps(value, sort_keys=True)


def _scalar(v):
    """A bool, int, finite float or str (NaN, Infinity and 1e999 are not facts)."""
    return isinstance(v, (bool, int, str)) or (isinstance(v, float) and math.isfinite(v))


def _text(v):
    return isinstance(v, str) and bool(v.strip())


def _source_row(x):
    return isinstance(x, dict) and _text(x.get("source")) and "value" in x and _scalar(x["value"])


def valid_line(o):
    if not isinstance(o, dict) or o.get("schema") != LINE_SCHEMA:
        return False
    if not all(_text(o.get(k)) for k in KEY_FIELDS):
        return False
    if "value" not in o or not _scalar(o["value"]) or o.get("confidence") not in CONFIDENCE:
        return False
    ov = o.get("overrides", [])
    return isinstance(ov, list) and all(_source_row(x) for x in ov)


def parse_jsonl(data):
    """data: str or bytes -> (overrides by key, skipped count). Newest (last) valid line per key wins.
    A blank line is ignored; any other line that is not a valid verified-facts/v1 object (bad UTF-8,
    bad or too-deep JSON, wrong field) is skipped and counted. Never raises on content."""
    out, skipped = {}, 0
    for raw in data.split(b"\n" if isinstance(data, bytes) else "\n"):
        try:
            line = (raw.decode("utf-8") if isinstance(raw, bytes) else raw).lstrip("﻿")
            if not line.strip():
                continue
            o = json.loads(line)
        except (ValueError, RecursionError):  # UnicodeDecodeError and JSONDecodeError are ValueErrors
            skipped += 1
            continue
        if not valid_line(o):
            skipped += 1
            continue
        out[tuple(o[k] for k in KEY_FIELDS)] = o
    return out, skipped


def _read(path, what, mode="r"):
    with gfs.open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"}), what=what) as fh:
        return fh.read()


def _load_json(path, what, bad):
    try:
        return json.loads(_read(path, what))
    except (ValueError, RecursionError):
        raise VerifiedFactsError(bad) from None


def overrides_path(config_path=None):
    """-> the overrides path from config, or None when the config file is missing."""
    cfg = config_path or DEFAULT_CONFIG
    if not gfs.lexists(cfg, what="verified facts config"):
        return None
    doc = _load_json(cfg, "verified facts config", "verified facts config is not valid JSON")
    p = doc.get("overrides_path") if isinstance(doc, dict) and doc.get("format") == CONFIG_FORMAT else None
    if not _text(p) or "\0" in p:
        raise VerifiedFactsError("verified facts config has no usable overrides_path")
    return p if os.path.isabs(p) else os.path.normpath(os.path.join(ROOT, p))


def load_overrides(config_path=None, log=None):
    """-> (overrides by key, skipped count). Missing config or overrides file: ({}, 0) and one log line."""
    log = log or sys.stderr
    path = overrides_path(config_path)
    if path is None or not gfs.lexists(path, what="verified facts overrides"):
        print(MISSING_LOG, file=log, flush=True)
        return {}, 0
    return parse_jsonl(_read(path, "verified facts overrides", "rb"))


def _order(rows):
    return sorted(rows, key=lambda s: (rank(s["source"]), trust_name(s["source"]), _sig(s["value"])))


def _label(value, rows):
    """The confidence label for the chosen value, from the sources that state it."""
    names = {trust_name(s["source"]) for s in rows if _same(s["value"], value)}
    if IN_GAME in names:
        return "confirmed_in_game"
    return "two_sources_agree" if len(names) >= 2 else "single_source"


def resolve(key, sources, override):
    """One key fact: override first, then the listed and given sources in trust order, each with its source."""
    sources, shown = _order(sources), []
    pool = list(sources)
    if override is not None:
        value, confidence = override["value"], override["confidence"]
        pool = [{"source": x["source"], "value": x["value"]} for x in override.get("overrides", [])] + sources
        backing = _order(x for x in pool if _same(x["value"], value))
        if confidence == "confirmed_in_game":
            src = IN_GAME
        elif backing:  # the highest-ranked source that states the override value
            src = trust_name(backing[0]["source"])
        else:
            src = UNCONFIRMED
        shown.append({"value": value, "source": src, "override": True})
    else:
        value = sources[0]["value"] if sources else None
        confidence = _label(value, sources)
    seen = {(_sig(x["value"]), x["source"]) for x in shown}
    for s in _order(pool):
        sig = (_sig(s["value"]), trust_name(s["source"]))
        if sig not in seen:
            seen.add(sig)
            shown.append({"value": s["value"], "source": sig[1], "override": False})
    fact = dict(zip(KEY_FIELDS, key))
    fact.update(value=value, source=shown[0]["source"] if shown else UNCONFIRMED, confidence=confidence,
                disagreement=any(not _same(x["value"], value) for x in shown), values=shown)
    return fact


def build(overrides, source_facts=()):
    """source_facts: iterable of {kind, profession, recipe, field, value, source}. -> facts sorted by key."""
    grouped = {}
    for s in source_facts:
        grouped.setdefault(tuple(s[f] for f in KEY_FIELDS), []).append({"source": s["source"], "value": s["value"]})
    return [resolve(k, grouped.get(k, []), overrides.get(k)) for k in sorted(set(grouped) | set(overrides))]


def load_source_facts(path):
    doc = _load_json(path, "--facts", "--facts is not valid JSON")
    rows = doc.get("facts") if isinstance(doc, dict) else doc
    if not isinstance(rows, list) or not all(_source_row(r) and all(_text(r.get(f)) for f in KEY_FIELDS) for r in rows):
        raise VerifiedFactsError("--facts has an unexpected shape")
    return rows


def render(skipped, facts):
    doc = {"format": "verified-facts", "schema_version": 1, "skipped_malformed": skipped, "facts": facts}
    return json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=True) + "\n"


def _stdout(text):
    """Write LF bytes even on Windows (no newline translation), so stdout matches --out byte for byte."""
    sys.stdout.flush()
    buf = getattr(sys.stdout, "buffer", None)
    if buf: buf.write(text.encode("ascii"))
    else: sys.stdout.write(text)
    sys.stdout.flush()


class Args(argparse.ArgumentParser):
    def error(self, message):  # argparse's own text is multi-line and may echo a path
        raise VerifiedFactsError("bad or missing argument value")


@gfs.exits_2_on_denial(PREFIX)
def main(argv=None):
    ap = Args(prog="verified_facts.py")
    ap.add_argument("--config", help="config file naming overrides_path (default config/verified_facts.json)")
    ap.add_argument("--facts", help="optional JSON list of source facts to merge under the overrides")
    ap.add_argument("--out", help="write the JSON here instead of stdout")
    try:
        a = ap.parse_args(argv)
        overrides, skipped = load_overrides(a.config)
        facts = build(overrides, load_source_facts(a.facts) if a.facts else ())
        text = render(skipped, facts)
        if a.out:
            with gfs.open(a.out, "w", encoding="ascii", newline="\n", what="--out") as fh:
                fh.write(text)
        else:
            _stdout(text)
    except VerifiedFactsError as exc:
        print(f"{PREFIX}: {exc}", file=sys.stderr, flush=True)
        return 2
    except OSError as exc:  # its message can carry a path: print the kind only
        print(f"{PREFIX}: cannot read or write a file ({type(exc).__name__})", file=sys.stderr, flush=True)
        return 2
    print(f"verified facts: {len(facts)} facts, {len(overrides)} overrides, {skipped} malformed lines skipped",
          file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
