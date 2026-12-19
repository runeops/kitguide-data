"""patch-impact/v1 (docs/patch-impact.md): saved news-feed items + an addon list -> evidence rows, "likely" or
"possible", never a judgement on an addon; no row without a match. Pure: no file, db, network, process, env or clock.
The schemas are box-internal dicts, not vendored contracts. Error messages are fixed text, never an input value."""
import json
import re
import unicodedata
from datetime import datetime, timezone

from .news_feed import OFFICIAL_HOSTS, is_official_url
from .schema_check import SchemaError, errors_for

NEWS_FORMAT, ADDONS_FORMAT, FORMAT, VERSION = "patch-impact-news-items", "patch-impact-addons", "patch-impact", 1
EVIDENCE_NOTE = "Name matches between patch-note headings and the addon list. Evidence only, not a judgement."
REASONS = {"folder": 'The heading names the addon folder "{}".', "name": 'The heading names the addon "{}".',
           "token": 'The heading shares the word "{}" with the addon name or folders.'}
STOP = frozenset("action addon addons and auction bag bags bar bars chat config core for frame frames map of options"
                 " raid the tooltip tooltips ui unit units".split())  # generic UI words: never a match on their own
LIMITS = {"items": 500, "headings": 200, "addons": 500, "folders": 20}  # in code: schema_check has no maxItems
TS_RE, _RUN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"), re.compile(r"[^\W\d_]+|\d+")
_TS, _COUNT = {"type": "string", "pattern": f"^{TS_RE.pattern}$"}, {"type": "integer", "minimum": 0}
_TEXT = {"type": "string", "minLength": 1, "maxLength": 300, "pattern": r"\S"}
_ID, _URL = dict(_TEXT, maxLength=80), dict(_TEXT, pattern="^https://")


def _obj(props, fmt=None):
    head = {"format": {"const": fmt}, "schema_version": {"const": VERSION}} if fmt else {}
    return {"type": "object", "additionalProperties": False, "required": [*head, *props], "properties": head | props}


NEWS_SCHEMA = _obj({"items": {"type": "array", "items": _obj({
    "id": _ID, "url": _URL, "title": _TEXT, "published_at": _TS, "headings": {"type": "array", "items": _TEXT}})}},
    NEWS_FORMAT)
ADDONS_SCHEMA = _obj({"addons": {"type": "array", "items": _obj({"name": _TEXT, "folders": {
    "type": "array", "minItems": 1, "items": dict(_TEXT, pattern=r"^[^/\\]*[^\s/\\][^/\\]*$")}})}}, ADDONS_FORMAT)
_MATCH = _obj({"addon": _TEXT, "source": _obj({"id": _ID, "url": _URL, "title": _TEXT, "published_at": _TS,
                                                "age_days": _COUNT}), "heading": _TEXT,
               "heading_from": {"enum": ["heading", "title"]}, "confidence": {"enum": ["likely", "possible"]},
               "matched_on": {"enum": ["folder", "name", "token"]}, "matched_text": _TEXT,
               "reason": {"type": "string", "minLength": 1, "maxLength": 400}})
OUTPUT_SCHEMA = _obj({"generated_at": _TS, "evidence_note": {"const": EVIDENCE_NOTE}, "counts": _obj(
    {"items": _COUNT, "addons": _COUNT, "matches": _COUNT}), "matches": {"type": "array", "items": _MATCH}}, FORMAT)


class PatchImpactError(ValueError):
    """Not a valid input or document (fixed text, never an input value)."""


def loads(raw):
    def _strict(pairs):  # a repeated key, NaN or Infinity: a ValueError, caught below
        if pairs is None or len({key for key, _ in pairs}) != len(pairs):
            raise ValueError("not strict JSON")
        return dict(pairs)
    try:
        text = raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw
        return json.loads(text, object_pairs_hook=_strict, parse_constant=lambda _: _strict(None))
    except (TypeError, ValueError, RecursionError):  # bad UTF-8 or JSON, a number past the digit limit, too deep
        raise PatchImpactError("the input is not strict UTF-8 JSON (bad bytes, a repeated key, NaN or Infinity, "
                               "too deep, or a number too long)") from None


def dumps(doc) -> bytes:
    def _ordered(value, schema):  # the schema's property order is the written key order
        if isinstance(value, dict):
            return {key: _ordered(value[key], schema["properties"][key]) for key in schema["properties"]}
        return [_ordered(row, schema["items"]) for row in value] if isinstance(value, list) else value
    validate(doc)
    try:
        return (json.dumps(_ordered(doc, OUTPUT_SCHEMA), indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    except (ValueError, RecursionError):  # a lone surrogate (\ud800)
        raise PatchImpactError("the document has text that cannot be written as UTF-8 JSON") from None


def epoch(stamp) -> int:
    try:  # a str that fully matches TS_RE (no match: None[0] is a TypeError) and is a real date
        return int(datetime.strptime(TS_RE.fullmatch(stamp)[0], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc).timestamp())
    except (TypeError, ValueError):
        raise PatchImpactError("a timestamp is not UTC like 2026-12-01T18:00:00Z") from None


def _checked(doc, fmt, schema, rows="", inner=""):
    doc = loads(doc) if isinstance(doc, (bytes, str)) else doc
    if not (isinstance(doc, dict) and doc.get("format") == fmt and type(doc.get("schema_version")) is int
            and doc["schema_version"] == VERSION):
        raise PatchImpactError(f"the input is not {fmt} schema_version {VERSION}")
    if rows and isinstance(doc.get(rows), list) and (len(doc[rows]) > LIMITS[rows] or any(
            isinstance(row.get(inner), list) and len(row[inner]) > LIMITS[inner]
            for row in doc[rows] if isinstance(row, dict))):
        raise PatchImpactError(f"{fmt} has too many {rows} or {inner} (limits {LIMITS})")
    try:
        errors = errors_for(doc, schema)
    except SchemaError:  # a faulty schema is a bug, never bad input
        raise
    except (ValueError, RecursionError):  # a number too long to format into an error, or nesting too deep
        errors = [None]
    if errors:
        raise PatchImpactError(f"not a valid {fmt} document")
    return doc


def _order(row):
    return row["addon"].casefold(), -epoch((src := row["source"])["published_at"]), src["id"], row["heading_from"], \
        row["heading"]


def validate(doc) -> dict:
    rows = _checked(doc if isinstance(doc, dict) else None, FORMAT, OUTPUT_SCHEMA)["matches"]
    now = epoch(doc["generated_at"])
    if doc["counts"]["matches"] != len(rows) or rows != sorted(rows, key=_order) or any(
            row["reason"] != REASONS[row["matched_on"]].format(row["matched_text"])
            or (row["confidence"] == "likely") == (row["matched_on"] == "token")
            or row["source"]["age_days"] != (now - epoch(row["source"]["published_at"])) // 86400 for row in rows):
        raise PatchImpactError("the matches do not agree with their counts, order, reasons or ages")
    return doc


def read(raw) -> dict:  # patch-impact/v1 bytes or text -> the validated document
    return validate(loads(raw))


def tokens(text) -> list:  # lowercase NFKC alphanumeric runs, split at CamelCase, underscores, hyphens and digits
    out = []
    for run in _RUN.findall(unicodedata.normalize("NFKC", text)):
        cuts = [i for i in range(1, len(run))
                if run[i].isupper() and (run[i - 1].islower() or run[i + 1:i + 2].islower())]  # aB, ABc: B starts
        out += [run[a:b].lower() for a, b in zip([0, *cuts], [*cuts, len(run)])]
    return out


def build(items_doc, addons_doc, generated_at) -> dict:
    now = epoch(generated_at)
    items = _checked(items_doc, NEWS_FORMAT, NEWS_SCHEMA, "items", "headings")["items"]
    addons = _checked(addons_doc, ADDONS_FORMAT, ADDONS_SCHEMA, "addons", "folders")["addons"]
    try:
        if not all(is_official_url(item["url"]) for item in items):
            raise ValueError
    except ValueError:  # also news_feed.FeedError, a url that does not parse
        raise PatchImpactError(f"a news item url is not https on {' or '.join(sorted(OFFICIAL_HOSTS))}") from None
    if any(epoch(item["published_at"]) > now for item in items):
        raise PatchImpactError("a news item is published after generated_at")
    for seen in ([i["id"] for i in items], [a["name"].strip().casefold() for a in addons],
                 [f.strip().casefold() for a in addons for f in a["folders"]]):
        if len(set(seen)) != len(seen):
            raise PatchImpactError("two news items share an id, or two addons share a name or a folder")
    rows, index = [], {}  # slots: every heading, then the title, of each item; index: non-STOP token -> slot numbers
    slots = [(item, src, text, tokens(text)) for item in items
             for text, src in [(heading, "heading") for heading in item["headings"]] + [(item["title"], "title")]]
    for n, slot in enumerate(slots):
        for token in set(slot[3]) - STOP:
            index.setdefault(token, set()).add(n)
    for addon in addons:  # likely: a folder or name run (longest first, folders first); possible: one 5+ word
        texts = sorted(((on, t, tokens(t)) for on, t in [("folder", f) for f in addon["folders"]]
                        + [("name", addon["name"])]), key=lambda r: -len(r[2]))
        runs = [r for r in texts if set(r[2]) - STOP]
        words = list(dict.fromkeys(t for r in runs for t in r[2] if len(t) >= 5 and t not in STOP))
        found = {}  # (item id, heading text) -> one match: likely over possible ("likely" < "possible"), first on a tie
        for slot in sorted(set().union(*(index.get(t, ()) for r in runs for t in r[2]))):
            item, src, text, h = slots[slot]
            hit = next((("likely", on, t) for on, t, run in runs if any(
                h[i:i + len(run)] == run for i in range(len(h) - len(run) + 1))), None) or next(
                (("possible", "token", word) for word in words if word in h), None)
            if hit and found.get((item["id"], text), ("~",))[0] > hit[0]:
                found[item["id"], text] = (*hit, item, src, text)
        rows += [{"addon": addon["name"], "source": {k: item[k] for k in ("id", "url", "title", "published_at")} | {
            "age_days": (now - epoch(item["published_at"])) // 86400}, "heading": text, "heading_from": src,
            "confidence": confidence, "matched_on": on, "matched_text": matched, "reason": REASONS[on].format(matched)}
            for confidence, on, matched, item, src, text in found.values()]
    doc = {"format": FORMAT, "schema_version": VERSION, "generated_at": generated_at, "evidence_note": EVIDENCE_NOTE,
           "counts": {"items": len(items), "addons": len(addons), "matches": len(rows)},
           "matches": sorted(rows, key=_order)}
    return read(dumps(doc))  # validated, writable as UTF-8 JSON, and exactly what a reader of the bytes gets
