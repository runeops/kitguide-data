"""T-005: seed Nathan's new characters into waypoint.db `characters` (INSERT if missing, never UPDATE).

From WAYPOINT.md's roster (2026-11-23): Arcanet Galefang (High Order Skyborne
Hunter) and Arcanet Oathforge (Human Paladin), both Alliance, owner Nathan.
Not seeded: Tenacra Skyweaver (ignored) and Arcanet Veilwind (deleted; its
history row stays as it is). An existing row with the same name + surname +
region is left exactly as it is.
"""
from __future__ import annotations

# (name, surname, class, race, faction); region us, owner Nathan.
SEED = (
    ("Arcanet", "Galefang", "Hunter", "Skyborne", "Alliance"),
    ("Arcanet", "Oathforge", "Paladin", "Human", "Alliance"),
)
OWNER, REGION = "Nathan", "us"


def seed(con) -> list[str]:
    """Insert each SEED character that is missing. -> full names inserted. Caller commits."""
    added = []
    for name, surname, cls, race, faction in SEED:
        if con.execute("SELECT 1 FROM characters WHERE name=? AND surname=? AND region=?",
                       (name, surname, REGION)).fetchone():
            continue
        con.execute("INSERT INTO characters(name,surname,region,owner,class,race,faction) VALUES(?,?,?,?,?,?,?)",
                    (name, surname, REGION, OWNER, cls, race, faction))
        added.append(f"{name} {surname}")
    return added
