"""D-022 core confirmation: read a KitguideExporter SavedVariables file and emit the hub core.confirmation section.

The file is read once with waypoint.lua_sv.read_capped and those bytes are parsed with lua_sv.parse_bytes (D-008).
Before the schema check the same bytes are walked by _StrictParser (lua_sv's own tokenizer, grammar and key rules) so
a nil value or a duplicate key, which lua_sv silently drops or overwrites, is refused instead of hiding a PII key.
KitguideExporterDB is then checked against contract/v1/kitguide-exporter-sv.schema.json (stdlib validator and
errors_for). Every core folder is classed
confirmed (listed, loaded), unloaded (listed, not loaded) or missing (not listed); result is "observed" only when
all are confirmed and the export is fresh, else "pending". Pure: `now` is a caller argument, no clock is read.
Any bad input is one CoreConfirmError whose message is a fixed text: never a path or a value from the file.
The per-folder lists are local detail and never go inside the section.
"""
from __future__ import annotations

import datetime
import os
import re

from . import lua_sv, schema_check

SCHEMA_NAME = "v1/kitguide-exporter-sv.schema.json"
DB_GLOBAL = "KitguideExporterDB"
DEFAULT_MAX_AGE_SECONDS = 7 * 24 * 3600
MAX_CORE = 500
MAX_LOADED_ADDONS = 5000
MAX_FOLDER_LEN = 128
MAX_REVISION = 9999

_MESSAGES = {
    "unreadable": "exporter file cannot be read",
    "parse_error": "exporter file is not valid SavedVariables data",
    "nil_value": "exporter file has a nil value",
    "duplicate_key": "exporter file repeats a key in one table or a global",
    "missing_db": "exporter file has no KitguideExporterDB",
    "extra_global": "exporter file has a global other than KitguideExporterDB",
    "schema": "KitguideExporterDB does not match the exporter schema",
    "duplicate_folder": "an addon folder is listed more than once",
    "bad_core": "core must be a list or tuple of 1-500 unique valid folder names",
    "bad_revision": "core_revision must be an integer from 1 to 9999",
    "bad_time": "now, max_age_seconds or exported_at is out of range",
}
_EPOCH = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)


class CoreConfirmError(ValueError):
    """Refused input; `reason` is one stable code from _MESSAGES."""

    def __init__(self, reason: str):
        super().__init__(f"{reason}: {_MESSAGES[reason]}")
        self.reason = reason


def _schema() -> dict:
    return schema_check.load_schema(SCHEMA_NAME)


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validated_db(db) -> dict:
    """KitguideExporterDB checked by the schema and the duplicate rule, rebuilt from its validated fields only."""
    addons = db.get("loaded_addons") if isinstance(db, dict) else None
    if isinstance(addons, list) and len(addons) > MAX_LOADED_ADDONS:
        raise CoreConfirmError("schema")
    schema = _schema()
    errors: list[str] = []
    schema_check._check(schema, schema, db, "$", errors)
    if errors or schema_check.errors_for(db, schema):
        raise CoreConfirmError("schema")
    folders = [a["folder"] for a in addons]
    if len(set(folders)) != len(folders):
        raise CoreConfirmError("duplicate_folder")
    return {
        "schema_version": int(db["schema_version"]),
        "exported_at": int(db["exported_at"]),
        "game_interface": int(db["game_interface"]),
        "loaded_addons": [{"folder": str(a["folder"]), "version": str(a["version"]), "loaded": a["loaded"] is True}
                          for a in addons],
    }


class _StrictParser(lua_sv._Parser):
    """Walks the tokens with lua_sv's own grammar and key normalization (["a"] == a, escapes decoded, [1] == [1.0] ==
    [0x1] == first positional entry, BoolKey keeps [true]/[false] apart from [1]/[0]) and refuses what lua_sv would
    silently drop or overwrite: any nil value and any key repeated in one table or one global assigned twice."""

    @staticmethod
    def _put(seen: set, key, value) -> None:
        if value is None:
            raise CoreConfirmError("nil_value")
        if key in seen:
            raise CoreConfirmError("duplicate_key")
        seen.add(key)

    def table(self, depth):
        self.expect("p", "{")
        seen, position = set(), 0
        while not (self.cur[0] == "p" and self.cur[1] == "}"):
            if self.cur[0] == "p" and self.cur[1] == "[":
                self.advance()
                key = self.value(depth)
                if key is None or isinstance(key, (dict, list)):
                    raise lua_sv.SavedVariablesError("bad table key")
                self.expect("p", "]")
                self.expect("p", "=")
                self._put(seen, lua_sv.BoolKey(key) if isinstance(key, bool) else key, self.value(depth))
            elif self.cur[0] == "name" and self.cur[1] not in ("true", "false", "nil"):
                key = self.advance()[1]
                self.expect("p", "=")
                self._put(seen, key, self.value(depth))
            else:
                position += 1
                self._put(seen, position, self.value(depth))
            if self.cur[0] == "p" and self.cur[1] in (",", ";"):
                self.advance()
            elif not (self.cur[0] == "p" and self.cur[1] == "}"):
                raise lua_sv.SavedVariablesError("expected ',' or '}'")
        self.expect("p", "}")
        return {}  # the evaluated document comes only from lua_sv.parse_bytes; this walk only refuses

    def document(self):
        seen: set = set()
        while self.cur[0] != "eof":
            name = self.expect("name")[1]
            self.expect("p", "=")
            self._put(seen, name, self.value(0))
            if self.cur[0] == "p" and self.cur[1] == ";":
                self.advance()
        return {}


def read_export(path) -> dict:
    """Read one KitguideExporter.lua through lua_sv and return the validated KitguideExporterDB as a fresh dict."""
    try:
        path = os.fspath(path)
    except TypeError:
        raise CoreConfirmError("unreadable") from None
    if not isinstance(path, str) or os.path.basename(path).lower() in lua_sv.FORBIDDEN_NAMES:
        raise CoreConfirmError("unreadable")  # bytes paths and credential/config names are refused, never opened
    try:
        raw = lua_sv.read_capped(path)  # one read: the strict walk and the parse see exactly these bytes
        doc = lua_sv.parse_bytes(raw, DB_GLOBAL)
    except lua_sv.SavedVariablesDenied:
        raise CoreConfirmError("unreadable") from None
    except lua_sv.SavedVariablesError as exc:  # an OSError cause is a read failure; anything else is the content
        raise CoreConfirmError("unreadable" if isinstance(exc.__cause__, OSError) else "parse_error") from None
    except (OSError, ValueError):  # e.g. a NUL in the path
        raise CoreConfirmError("unreadable") from None
    try:  # bytes already decode and parse; this walk raises CoreConfirmError nil_value / duplicate_key
        _StrictParser(raw.decode("utf-8").lstrip("\ufeff")).document()
    except lua_sv.SavedVariablesError:
        raise CoreConfirmError("parse_error") from None
    if not isinstance(doc, dict) or DB_GLOBAL not in doc:
        raise CoreConfirmError("missing_db")
    if len(doc) != 1:
        raise CoreConfirmError("extra_global")
    return _validated_db(doc[DB_GLOBAL])


def _validated_core(core) -> list[str]:
    if not isinstance(core, (list, tuple)) or not 1 <= len(core) <= MAX_CORE:
        raise CoreConfirmError("bad_core")
    pattern = _schema()["$defs"]["addon"]["properties"]["folder"]["pattern"]
    names = []
    for name in core:
        if type(name) is not str or not 1 <= len(name) <= MAX_FOLDER_LEN or not re.fullmatch(pattern, name):
            raise CoreConfirmError("bad_core")
        names.append(name)
    if len(set(names)) != len(names):
        raise CoreConfirmError("bad_core")
    return names


def _utc(epoch: int) -> str:
    try:
        stamp = _EPOCH + datetime.timedelta(seconds=epoch)
    except (OverflowError, ValueError):
        raise CoreConfirmError("bad_time") from None
    return stamp.strftime("%Y-%m-%dT%H:%M:%SZ")


def evaluate(export, core, *, core_revision=1, now, max_age_seconds=DEFAULT_MAX_AGE_SECONDS) -> dict:
    """Classify `core` against a read_export() result (re-validated) and build the core.confirmation section."""
    if not _is_int(core_revision) or not 1 <= core_revision <= MAX_REVISION:
        raise CoreConfirmError("bad_revision")
    if not _is_int(now) or now < 1 or not _is_int(max_age_seconds) or max_age_seconds < 0:
        raise CoreConfirmError("bad_time")
    db = _validated_db(export)
    names = _validated_core(core)
    observed_at = _utc(db["exported_at"])
    loaded = {a["folder"]: a["loaded"] for a in db["loaded_addons"]}
    confirmed = sorted(n for n in names if loaded.get(n) is True)
    unloaded = sorted(n for n in names if loaded.get(n) is False)
    missing = sorted(n for n in names if n not in loaded)
    age = now - db["exported_at"]
    fresh = 0 <= age <= max_age_seconds
    section = {
        "kind": "core.confirmation",
        "section_version": 1,
        "consent_group": "core.confirmation",
        "observed_at": observed_at,
        "source": "saved_variables",
        "confidence": "verified",
        "core_revision": int(core_revision),
        "result": "observed" if fresh and not unloaded and not missing else "pending",
    }
    return {"section": section, "confirmed": confirmed, "unloaded": unloaded, "missing": missing}


def confirm_file(path, core, *, core_revision=1, now, max_age_seconds=DEFAULT_MAX_AGE_SECONDS) -> dict:
    """evaluate(read_export(path), ...)."""
    return evaluate(read_export(path), core, core_revision=core_revision, now=now, max_age_seconds=max_age_seconds)
