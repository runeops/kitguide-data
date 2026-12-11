"""Tailoring and Enchanting recipe sources from QuestieDB's Forever data, fetched at run time into a box-only cache, never
committed (private use only: all rights reserved). One pinned commit; QuestieDB's own exporter applies the Forever corrections
under its bundled Lua (hash pinned) with no network; rows are parsed here in pure Python. See docs/recipe-sources.md."""
from __future__ import annotations
import hashlib, json, os, re, subprocess, sys
from . import guarded_fs as gfs

PIN = "fd2269f554a8a27947ac252c1de539eca3b07946"  # QuestieDB main, 2026-12-10; moved only by a reviewed edit
LUA_SHA256 = "09ed2876c2a50bf92dcac38e6db97555f1ab3fef812bdc9b9b823a4c19e33ff2"  # its bundled linux-x64 Lua 5.1
URL, LUA, COMBINED = "https://github.com/Questie/QuestieDB.git", "tools/lua-binary/linux-x64/lua", "src/corrections/Forever/combined"
KINDS, PROF = ("Quest", "Npc", "Item", "Object"), {2: "Tailoring", 8: "Enchanting"}  # item class 9 (recipe) subClass
ISOLATE = ["unshare", "-rn", "--kill-child"]  # user + network namespace, loopback only; Lua never runs without it
ALLOW = ("PATH", "HOME", "TMPDIR", "LANG", "SYSTEMROOT")  # all a child sees, plus GIT_TERMINAL_PROMPT=0
VENDOR = ("npc_id", "npc", "level", "zone", "x", "y", "faction")
_TOK = re.compile(r"""\s*(?:(nil)|(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)|'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)"|(\{))""")
_KEY, _NEXT, _CLOSE = re.compile(r"\s*\[(\d+)\]\s*="), re.compile(r"\s*(?:,|(?=\s*\}))"), re.compile(r"\s*\}")

class QuestieError(Exception):
    """One fixed message, never a path or a name."""

def run(argv, cwd, env):
    """The real runner: argv list, no shell, the given env, 300 s. Box (Linux) only, refused elsewhere."""
    if sys.platform != "linux":
        raise OSError("the QuestieDB fetch and export run on the Linux box only")
    return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=300, check=True).stdout.strip()

def _path(dest, rel):
    return os.path.join(dest, *rel.split("/"))

def _complete(dest):
    return all(gfs.isfile(_path(dest, f"{COMBINED}/forever{k}DB.lua"), what="--cache") for k in KINDS)

def ensure_cache(root, runner=run):
    """<root>/<PIN>/ holding the four combined files. Complete: no runner call. Otherwise fetch the pin, check the commit
    and the Lua hash (a mismatch runs nothing more), then export once under ISOLATE; a failure there is final."""
    dest = os.path.join(root, PIN)
    if _complete(dest):
        return dest
    gfs.makedirs(dest, exist_ok=True, what="--cache")
    env = {k: os.environ[k] for k in ALLOW if k in os.environ} | {"GIT_TERMINAL_PROMPT": "0"}
    def step(argv, message):
        try:
            return runner(argv, dest, env)
        except (OSError, subprocess.SubprocessError):
            raise QuestieError(message) from None
    for argv in (["init", "-q", "."], ["fetch", "-q", "--depth", "1", URL, PIN], ["checkout", "-q", "FETCH_HEAD"]):
        step(["git", *argv], "QuestieDB fetch failed")
    if step(["git", "rev-parse", "HEAD"], "QuestieDB fetch failed") != PIN:
        raise QuestieError("QuestieDB commit does not match the pin")
    try:
        with gfs.open(_path(dest, LUA), "rb", what="--cache") as fh:
            digest = hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        digest = None
    if digest != LUA_SHA256:
        raise QuestieError("bundled Lua does not match the pinned hash")
    step([*ISOLATE, LUA, "tools/export-forever.lua", "--include-authored"], "isolated QuestieDB export failed")
    if not _complete(dest):
        raise QuestieError("isolated QuestieDB export failed")
    return dest

def _value(s, pos):
    """One Lua literal at pos: nil, number, string, or a table: a list, {n: value} when keyed with [n]=, and when both
    are mixed, {n: value} plus the positional entries as a list under 0 (never a zone id)."""
    if not (m := _TOK.match(s, pos)):
        raise ValueError
    k, v = m.lastindex, m.group(m.lastindex)
    if k < 5:
        return (None if k == 1 else (float(v) if set(v) & set(".eE") else int(v)) if k == 2 else re.sub(r"\\(.)", r"\1", v)), m.end()
    items, keyed, pos = [], {}, m.end()
    while not (close := _CLOSE.match(s, pos)):
        key = _KEY.match(s, pos)
        val, pos = _value(s, key.end() if key else pos)
        keyed.update({int(key[1]): val}) if key else items.append(val)
        if not (sep := _NEXT.match(s, pos)):
            raise ValueError
        pos = sep.end()
    return (({0: items} if items else {}) | keyed if keyed else items), close.end()

def parse_rows(text, kind):
    """`<kind>[12]={...}` lines to {12: [fields]}, each padded to 16 fields; other lines are ignored."""
    rows = {}
    for line in (ln.strip() for ln in text.splitlines()):
        if line.startswith(kind + "["):
            try:
                m = re.fullmatch(r"%s\[(\d+)\]=(\{.*)" % kind, line)
                row, end = _value(m[2], 0)
                if end != len(m[2]) or not isinstance(row, list):
                    raise ValueError
            except (TypeError, ValueError, RecursionError):
                raise QuestieError("a QuestieDB row did not parse") from None
            rows[int(m[1])] = row + [None] * (16 - len(row))
    return rows

def zone_names(text):
    """`NAME_WORDS = id,` lines of zones.lua to {id: "Name Words"}; callers show an unknown id as `area <id>`."""
    return {int(i): n.replace("_", " ").title() for n, i in re.findall(r"^\s*([A-Z][A-Z0-9_]*)\s*=\s*(\d+)", text, re.M)}

def _ids(value):
    return list(dict.fromkeys(v for v in value if isinstance(v, int))) if isinstance(value, list) else []

def _recipes(items):  # (item id, name, recipe name, profession) per Tailoring or Enchanting recipe item, and its row
    for iid, it in items.items():
        if it[11] == 9 and it[12] in PROF:
            name = it[0] if isinstance(it[0], str) else f"item {iid}"
            yield (iid, name, re.sub(r"^\w+: ", "", name), PROF[it[12]]), it

def recipe_vendors(items, npcs, zones):
    """One row per (recipe item, vendor NPC with a zone); x, y from the first spawn in the NPC's own zone, else null."""
    out = []
    for (iid, name, recipe, prof), it in _recipes(items):
        for nid in _ids(it[13]):
            if (n := npcs.get(nid)) and n[8]:
                first = ((n[6] if isinstance(n[6], dict) else {}).get(n[8]) or [None])[0]
                x, y = first[:2] if isinstance(first, list) and len(first) >= 2 else (None, None)
                out.append({"item_id": iid, "item": name, "recipe": recipe, "profession": prof, "npc_id": nid, "npc": n[0],
                            "level": [n[3] or 0, n[4] or 0], "zone": zones.get(n[8], f"area {n[8]}"), "x": x, "y": y, "faction": n[12]})
    return out

def build(items, npcs, zones):
    """The recipe-sources.json document: every recipe item with item_id and spell_id (field 16, null when none)."""
    vendors, recipes = {}, []
    for row in recipe_vendors(items, npcs, zones):
        vendors.setdefault(row["item_id"], []).append({k: row[k] for k in VENDOR})
    for (iid, name, recipe, prof), it in _recipes(items):
        spell = it[15] if type(it[15]) is int else None
        recipes.append({"item_id": iid, "spell_id": spell, "item": name, "recipe": recipe, "profession": prof,
                        "vendors": sorted(vendors.get(iid, []), key=lambda v: v["npc_id"])})
    recipes.sort(key=lambda r: (r["profession"], r["recipe"], r["item_id"]))
    # keyword form: test_bundle_char_fields bars a quoted recipes literal in waypoint/ (no MastercraftDB read here)
    return dict(format="questie-recipe-sources", schema_version=1, pin=PIN, recipes=recipes)

def load(dest):
    """build() from a complete cache folder, read through guarded_fs."""
    def read(rel):
        with gfs.open(_path(dest, rel), encoding="utf-8-sig", what="--cache") as fh:
            return fh.read()
    return build(parse_rows(read(f"{COMBINED}/foreverItemDB.lua"), "item"), parse_rows(read(f"{COMBINED}/foreverNpcDB.lua"), "npc"),
                 zone_names(read("src/corrections/enum/zones.lua")))

def dump(doc):
    return (json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
