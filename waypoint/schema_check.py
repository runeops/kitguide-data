"""Validate a document against a contract JSON Schema (name relative to contract/, e.g. "v2/daily-snapshot.schema.json").

Uses the ``jsonschema`` package when it is installed (same pattern as
scripts/addonwell_export.validate_with_jsonschema). The box has no
jsonschema, so a small stdlib validator covers the keywords Waypoint's
schemas use: $ref (local), type, const, enum, required, properties,
additionalProperties, items, minimum, maximum, pattern, minLength,
maxLength, oneOf. An unsupported keyword is an error, never silently skipped.
"""
from __future__ import annotations

import json
import os
import re

from .path_deny import CredentialPathDenied, bundled_data, check_path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONTRACT_DIR = os.path.join(ROOT, "contract")
# The daily snapshot format: (format, schema_version, schema). Bump the version on any change after merge.
DAILY_FORMAT, DAILY_VERSION, DAILY_SCHEMA = "waypoint-daily-snapshot", 4, "v4/daily-snapshot.schema.json"

_SUPPORTED = {
    "$schema", "$id", "$ref", "$defs", "title", "description", "type", "const", "enum",
    "required", "properties", "additionalProperties", "items", "minimum", "maximum",
    "pattern", "minLength", "maxLength", "oneOf",
}
_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}


class SchemaError(ValueError):
    """The document does not match its schema."""


class SchemaPathDenied(SchemaError, CredentialPathDenied):
    """path_deny refused a schema path (code CREDENTIAL_PATH_DENIED): a SchemaError too (exit 2 everywhere)."""


def load_schema(name: str) -> dict:
    path = os.path.join(CONTRACT_DIR, name)
    check_path(path, what="schema", error=SchemaPathDenied)  # given and resolved, before the isfile / open
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    # PC bundle (a zip): the schema ships inside the package (that path is checked too).
    data = bundled_data(__package__ or "waypoint", __file__, os.path.basename(name), what="schema",
                        error=SchemaPathDenied)
    if data is None:
        raise SchemaError(f"schema {name} not found")
    return json.loads(data.decode("utf-8"))


def _resolve(root, ref):
    if not ref.startswith("#/"):
        raise SchemaError(f"only local $ref supported, got {ref}")
    node = root
    for part in ref[2:].split("/"):
        node = node[part]
    return node


def _check(root, schema, value, path, errors):
    unknown = set(schema) - _SUPPORTED
    if unknown:
        raise SchemaError(f"{path}: schema keyword(s) not supported by the stdlib validator: {sorted(unknown)}")
    if "$ref" in schema:
        _check(root, _resolve(root, schema["$ref"]), value, path, errors)
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_TYPES[t](value) for t in types):
            errors.append(f"{path}: expected {'/'.join(types)}, got {type(value).__name__}")
            return
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: must be {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in {schema['enum']}")
    if "oneOf" in schema:
        hits = 0
        for sub in schema["oneOf"]:
            sub_errors = []
            _check(root, sub, value, path, sub_errors)
            hits += not sub_errors
        if hits != 1:
            errors.append(f"{path}: matches {hits} of oneOf (needs exactly 1)")
    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: {value!r} does not match {schema['pattern']}")
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"{path}: longer than {schema['maxLength']}")
    if _TYPES["number"](value):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: {value} < minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: {value} > maximum {schema['maximum']}")
    if isinstance(value, dict):
        for key in schema.get("required", ()):
            if key not in value:
                errors.append(f"{path}: missing required {key!r}")
        props = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for key, sub in value.items():
            if key in props:
                _check(root, props[key], sub, f"{path}/{key}", errors)
            elif extra is False:
                errors.append(f"{path}: unexpected property {key!r}")
            elif isinstance(extra, dict):
                _check(root, extra, sub, f"{path}/{key}", errors)
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            _check(root, schema["items"], item, f"{path}/{i}", errors)


def errors_for(doc, schema: dict) -> list[str]:
    try:
        from jsonschema import Draft202012Validator  # type: ignore
    except ImportError:
        errors: list[str] = []
        _check(schema, schema, doc, "$", errors)
        return errors
    return [f"{'/'.join(str(p) for p in e.absolute_path) or '$'}: {e.message}"
            for e in Draft202012Validator(schema).iter_errors(doc)]


def validate_or_raise(doc, schema_name: str) -> None:
    errors = errors_for(doc, load_schema(schema_name))
    if errors:
        raise SchemaError(f"{schema_name} validation failed:\n  " + "\n  ".join(errors[:50]))
