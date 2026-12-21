"""One-shot SavedVariables snapshot import (23 Nov 2026). Not a general tool.

Kept for the record of what was imported. It refuses to run twice: if rows with
this taken_at/source already exist, it exits without writing.
WAYPOINT_DB overrides the database path (used for testing on a copy).
"""
import os, json, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from waypoint import guarded_fs, tracked_items  # noqa: E402

taken_at = "2026-11-23 03:09:00"
source = "savedvariables"

DB_PATH = os.environ.get("WAYPOINT_DB", os.path.join(ROOT, "waypoint.db"))
try:
    con = guarded_fs.sqlite_connect(DB_PATH, what="WAYPOINT_DB")
except guarded_fs.CredentialPathDenied as exc:
    print(f"write_snapshots: {guarded_fs.refusal(exc)}", file=sys.stderr)
    sys.exit(2)
cur = con.cursor()

OWNER = tracked_items.load_owner()  # roster config: CLI/local file, else the placeholder (one WAYPOINT WARNING on the PC)

if cur.execute("SELECT COUNT(*) FROM snapshots WHERE taken_at=? AND source=?", (taken_at, source)).fetchone()[0]:
    sys.exit(f"already imported ({source} @ {taken_at}); refusing to write duplicate rows")

cur.execute("SELECT id FROM characters WHERE name=? AND surname=? AND region=?", ("Arbrook", "Quillmere", "us"))
row = cur.fetchone()
if row:
    print("Quillmere already exists", row[0])
else:
    cur.execute(
        "INSERT INTO characters(name,surname,region,owner,class,race,faction,nickname,first_seen) VALUES (?,?,?,?,?,?,?,?,?)",
        ("Arbrook", "Quillmere", "us", OWNER, "Rogue", "Skyborne", "Alliance", "Veil", taken_at),
    )
    print("inserted Quillmere id", cur.lastrowid)

ids = {r[1]: r[0] for r in cur.execute("SELECT id, surname FROM characters WHERE name='Arbrook'")}
print("character ids", ids)


def ins(surname, level, gold, profs, extra):
    cur.execute(
        """INSERT INTO snapshots(character_id,taken_at,source,level,ilvl,gold_copper,gear_json,talents_json,professions_json,is_summary,extra_json)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (
            ids[surname],
            taken_at,
            source,
            level,
            None,
            gold,
            None,
            None,
            json.dumps(profs, ensure_ascii=False) if profs is not None else None,
            0,
            json.dumps(extra, ensure_ascii=False),
        ),
    )
    print("snapshot", surname, "id", cur.lastrowid)


rosandale_profs = {
    "primaries": [
        {"name": "Leatherworking", "id": 165, "skill": 197, "max": 225},
        {"name": "Skinning", "id": 393, "skill": 286, "max": 300},
    ],
    "secondaries": [
        {"name": "Cooking", "id": 185, "skill": 300, "max": 300},
        {"name": "Fishing", "id": 356, "skill": 251, "max": 300},
        {"name": "First Aid", "id": 129, "skill": 225, "max": 225},
    ],
    "source": "Mastercraft+Polestar",
    "recipes": {
        "Leatherworking": {
            "scanned_at": "2026-11-22 07:17 PM CT",
            "listed": 593,
            "learned": 39,
            "skillups_learned": [
                {"name": "Turtle Scale Gloves", "diff": "optimal", "category": "Mail Gauntlets"},
                {"name": "Guardian Leather Bracers", "diff": "medium", "category": "Leather Bracers"},
                {"name": "Swift Boots", "diff": "medium", "category": "Leather Boots"},
                {"name": "Guardian Cloak", "diff": "easy", "category": "Cloaks"},
                {"name": "Shadowskin Gloves", "diff": "easy", "category": "Leather Gauntlets"},
            ],
            "unlearned_notable": [
                "other Turtle Scale pieces (helm/chest/bracers/legs)",
                "all Tough/Heavy/Charged/Supple Scorpid patterns",
                "Nightscape set",
                "Thick Armor Kit (would be medium)",
                "Cured Thick Hide",
                "Tanning Rack recipe (item is in the bank)",
            ],
        },
        "Cooking": {
            "scanned_at": "2026-11-22 07:03 PM CT",
            "listed": 132,
            "learned": 47,
            "note": "Cooking is already 300/300.",
        },
        "First Aid": {"listed": 32, "learned": 16, "capped_at": 225},
    },
}

ins(
    "Rosandale",
    47,
    268426,
    rosandale_profs,
    {
        "guid": "Player-0000-000000A1",
        "last_seen": "2026-11-22 08:45 PM CT",
        "zone": "Stranglethorn Vale",
        "bind": "Farholde Keep",
        "guide": {"id": "forever/alliance/40-50/01b-riverglades", "title": "Riverglades", "step": 65, "count": 112},
        "xp": 17898,
        "xp_max": 129100,
        "resting": True,
        "rested_xp": 2454,
        "played_seconds": 688707,
        "played": "191h 18m",
        "guild": "the guild",
        "spec_hints": {
            "ellesmere_lastSpec": 1489,
            "forever_leveling_bis": "restoration",
            "gearquest_preview": "elemental",
        },
        "bags_free": "29/68",
        "scans": {
            "bags": "2026-11-22 08:40 PM CT",
            "bank": "2026-11-22 07:09 PM CT",
            "mail": "2026-11-22 07:02 PM CT (empty)",
            "recipes": "profession windows opened this session",
        },
        "inventory_notable": {
            "bags": {
                "Pristine Crawler Leg": 12,
                "Thick Leather": 7,
                "Heavy Leather": 1,
                "Iron Bar": 12,
                "Shiny Fish Scales": 23,
                "Fish Oil": 18,
                "Filet of Redgill": 11,
                "Bright Baubles": 18,
                "Camp Tent": 20,
                "Basic Campfire Kit": 18,
                "Fishing Rack": 5,
                "Ankh": 5,
                "Moonberry Juice": 23,
            },
            "bank": {
                "Heavy Leather": 161,
                "Thick Leather": 66,
                "Heavy Hide": 28,
                "Light Hide": 25,
                "Medium Hide": 22,
                "Thick Hide": 7,
                "Turtle Scale": 7,
                "Pristine Hide": 31,
                "Pristine Leather": 4,
                "Mageweave Cloth": 41,
                "Bolt of Mageweave": 5,
                "Zesty Clam Meat": 38,
                "Raptor Hide": 10,
                "Heavy Armor Kit": 8,
                "Elemental Water": 5,
                "Black Pearl": 3,
                "Tanning Rack": 1,
                "Waylaid Crate: Earthly Expert Herbs": 4,
                "Waylaid Crate: Expert Ore": 4,
                "Waylaid Crate: Flowering Expert Herbs": 1,
                "Sealed Expert Crate": 3,
            },
            "mail": {},
            "combined_mats": {
                "Heavy Leather": 162,
                "Thick Leather": 73,
                "Turtle Scale": 7,
                "Pristine Hide": 31,
                "Pristine Leather": 4,
                "Mageweave Cloth": 41,
            },
        },
        "gold_history_copper": {
            "2026-11-09": 13076,
            "2026-11-10": 35468,
            "2026-11-11": 52152,
            "2026-11-12": 102245,
            "2026-11-13": 164128,
            "2026-11-14": 29434,
            "2026-11-15": 133551,
            "2026-11-16": 246332,
            "2026-11-17": 401276,
            "2026-11-18": 688221,
            "2026-11-19": 794260,
            "2026-11-20": 871043,
            "2026-11-21": 914737,
            "2026-11-22": 268426,
        },
        "gold_note": "Peaked at 91g 47s 37c on 2026-11-21; down to 26g 84s 26c after the Nov 22 session (~64g 63s spent or moved). Mail is currently empty.",
        "reputations_highlights": {
            "Gadgetzan": "2951/3000 Neutral (49 to Friendly)",
            "Booty Bay": "4318 Friendly",
            "Ratchet": "3126 Friendly",
            "Powderfuse": "3099 Friendly",
            "Ironforge": "17577 Honored",
            "Stormwind": "14856 Honored",
            "Gnomeregan Exiles": "12872 Honored",
            "Darnassus": "11918 Honored",
            "Bloodsail Buccaneers": "-20450",
        },
        "cooldowns": {},
        "legacy": None,
        "data_sources": [
            "Polestar alts",
            "EllesmereUIDB gold ledger",
            "Mastercraft chars/inv/recipes/history",
            "Syndicator",
            "Posty Forever",
        ],
    },
)

soul_profs = {
    "primaries": [{"name": "Herbalism", "id": 182, "skill": 14, "max": 75}],
    "secondaries": [
        {"name": "Cooking", "id": 185, "skill": 4, "max": 75},
        {"name": "First Aid", "id": 129, "skill": 1, "max": 75},
    ],
    "source": "Mastercraft+Polestar",
    "recipes": {
        "Cooking": {
            "scanned_at": "2026-11-22 11:40 PM CT",
            "listed": 132,
            "learned": 4,
            "learned_names": ["Basic Campfire", "Charred Wolf Meat", "Herb Baked Egg", "Roasted Boar Meat"],
        },
        "First Aid": {"learned": ["Linen Bandage"]},
    },
}
ins(
    "Selorbrook",
    9,
    1165,
    soul_profs,
    {
        "guid": "Player-0000-000000A2",
        "last_seen": "2026-11-22 11:42 PM CT",
        "zone": "Dun Morogh",
        "bind": "Thunderbrew Distillery",
        "guide": {"id": "forever/alliance/gnome/01-dun-morogh", "title": "Dun Morogh", "step": 42, "count": 94},
        "xp": 393,
        "xp_max": 6500,
        "resting": True,
        "rested_xp": 0,
        "played_seconds": 6229,
        "played": "1h 43m",
        "character_list_order": 1,
        "spells_include": ["Find Herbs", "Cooking", "First Aid"],
        "bags_free": "17/40",
        "scans": {"bags": "2026-11-22 11:41 PM CT", "mail": "2026-11-22 10:04 PM CT (empty)"},
        "inventory_notable": {
            "bags": {
                "Linen Cloth": 20,
                "Silverleaf": 17,
                "Peacebloom": 10,
                "Tough Jerky": 17,
                "Beer Basted Boar Ribs": 5,
                "Recipe: Beer Basted Boar Ribs": 1,
                "Commonplace Herb Seeds": 1,
            },
            "bank": {},
            "mail": {},
        },
        "cooldowns": {},
        "legacy": None,
        "ellesmere_level_stale": 1,
        "data_sources": ["Polestar alts", "EllesmereUIDB", "Mastercraft chars/inv/recipes", "Syndicator"],
    },
)

root_profs = {
    "primaries": [],
    "secondaries": [],
    "source": "Mastercraft",
    "note": "No professions recorded. Level-1 character, about 5 seconds played.",
}
ins(
    "Rosanbrook",
    1,
    0,
    root_profs,
    {
        "guid": "Player-0000-000000A3",
        "last_seen": "2026-11-08 09:47 PM CT",
        "zone": "Teldrassil",
        "bind": "Shadowglen",
        "guide": {"id": "forever/alliance/nightelf/01-teldrassil", "title": "Teldrassil", "step": 1, "count": 61},
        "xp": 0,
        "xp_max": 400,
        "rested_xp": 0,
        "played_seconds": 5,
        "played": "5s",
        "bags_free": "13/16",
        "inventory_notable": {
            "bags": {"Shiny Red Apple": 4, "Refreshing Spring Water": 2, "Hearthstone": 1},
            "bank": {},
            "mail": {
                "Silk Cloth": 429,
                "Linen Cloth": 212,
                "Wool Cloth": 40,
                "Raw Bristle Whisker Catfish": 48,
                "Stranglekelp": 12,
                "Lightning Eel": 9,
                "Oily Blackmouth": 6,
                "White Leather Bag": 2,
                "Red Leather Bag": 1,
            },
        },
        "mail_note": "Large material stash in Rosanbrook's mailbox, likely mailed from Rosandale for storage or a future profession.",
        "cooldowns": {},
        "legacy": None,
        "data_sources": ["Polestar alts", "EllesmereUIDB", "Mastercraft chars/inv", "Syndicator", "Posty Forever"],
    },
)

veil_profs = {"primaries": [], "secondaries": [], "source": "Mastercraft", "note": "No professions recorded."}
ins(
    "Quillmere",
    3,
    40,
    veil_profs,
    {
        "guid": "Player-0000-000000A4",
        "last_seen": "2026-11-08 11:07 PM CT",
        "zone": "Zephras Isle",
        "bind": "Thendal Village",
        "race_detail": "High Order Skyborne",
        "guide": {"id": "forever/alliance/skyborne/01-zephras-isle", "title": "Zephras Isle", "step": 3, "count": 76},
        "xp": 0,
        "xp_max": 1400,
        "rested_xp": 0,
        "played_seconds": 359,
        "played": "6m",
        "bags_free": "3/16",
        "inventory_notable": {
            "bags": {
                "Broken Fang": 7,
                "Stringy Wolf Meat": 6,
                "Ruined Pelt": 4,
                "Chipped Claw": 4,
                "Chipped Cirrusfly Stinger": 4,
                "Torn Insect Wing": 4,
                "Vuldren Hide Bracers": 1,
            },
            "bank": {},
            "mail": {},
        },
        "cooldowns": {},
        "legacy": None,
        "data_sources": ["Polestar alts", "EllesmereUIDB", "Mastercraft chars/inv", "Syndicator", "Posty Forever"],
        "note": "New to Waypoint. Alliance Skyborne Rogue, not previously mentioned.",
    },
)

con.commit()
print("committed")
for r in cur.execute(
    "SELECT s.id,c.surname,s.taken_at,s.source,s.level,s.gold_copper FROM snapshots s JOIN characters c ON c.id=s.character_id ORDER BY s.id"
):
    print(r)
con.close()
