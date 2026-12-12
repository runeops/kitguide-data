"""Build Addonwell exchange files from the feature catalog, collection, and optional trends.

Usage:
    python3 scripts/addonwell_export.py
    python3 scripts/addonwell_export.py --generated-at 2026-11-23T15:40:00Z --out exchange/outbox/2026-11-23

Reads (all optional except the catalog):
    contract/v1/seed/feature-catalog.json
    newest pc/addonwell-collection-*.json
    research/addon-trends/suggestions-latest.json (if present)
    a feature-owner-map export, if --plan is given

Writes waypoint-suggestions and feature-plan-proposals batches under
exchange/outbox/<date>/ (or --out). Does not write to the owner's PC.
Installs stay the owner's click in Addonwell.

When no plan export is available, based_on_plan_revision and every
expect_before are null (new features). Real conflict checks start once
The owner exports his plan. Wayfarer/Emberkeep (chronicle) is seeded once
as a protected add_feature and is never proposed for a later change.

Every path is read, listed and written only through waypoint.guarded_fs: a
path option the deny rule refuses exits 2 (one stderr line, no path; --root
is always checked, even when every other input is given); a
collection file the glob finds and the rule refuses is passed over and
reported after the run's output as ONE stderr JSON line {"skipped": [...]}.
"""
from __future__ import annotations

import argparse, hashlib, json, os, re, sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:  # run as a script, or loaded from its file: the waypoint package
    sys.path.insert(0, ROOT)
from waypoint import guarded_fs as gfs  # noqa: E402
from waypoint.wayscribe import safe_rule, skipped_entry  # noqa: E402
CONTRACT_DIR = os.path.join(ROOT, "contract", "v1")
CATALOG_PATH = os.path.join(CONTRACT_DIR, "seed", "feature-catalog.json")
TRENDS_PATH = os.path.join(ROOT, "research", "addon-trends", "suggestions-latest.json")
COLLECTION_GLOB = os.path.join(ROOT, "pc", "addonwell-collection-*.json")

FORMATS = (
    "waypoint-suggestions",
    "feature-owner-map",
    "feature-plan-proposals",
    "addon-checks",
)
ALLOWED_HOSTS = ("curseforge.com", "github.com", "wowinterface.com", "wago.io")
URL_RE = re.compile(
    r"^https://(www\.)?(curseforge\.com|github\.com|wowinterface\.com|wago\.io)/[^?#]+$"
)
MAX_BYTES = 256 * 1024
MAX_ITEMS = 30
PROTECTED_FEATURES = frozenset({"chronicle"})
PROTECTED_FOLDERS = frozenset({"wayfarer", "emberkeep"})
CHANGE_OPS = frozenset({
    "set_owner", "add_support", "remove_support", "hide_feature", "edit_scope"
})

ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]00:00)$")
FEATURE_RE = re.compile(r"^[a-z0-9_-]{1,80}$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,79}$")
SHA_RE = re.compile(r"^[a-f0-9]{64}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# --- helpers ---

class ExportDenied(gfs.CredentialPathDenied):
    """A path the deny rule refuses: the refusal text only (the rule without the name it matched)."""

    def __init__(self, what, rule, resolved=False):
        super().__init__(what, safe_rule(rule), resolved)


def _guard(what):
    return {"what": what, "error": ExportDenied}


def load_json(path, what="an input file"):
    with gfs.open(path, encoding="utf-8", **_guard(what)) as f:
        return json.load(f)


def dump_json(path, data):
    gfs.makedirs(os.path.dirname(path) or ".", exist_ok=True, **_guard("--out"))
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    with gfs.open(path, "w", encoding="utf-8", **_guard("--out")) as f:
        f.write(text)
    return text


def sha256_file(path):
    h = hashlib.sha256()
    with gfs.open(path, "rb", **_guard("--collection")) as f:
        h.update(f.read())
    return h.hexdigest()


def utc_now(stamp=None):
    if stamp:
        if not ISO_RE.match(stamp):
            raise ValueError(f"generated_at must be ISO-8601 UTC, got {stamp!r}")
        return stamp
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def chicago_date():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/Chicago")).strftime("%Y-%m-%d")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d")


def normalize_url(url):
    if not url:
        return ""
    u = url.strip().rstrip("/").lower()
    u = re.sub(r"^https://www\.", "https://", u)
    return u


def url_allowed(url):
    return bool(url) and bool(URL_RE.match(url))


def newest_collection(root=ROOT, explicit=None, skipped=None):
    """--collection, else the newest pc/addonwell-collection-*.json. A match the deny rule refuses is
    left out (never opened); its entry (no path or name) goes to `skipped`."""
    if explicit:
        return explicit
    denied = []
    paths = sorted(gfs.glob(os.path.join(root, "pc", "addonwell-collection-*.json"), denied_entries=denied,
                            **_guard("--root")))
    if skipped is not None:
        skipped += [skipped_entry(d.rule, "file", scan="addonwell_export")
                    for d in sorted(denied, key=lambda d: d.name)]
    return paths[-1] if paths else None


def installed_urls(collection):
    urls = set()
    names = set()
    for addon in collection.get("addons", []):
        if addon.get("url"):
            urls.add(normalize_url(addon["url"]))
        if addon.get("name"):
            names.add(addon["name"].strip().lower())
    return urls, names


def addon_installed(addon, urls, names):
    if addon.get("external"):
        return True  # unmanaged but present (Wayfarer lives outside Addonwell)
    url = normalize_url(addon.get("url"))
    if url and url in urls:
        return True
    name = (addon.get("name") or "").strip().lower()
    return bool(name and name in names)


def is_protected_feature(feature, addon=None):
    if feature in PROTECTED_FEATURES:
        return True
    folders = [(f or "").lower() for f in (addon or {}).get("folders") or []]
    name = ((addon or {}).get("name") or "").lower()
    if name in PROTECTED_FOLDERS:
        return True
    return any(f in PROTECTED_FOLDERS for f in folders)


def stable_id(prefix, *parts):
    h = hashlib.sha256("|".join("" if p is None else str(p) for p in parts).encode()).hexdigest()
    return f"{prefix}_{h[:8]}"


def addon_ref(addon):
    """Return a contract addon reference (no extra catalog keys)."""
    ref = {
        "name": addon["name"],
        "folders": list(addon.get("folders") or []),
    }
    if addon.get("external"):
        ref["external"] = True
        if addon.get("url"):
            ref["url"] = addon["url"]
    else:
        ref["url"] = addon["url"]
        if "external" in addon:
            ref["external"] = bool(addon["external"])
    return ref


def check_text(value, limit, label, required=False):
    if value is None or value == "":
        if required:
            raise ValueError(f"{label} is required")
        return
    if not isinstance(value, str) or len(value) > limit or any(ord(c) < 32 for c in value):
        raise ValueError(f"{label} must be a single-line string up to {limit} characters")


# --- built-in validation (works without jsonschema) ---

def _err(errors, path, msg):
    errors.append(f"{path}: {msg}")


def validate_addon_ref(addon, path, errors, *, allow_external_without_url=True):
    if not isinstance(addon, dict):
        _err(errors, path, "must be an object")
        return
    check = lambda v, n, lim, req=False: (
        _err(errors, f"{path}.{n}", str(e)) if False else None
    )
    try:
        check_text(addon.get("name"), 160, "name", True)
    except ValueError as e:
        _err(errors, f"{path}.name", str(e))
    folders = addon.get("folders")
    if folders is None:
        folders = []
        if "folders" in addon:
            _err(errors, f"{path}.folders", "must be an array")
    elif not isinstance(folders, list):
        _err(errors, f"{path}.folders", "must be an array")
        folders = []
    else:
        if len(folders) > 32:
            _err(errors, f"{path}.folders", "at most 32 folders")
        for i, folder in enumerate(folders):
            try:
                check_text(folder, 80, "folder", True)
            except ValueError as e:
                _err(errors, f"{path}.folders[{i}]", str(e))
    external = bool(addon.get("external"))
    url = addon.get("url")
    if external:
        if not folders:
            _err(errors, f"{path}.folders", "external addons need at least one folder")
        if url not in (None, "") and not url_allowed(url):
            _err(errors, f"{path}.url", "host is not on the allowlist")
    else:
        if not url or not isinstance(url, str) or not url_allowed(url):
            _err(errors, f"{path}.url", "https URL on an allowlisted host is required")


def validate_size_and_count(data, text, item_key, errors):
    n = len(data.get(item_key) or [])
    if n > MAX_ITEMS:
        _err(errors, item_key, f"{n} items exceeds the limit of {MAX_ITEMS} per file")
    if text is None:
        text = json.dumps(data, ensure_ascii=False)
    size = len(text.encode("utf-8"))
    if size > MAX_BYTES:
        _err(errors, "$", f"{size} bytes exceeds the limit of {MAX_BYTES}")


def validate_document(data, text=None):
    """Return a list of error strings. Empty means the document is acceptable."""
    errors = []
    if not isinstance(data, dict):
        return ["$: document must be an object"]
    fmt = data.get("format")
    if fmt not in FORMATS:
        _err(errors, "format", f"unknown format {fmt!r}")
        return errors
    if data.get("schema_version") != 1:
        _err(errors, "schema_version", "unknown schema_version (only 1 is accepted)")
    if data.get("generated_by") not in ("waypoint", "addonwell"):
        _err(errors, "generated_by", "must be 'waypoint' or 'addonwell'")
    if not isinstance(data.get("generated_at"), str) or not ISO_RE.match(data["generated_at"]):
        _err(errors, "generated_at", "must be ISO-8601 UTC")

    item_key = {
        "waypoint-suggestions": "suggestions",
        "feature-owner-map": "features",
        "feature-plan-proposals": "proposals",
        "addon-checks": "checks",
    }[fmt]
    items = data.get(item_key)
    if not isinstance(items, list):
        _err(errors, item_key, "must be an array")
        items = []
    validate_size_and_count(data, text, item_key, errors)

    if fmt == "waypoint-suggestions":
        digest = data.get("based_on_collection")
        if digest is not None and not (isinstance(digest, str) and SHA_RE.match(digest)):
            _err(errors, "based_on_collection", "must be a sha256 hex digest or null")
        for i, item in enumerate(items):
            p = f"suggestions[{i}]"
            if not isinstance(item, dict):
                _err(errors, p, "must be an object")
                continue
            if not isinstance(item.get("id"), str) or not ID_RE.match(item["id"]):
                _err(errors, f"{p}.id", "invalid id")
            validate_addon_ref(item.get("addon"), f"{p}.addon", errors)
            try:
                check_text(item.get("reason"), 1000, "reason", True)
            except ValueError as e:
                _err(errors, f"{p}.reason", str(e))
            if item.get("recommendation") not in ("add", "consider", "skip"):
                _err(errors, f"{p}.recommendation", "must be add, consider, or skip")
            if "gap_feature" in item and item["gap_feature"] is not None:
                if not isinstance(item["gap_feature"], str) or not FEATURE_RE.match(item["gap_feature"]):
                    _err(errors, f"{p}.gap_feature", "invalid feature key")
            if item.get("overlap"):
                rating = item["overlap"].get("rating")
                if rating not in (None, "none", "low", "partial", "high"):
                    _err(errors, f"{p}.overlap.rating", "invalid rating")
                for j, row in enumerate(item["overlap"].get("with") or []):
                    url = row.get("url")
                    if url and not url_allowed(url):
                        _err(errors, f"{p}.overlap.with[{j}].url", "host is not on the allowlist")
            for j, src in enumerate(item.get("sources") or []):
                if not url_allowed(src.get("url")):
                    _err(errors, f"{p}.sources[{j}].url", "host is not on the allowlist")
                if src.get("quote") is not None:
                    try:
                        check_text(src.get("quote"), 300, "quote")
                    except ValueError as e:
                        _err(errors, f"{p}.sources[{j}].quote", str(e))
            if item.get("expires") and not DATE_RE.match(str(item["expires"])):
                _err(errors, f"{p}.expires", "must be YYYY-MM-DD")

    elif fmt == "feature-owner-map":
        digest = data.get("collection_digest")
        if digest is not None and not (isinstance(digest, str) and SHA_RE.match(digest)):
            _err(errors, "collection_digest", "must be a sha256 hex digest or null")
        for i, item in enumerate(items):
            p = f"features[{i}]"
            if not isinstance(item, dict):
                _err(errors, p, "must be an object")
                continue
            if "notes" in item:
                _err(errors, f"{p}.notes", "private notes must never be exported")
            if not isinstance(item.get("feature"), str) or not FEATURE_RE.match(item["feature"]):
                _err(errors, f"{p}.feature", "invalid feature key")
            try:
                check_text(item.get("name"), 100, "name", True)
            except ValueError as e:
                _err(errors, f"{p}.name", str(e))
            if item.get("scope") is not None:
                try:
                    check_text(item.get("scope"), 500, "scope")
                except ValueError as e:
                    _err(errors, f"{p}.scope", str(e))
            if item.get("owner") is not None:
                validate_addon_ref(item.get("owner"), f"{p}.owner", errors)
            supports = item.get("supports") or []
            if len(supports) > 5:
                _err(errors, f"{p}.supports", "at most 5 supporting addons")
            for j, row in enumerate(supports):
                validate_addon_ref(row.get("addon"), f"{p}.supports[{j}].addon", errors)
                try:
                    check_text(row.get("role"), 300, "role", True)
                except ValueError as e:
                    _err(errors, f"{p}.supports[{j}].role", str(e))

    elif fmt == "feature-plan-proposals":
        for i, item in enumerate(items):
            p = f"proposals[{i}]"
            if not isinstance(item, dict):
                _err(errors, p, "must be an object")
                continue
            if not isinstance(item.get("id"), str) or not ID_RE.match(item["id"]):
                _err(errors, f"{p}.id", "invalid id")
            if item.get("op") not in (
                "set_owner", "add_feature", "add_support", "remove_support",
                "hide_feature", "edit_scope",
            ):
                _err(errors, f"{p}.op", "invalid op")
            if not isinstance(item.get("feature"), str) or not FEATURE_RE.match(item["feature"]):
                _err(errors, f"{p}.feature", "invalid feature key")
            if item.get("confidence") not in ("verified", "likely", "unverified"):
                _err(errors, f"{p}.confidence", "must be verified, likely, or unverified")
            try:
                check_text(item.get("reason"), 1000, "reason", True)
            except ValueError as e:
                _err(errors, f"{p}.reason", str(e))
            before = item.get("expect_before", None)
            if before is not None:
                if not isinstance(before, dict):
                    _err(errors, f"{p}.expect_before", "must be an object or null")
                elif before.get("owner") is not None:
                    validate_addon_ref(before.get("owner"), f"{p}.expect_before.owner", errors)
            after = item.get("after")
            if after is not None:
                if after.get("owner") is not None:
                    validate_addon_ref(after.get("owner"), f"{p}.after.owner", errors)
                supports = after.get("supports") or []
                if len(supports) > 5:
                    _err(errors, f"{p}.after.supports", "at most 5 supporting addons")
                for j, row in enumerate(supports):
                    validate_addon_ref(row.get("addon"), f"{p}.after.supports[{j}].addon", errors)
            for j, ev in enumerate(item.get("evidence") or []):
                kind = ev.get("kind")
                if kind not in ("page", "files", "savedvariables", "community"):
                    _err(errors, f"{p}.evidence[{j}].kind", "invalid kind")
                url = ev.get("url")
                if kind in ("page", "community") and not url_allowed(url):
                    _err(errors, f"{p}.evidence[{j}].url", "page/community evidence needs an allowlisted URL")
                elif url not in (None, "") and not url_allowed(url):
                    _err(errors, f"{p}.evidence[{j}].url", "host is not on the allowlist")
            if is_protected_feature(item.get("feature") or "", (item.get("after") or {}).get("owner")):
                if item.get("op") in CHANGE_OPS:
                    _err(errors, p, "Wayfarer/Emberkeep (chronicle) must never be proposed for change")

    elif fmt == "addon-checks":
        for i, item in enumerate(items):
            p = f"checks[{i}]"
            if not isinstance(item, dict):
                _err(errors, p, "must be an object")
                continue
            if not isinstance(item.get("id"), str) or not ID_RE.match(item["id"]):
                _err(errors, f"{p}.id", "invalid id")
            if item.get("kind") not in ("setting", "presence", "freshness", "readiness", "drift"):
                _err(errors, f"{p}.kind", "invalid kind")
            if item.get("status") not in ("pass", "fail", "unknown", "manual"):
                _err(errors, f"{p}.status", "invalid status")
            if item.get("addon") is not None:
                validate_addon_ref(item.get("addon"), f"{p}.addon", errors)
            if item.get("deadline") not in (None, "") and not DATE_RE.match(str(item["deadline"])):
                _err(errors, f"{p}.deadline", "must be YYYY-MM-DD or null")

    return errors


def validate_or_raise(data, text=None, path=None):
    errors = validate_document(data, text)
    if errors:
        where = f" in {path}" if path else ""
        raise ValueError("contract validation failed" + where + ":\n  " + "\n  ".join(errors))
    return errors


def schema_path(fmt):
    return os.path.join(CONTRACT_DIR, f"{fmt}.schema.json")


def validate_with_jsonschema(data, fmt=None):
    """Validate against the JSON Schema if jsonschema is installed. Returns errors."""
    try:
        import jsonschema
        from jsonschema import Draft202012Validator
    except ImportError:
        return None
    fmt = fmt or data.get("format")
    schema = load_json(schema_path(fmt), "a contract schema")
    validator = Draft202012Validator(schema)
    return [f"{'/'.join(str(p) for p in e.absolute_path) or '$'}: {e.message}" for e in validator.iter_errors(data)]


# --- generation ---

def current_feature_row(plan, feature):
    if not plan:
        return None
    for row in plan.get("features") or []:
        if row.get("feature") == feature:
            return row
    return None


def expect_before_from(row):
    if not row:
        return None
    before = {}
    if row.get("owner"):
        before["owner"] = addon_ref(row["owner"])
    if row.get("scope") is not None:
        before["scope"] = row["scope"]
    return before or None


def build_proposal(feature, plan):
    row = current_feature_row(plan, feature["feature"])
    protected = bool(feature.get("protected") or is_protected_feature(feature["feature"], feature.get("owner")))
    if row is not None and protected:
        return None  # never propose a change to a protected feature
    after = {
        "name": feature["name"],
        "scope": feature.get("scope") or "",
        "owner": addon_ref(feature["owner"]),
        "supports": [
            {"addon": addon_ref(s["addon"]), "role": s["role"]}
            for s in feature.get("supports") or []
        ],
    }
    if protected:
        after["protected"] = True
    if feature.get("hidden"):
        after["hidden"] = True
    return {
        "id": stable_id("pp", feature["feature"], after["owner"].get("url") or after["owner"]["name"]),
        "op": "add_feature" if row is None else "set_owner",
        "feature": feature["feature"],
        "expect_before": expect_before_from(row),
        "after": after,
        "reason": feature["reason"],
        "evidence": list(feature.get("evidence") or []),
        "confidence": feature.get("confidence") or "unverified",
        "requires_install": False,
    }


def catalog_suggestion_to_item(raw):
    item = {
        "id": stable_id("sg", raw["addon"].get("url") or raw["addon"]["name"]),
        "addon": addon_ref(raw["addon"]),
        "reason": raw["reason"],
        "recommendation": raw.get("recommendation") or "add",
    }
    for key in (
        "version_seen", "forever_file_verified", "interface", "mentions",
        "trend", "sources", "gap_feature", "overlap", "settings_to_change",
        "expires", "confidence",
    ):
        if key in raw and raw[key] is not None:
            item[key] = raw[key]
    return item


def load_trends(path):
    if not path or not gfs.isfile(path, **_guard("--trends")):
        return []
    data = load_json(path, "--trends")
    if data.get("format") == "waypoint-suggestions":
        return list(data.get("suggestions") or [])
    if isinstance(data.get("suggestions"), list):
        return list(data["suggestions"])
    raise ValueError(f"{path} has no suggestions array")


def merge_suggestions(catalog_items, trend_items):
    """Catalog planned addons first, then trend items whose URL is not already present."""
    out = []
    seen = set()
    for item in catalog_items + trend_items:
        if "addon" not in item:
            raise ValueError("suggestion is missing addon")
        ref = addon_ref(item["addon"]) if "name" in item["addon"] else item["addon"]
        key = normalize_url(ref.get("url")) or (ref.get("name") or "").lower()
        if not key or key in seen:
            continue
        seen.add(key)
        if "id" not in item or "reason" not in item or "recommendation" not in item:
            # trends file might already be contract-shaped; if not, skip incomplete rows
            if "reason" not in item or "recommendation" not in item:
                continue
            item = dict(item)
            item.setdefault("id", stable_id("sg", key))
            item["addon"] = ref
        else:
            item = dict(item)
            item["addon"] = ref
            item.setdefault("id", stable_id("sg", key))
        out.append(item)
    return out


def batches(items, size=MAX_ITEMS):
    if not items:
        return [[]]
    return [items[i:i + size] for i in range(0, len(items), size)]


def write_batches(out_dir, fmt, generated_by, generated_at, item_key, items, extra):
    paths = []
    groups = batches(items)
    multi = len(groups) > 1
    for i, group in enumerate(groups, start=1):
        doc = {
            "format": fmt,
            "schema_version": 1,
            "generated_by": generated_by,
            "generated_at": generated_at,
        }
        doc.update(extra)
        doc[item_key] = group
        name = f"{fmt}-{i:02d}.json" if multi else f"{fmt}.json"
        path = os.path.join(out_dir, name)
        text = dump_json(path, doc)
        validate_or_raise(doc, text, path)
        schema_errors = validate_with_jsonschema(doc, fmt)
        if schema_errors:
            raise ValueError(f"JSON Schema validation failed in {path}:\n  " + "\n  ".join(schema_errors))
        paths.append(path)
    return paths


def generate(
    root=ROOT,
    out_dir=None,
    date=None,
    generated_at=None,
    catalog_path=None,
    collection_path=None,
    plan_path=None,
    trends_path=None,
    skipped=None,
):
    gfs.isdir(root, **_guard("--root"))  # always: a denied --root is refused even when nothing under it is read
    catalog_path = catalog_path or os.path.join(root, "contract", "v1", "seed", "feature-catalog.json")
    catalog = load_json(catalog_path, "--catalog")
    collection_path = newest_collection(root, collection_path, skipped)
    collection = load_json(collection_path, "--collection") if collection_path else {"addons": []}
    urls, names = installed_urls(collection)
    digest = sha256_file(collection_path) if collection_path else None
    plan = load_json(plan_path, "--plan") if plan_path else None
    plan_revision = None
    if plan:
        plan_revision = plan.get("plan_revision")
        if plan.get("format") and plan.get("format") != "feature-owner-map":
            raise ValueError(f"--plan must be a feature-owner-map file, got {plan.get('format')!r}")

    proposals = []
    skipped_uninstalled = []
    for feature in catalog.get("features") or []:
        owner = feature.get("owner") or {}
        if not addon_installed(owner, urls, names):
            skipped_uninstalled.append(feature["feature"])
            continue
        proposal = build_proposal(feature, plan)
        if proposal is None:
            continue
        proposals.append(proposal)

    catalog_suggestions = [
        catalog_suggestion_to_item(raw) for raw in catalog.get("suggestions") or []
    ]
    default_trends = trends_path
    if default_trends is None:
        candidate = os.path.join(root, "research", "addon-trends", "suggestions-latest.json")
        default_trends = candidate if gfs.isfile(candidate, **_guard("--trends")) else None
    trend_items = load_trends(default_trends)
    suggestions = merge_suggestions(catalog_suggestions, trend_items)

    stamp = utc_now(generated_at)
    day = date or chicago_date()
    out_dir = out_dir or os.path.join(root, "exchange", "outbox", day)
    gfs.makedirs(out_dir, exist_ok=True, **_guard("--out"))

    proposal_paths = write_batches(
        out_dir, "feature-plan-proposals", "waypoint", stamp, "proposals",
        proposals, {"based_on_plan_revision": plan_revision},
    )
    suggestion_paths = write_batches(
        out_dir, "waypoint-suggestions", "waypoint", stamp, "suggestions",
        suggestions, {"based_on_collection": digest},
    )

    manifest = {
        "generated_at": stamp,
        "collection": os.path.relpath(collection_path, root) if collection_path else None,
        "collection_sha256": digest,
        "plan": os.path.relpath(plan_path, root) if plan_path else None,
        "based_on_plan_revision": plan_revision,
        "proposal_count": len(proposals),
        "suggestion_count": len(suggestions),
        "skipped_uninstalled_features": skipped_uninstalled,
        "files": [os.path.relpath(p, root) for p in proposal_paths + suggestion_paths],
        "note": (
            "expect_before is null because no Addonwell plan export was available"
            if plan is None else
            "expect_before was taken from the supplied feature-owner-map"
        ),
    }
    dump_json(os.path.join(out_dir, "manifest.json"), manifest)
    return {
        "out_dir": out_dir,
        "proposal_paths": proposal_paths,
        "suggestion_paths": suggestion_paths,
        "proposal_count": len(proposals),
        "suggestion_count": len(suggestions),
        "skipped_uninstalled_features": skipped_uninstalled,
        "collection_path": collection_path,
        "manifest": manifest,
    }


@gfs.exits_2_on_denial("addonwell_export: FAILED")
def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("Usage:")[0].strip())
    p.add_argument("--root", default=ROOT, help="waypoint repo root")
    p.add_argument("--out", default=None, help="output directory (default exchange/outbox/<date>/)")
    p.add_argument("--date", default=None, help="outbox date folder, YYYY-MM-DD (America/Chicago)")
    p.add_argument("--generated-at", dest="generated_at", default=None, help="ISO-8601 UTC timestamp to freeze")
    p.add_argument("--catalog", default=None, help="feature catalog JSON")
    p.add_argument("--collection", default=None, help="addonwell-collection JSON (default: newest pc/addonwell-collection-*.json)")
    p.add_argument("--plan", default=None, help="feature-owner-map export from Addonwell")
    p.add_argument("--trends", default=None, help="waypoint-suggestions or suggestions-latest.json")
    args = p.parse_args(argv)
    skipped = []  # collection files the deny rule refused: one stderr line after the output
    result = generate(
        root=args.root,
        out_dir=args.out,
        date=args.date,
        generated_at=args.generated_at,
        catalog_path=args.catalog,
        collection_path=args.collection,
        plan_path=args.plan,
        trends_path=args.trends,
        skipped=skipped,
    )
    print(f"Wrote {result['proposal_count']} plan proposals and "
          f"{result['suggestion_count']} suggestions to {result['out_dir']}")
    for path in result["proposal_paths"] + result["suggestion_paths"]:
        print(" ", path)
    if result["skipped_uninstalled_features"]:
        print("Skipped features whose owner is not installed:",
              ", ".join(result["skipped_uninstalled_features"]))
    if result["manifest"].get("note"):
        print(result["manifest"]["note"])
    if skipped:
        sys.stdout.flush()
        print(json.dumps({"skipped": skipped}), file=sys.stderr, flush=True)  # the last stderr write
    return 0


if __name__ == "__main__":
    sys.exit(main())
