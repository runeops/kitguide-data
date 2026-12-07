"""Which daily-snapshot versions the box READS (history diff, import, leather report).

v6 (schema_check.DAILY_VERSION) is the only version written, and --pc-json
reads v6 only; v5 and v4 days are read as history too. The days before T-007 (snapshots/2026-11-23 .. 2026-12-01 on
the box) are v3 and are read as history, validated against
contract/v3/daily-snapshot.schema.json, and never rewritten. v1 and v2 are
refused. Box-only: no bundled (PC zip) module imports this.
"""
from __future__ import annotations

from .schema_check import DAILY_FORMAT, DAILY_SCHEMA, DAILY_VERSION

READ_SCHEMAS = {DAILY_VERSION: DAILY_SCHEMA, 5: "v5/daily-snapshot.schema.json", 4: "v4/daily-snapshot.schema.json", 3: "v3/daily-snapshot.schema.json"}


def read_schema(doc) -> str | None:
    """-> the schema name for a daily-snapshot doc whose schema_version this build reads, else None."""
    if not isinstance(doc, dict) or doc.get("format") != DAILY_FORMAT:
        return None
    version = doc.get("schema_version")
    if isinstance(version, bool) or not isinstance(version, int):
        return None
    return READ_SCHEMAS.get(version)
