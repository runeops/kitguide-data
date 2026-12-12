"""T-005: the owner's roster in waypoint.db `characters` (INSERT if missing, never UPDATE).

The roster is config/tracked_characters.json (the same list the PC snapshot
uses; override with a path), so there is no second hard-coded list here. A
roster character with no `characters` row (matched case-insensitively on name
+ surname, region us) is inserted with owner the owner. Its class / race / faction come, field by field,
from `details` when the caller has a value (the import passes the snapshot's),
else from `defaults` (the optional class / race / faction in the config, read
by load_details), else NULL. Config only fills a new row's NULLs: an existing
row is left exactly as it is (there is no UPDATE here; a NULL on an existing
row stays NULL, and an API-written value is never overwritten). Characters not in the
roster (deleted Veilwind, ignored Tenacra Skyweaver) are never inserted.
"""
from __future__ import annotations

from . import tracked_items

REGION = "us"


def load(path: str | None = None) -> tuple:
    """((name, surname), ...) from config/tracked_characters.json or path. Raises tracked_items.TrackedConfigError."""
    return tracked_items.load_characters(path)


FIELDS = ("class", "race", "faction")


def load_details(path: str | None = None) -> dict:
    """{(name.lower(), surname.lower()): {class, race, faction}} from the config's optional fields (only those present).
    Same file, schema and path rules as load(). Raises tracked_items.TrackedConfigError."""
    _, doc = tracked_items._load_json(path, tracked_items.CHARACTERS_DEFAULT_PATH, tracked_items.CHARACTERS_BUNDLED_NAME,
                                      tracked_items.CHARACTERS_SCHEMA, "tracked characters")
    out = {}
    for c in doc["characters"]:
        vals = {k: c[k] for k in FIELDS if k in c}
        if vals:
            out[(c["name"].lower(), c["surname"].lower())] = vals
    return out


def find(con, name: str, surname: str):
    """-> (id, owner) of the us row with this name + surname (case-insensitive), or None."""
    return con.execute("SELECT id, owner FROM characters WHERE lower(name)=lower(?) AND lower(surname)=lower(?) "
                       "AND region=? ORDER BY id LIMIT 1", (name, surname, REGION)).fetchone()


def seed(con, roster, details: dict | None = None, defaults: dict | None = None, owner: str | None = None,
         roster_path: str | None = None) -> list[str]:
    """Insert each roster character that is missing. details / defaults: {(name.lower(), surname.lower()):
    {class, race, faction}}; a non-NULL details value wins over defaults. -> full names inserted.
    Caller owns the transaction. owner: the roster config's owner value, never a name in code; when omitted it is read
    from roster_path (the roster file the caller loaded the characters from; default roster if None) and a missing owner is an error."""
    owner = owner or tracked_items.load_owner(roster_path)
    added = []
    for name, surname in roster:
        if find(con, name, surname):
            continue
        key = (name.lower(), surname.lower())
        got, fill = (details or {}).get(key) or {}, (defaults or {}).get(key) or {}
        vals = [got.get(k) if got.get(k) is not None else fill.get(k) for k in FIELDS]
        con.execute("INSERT INTO characters(name,surname,region,owner,class,race,faction) VALUES(?,?,?,?,?,?,?)",
                    (name, surname, REGION, owner, *vals))
        added.append(f"{name} {surname}")
    return added
