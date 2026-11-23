"""T-005: Nathan's roster in waypoint.db `characters` (INSERT if missing, never UPDATE).

The roster is config/tracked_characters.json (the same list the PC snapshot
uses; override with a path), so there is no second hard-coded list here. A
roster character with no `characters` row (matched case-insensitively on name
+ surname, region us) is inserted with owner Nathan; class / race / faction
come from `details` when the caller has them (the import passes the
snapshot's values) and are NULL otherwise (the Blizzard pull fills class on its
first 200). An existing row is left exactly as it is. Characters not in the
roster (deleted Veilwind, ignored Tenacra Skyweaver) are never inserted.
"""
from __future__ import annotations

from . import tracked_items

OWNER, REGION = "Nathan", "us"


def load(path: str | None = None) -> tuple:
    """((name, surname), ...) from config/tracked_characters.json or path. Raises tracked_items.TrackedConfigError."""
    return tracked_items.load_characters(path)


def find(con, name: str, surname: str):
    """-> (id, owner) of the us row with this name + surname (case-insensitive), or None."""
    return con.execute("SELECT id, owner FROM characters WHERE lower(name)=lower(?) AND lower(surname)=lower(?) "
                       "AND region=? ORDER BY id LIMIT 1", (name, surname, REGION)).fetchone()


def seed(con, roster, details: dict | None = None) -> list[str]:
    """Insert each roster character that is missing. details: {(name.lower(), surname.lower()): {class, race, faction}}.
    -> full names inserted. Caller owns the transaction."""
    added = []
    for name, surname in roster:
        if find(con, name, surname):
            continue
        d = (details or {}).get((name.lower(), surname.lower())) or {}
        con.execute("INSERT INTO characters(name,surname,region,owner,class,race,faction) VALUES(?,?,?,?,?,?,?)",
                    (name, surname, REGION, OWNER, d.get("class"), d.get("race"), d.get("faction")))
        added.append(f"{name} {surname}")
    return added
