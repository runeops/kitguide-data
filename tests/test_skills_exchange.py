"""KGD-profession-history-exchange-v1: skills/v1 (contract/v1/profession-skills.schema.json). Reader first, then
the builder (raw Mastercraft.lua + tracked roster -> skills/v1), then the outbox export. Synthetic names only."""
import copy, json, os, shutil, subprocess, sys, tempfile, unittest, unittest.mock
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, ROOT]

from waypoint import cooldowns_exchange as cx, lua_sv, schema_check, tracked_items  # noqa: E402
from waypoint.sv_characters import ct_time  # noqa: E402
import test_no_guild_name as names  # noqa: E402
try:
    from waypoint import skills_exchange as sx  # noqa: E402
except ImportError:  # tests first: absent at the base commit
    sx = None

FIX = os.path.join(HERE, "fixtures", "skills")
LUA, ROSTER_PATH = os.path.join(FIX, "SavedVariables", "Mastercraft.lua"), os.path.join(FIX, "tracked_characters.json")
SCHEMA, SCHEMA_SRC = "v1/profession-skills.schema.json", "contract/v1/profession-skills.schema.json"
EXAMPLE_SRC = "contract/v1/examples/profession-skills.json"
SCRIPT, STAMP = os.path.join(ROOT, "scripts", "skills_export.py"), "2026-12-07T15:00:00Z"
ROSTER = (("Skilla", "Weave"), ("Skilla", "Hide"), ("Skilla", "Ghost"))
GUID, WEAVE, GUILD, HIDDEN = "Player-0000-0000D101", "Player-0000-0000D102", "Testers", "Zyxquorn"  # HIDDEN: no print
MANY = [(date(2020, 1, 1) + timedelta(days=i)).isoformat() for i in range(401)]  # one past MAX_DAYS
NOT_A_FLOAT, BIG = ({}, {"jsonschema": None}), 16 ** 4000  # jsonschema, then the stdlib; BIG: never in a label


def load(path):
    with open(path, "rb") as fh:
        return fh.read()


def parsed():
    return lua_sv.parse_bytes(load(LUA), "Mastercraft.lua")


def char(surname="Hide", **fields):
    return {"name": "Skilla", "surname": surname, "guild": GUILD, "level": 40} | fields


def saved(chars, history=None):  # a parsed Mastercraft.lua, built in Python
    return {"MastercraftDB": {"chars": chars, "history": history or {}}}


def prof(name, skill=10, top=75, icon=1):
    return {"name": name, "skill": skill, "max": top, "icon": icon}


def day(when, gold=None, skills=None):
    return {"date": when, "gold_copper": gold, "skills": skills}


def sk(name, first, last):
    return {"name": name, "skill_first": first, "skill_last": last}


def person(**change):
    return {"display_name": "Skilla Hide", "updated": 1796600000, "updated_ct": ct_time(1796600000),
            "professions": [prof("Alchemy"), prof("Herbalism")],
            "history": [day("2026-12-04", 5), day("2026-12-05", None, [sk("Alchemy", 1, 2), sk("Herbalism", 3, 3)])]
            } | change


def document(*people, **change):
    return {"format": "profession-skills", "schema_version": 1, "generated_by": "waypoint", "generated_at": STAMP,
            "characters": list(people) if people else [person()]} | change


class Case(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(sx, "waypoint.skills_exchange is missing")  # tests first: fails at the base


class Reader(Case):
    def test_example_validates_and_reads_in_roster_order(self):
        raw = load(os.path.join(ROOT, EXAMPLE_SRC))
        self.assertEqual(schema_check.errors_for(json.loads(raw), schema_check.load_schema(SCHEMA)), [])
        self.assertEqual([r["display_name"] for r in sx.read(raw)], ["Skilla Weave", "Skilla Hide", "Skilla Ghost"])
        self.assertEqual((sx.read(document()), sx.read(document(characters=[]))), ([person()], []))

    def test_bad_documents_are_refused(self):
        alchemy, d4, d5 = prof("Alchemy"), day("2026-12-04", 5), day("2026-12-05", 6)
        bad = {"unsorted professions": {"professions": [prof("Herbalism"), alchemy]},
               "duplicate profession": {"professions": [alchemy, alchemy]}, "empty professions": {"professions": []},
               "zero professions": {"professions": 0}, "skill past 65535": {"professions": [prof("A", 65536)]},
               "negative skill": {"professions": [prof("A", -1)]}, "float skill": {"professions": [prof("A", 10.0)]},
               "bool skill": {"professions": [prof("A", True)]}, "float icon": {"professions": [prof("A", icon=1.0)]},
               "icon past 2**53": {"professions": [prof("A", icon=2 ** 53)]},
               "profession missing max": {"professions": [{"name": "A", "skill": 1, "icon": 1}]},
               "newline name": {"professions": [prof("A\n")]}, "newline display": {"display_name": "Skilla\n"},
               "unsorted history": {"history": [d5, d4]}, "duplicate date": {"history": [d4, d4]},
               "impossible date": {"history": [day("2026-02-30", 5)]}, "short date": {"history": [day("2026-2-03", 5)]},
               "empty history": {"history": []}, "both null": {"history": [day("2026-12-04")]},
               "empty skills": {"history": [day("2026-12-04", 5, [])]},
               "unsorted skills": {"history": [day("2026-12-04", 5, [sk("B", 1, 1), sk("A", 1, 1)])]},
               "duplicate skill": {"history": [day("2026-12-04", 5, [sk("A", 1, 1), sk("A", 1, 2)])]},
               "max on a history skill": {"history": [day("2026-12-04", None, [sk("A", 1, 1) | {"max": 75}])]},
               "keyed pair": {"history": [day("2026-12-04", None, [{"name": "A", "skill": 1, "max": 75}])]},
               "gold -1": {"history": [day("2026-12-04", -1)]}, "gold 2**53": {"history": [day("2026-12-04", 2 ** 53)]},
               "too many days": {"history": [day(d, i) for i, d in enumerate(MANY)]},
               "updated without ct": {"updated_ct": None}, "ct without updated": {"updated": None},
               "ct not of updated": {"updated_ct": ct_time(1)}, "updated 0": {"updated": 0, "updated_ct": None},
               "guild key": {"guild": GUILD}, "guid key": {"guid": GUID}}
        for (label, change), hidden in [(item, hidden) for item in bad.items() for hidden in NOT_A_FLOAT]:
            with self.subTest(label, fallback=bool(hidden)), unittest.mock.patch.dict(sys.modules, hidden), \
                    self.assertRaises(sx.SkillsError):
                sx.read(document(person(**change)))
        missing = {k: v for k, v in person().items() if k != "history"}  # required: missing is invalid, not unknown
        for change in ({"format": "profession-cooldowns"}, {"schema_version": 2}, {"schema_version": True},
                       {"schema_version": 1.0}, {"generated_at": STAMP.replace("6", "\u0666")},
                       {"generated_by": "x"}, {"extra": 1}, {"generated_at": "2026-12-07T15:00:00+00:00"},
                       {"generated_at": "0001-01-01T00:00:00Z"}, {"generated_at": "2106-02-07T06:28:16Z"},
                       {"generated_at": "2026-12-07T15:00:00Z\n"}, {"characters": "x"}, {"characters": [missing]}):
            with self.subTest(change=change), self.assertRaises(sx.SkillsError):
                sx.read(document(**change))
        twice = json.dumps(document())[:-1] + ', "generated_by": "waypoint"}'
        for text in ("{not json", '{"format": NaN}', twice, "[]", b"\xff", "[" * 200000):
            with self.subTest(text=text[:20]), self.assertRaises(cx.CooldownsError):
                sx.read(text)

    def test_errors_name_no_character(self):
        for change in ({"professions": 0}, {"history": [day("2026-02-30", 5)]}, {"updated_ct": None}):
            with self.assertRaises(sx.SkillsError) as caught:
                sx.read(document(person(display_name=HIDDEN, **change)))
            self.assertNotIn(HIDDEN, str(caught.exception))
        with self.assertRaisesRegex(sx.SkillsError, "schema_version 1"):
            sx.read(document(schema_version=2))


LUA_TWO = """MastercraftDB = {{ ["chars"] = {{
  ["Player-0000-0000D101"] = {{ ["name"] = "Skilla", ["surname"] = "Hide", ["updated"] = 1796600000,
    ["professions"] = {{ {{ ["name"] = "Skinning", ["icon"] = 1, ["skill"] = 3, ["max"] = 75 }} }} }},
  ["Player-0000-0000D102"] = {{ ["name"] = "Skilla", ["surname"] = "Weave" }} }},
  ["history"] = {{
    ["Player-0000-0000D101"] = {{ ["2026-12-04"] = {{ ["g"] = 7, ["s"] = {{ ["Skinning"] = {{3, 42}} }} }},
                                  ["2026-12-05"] = {{ ["s"] = {{ ["Skinning"] = {pair} }} }} }},
    ["Player-0000-0000D102"] = {{ ["2026-12-05"] = {{ ["s"] = {{ ["Fishing"] = {{264, 264}} }} }} }} }} }}"""


BOOL_PAIR = "{[1] = 7, [true] = 1, [2] = 8}"  # lua_sv keeps [true] distinct (Lead 1:36 PM CT): three keys, no pair


class Builder(Case):
    def build(self, doc, roster=ROSTER):
        return sx.build(doc, roster, STAMP)["characters"]

    def test_fixture_shapes_roster_order_and_absent_character(self):
        weave, hide, ghost = self.build(parsed())
        self.assertEqual(hide["professions"], [prof("Leatherworking", 300, 300, 133611),
                                               prof("Skinning", 280, 300, 134366)])
        self.assertEqual(hide["history"], [
            day("2026-12-03", 1500000), day("2026-12-04", 1650000, [sk("Leatherworking", 240, 255),
                                                                    sk("Skinning", 280, 280)]),
            day("2026-12-05", None, [sk("Leatherworking", 255, 300)])])
        self.assertEqual((hide["updated"], hide["updated_ct"]), (1796600000, ct_time(1796600000)))
        self.assertEqual((weave["professions"], weave["history"]),
                         ([prof("Tailoring", 150, None, "Interface\\Icons\\Trade_Tailoring")], None))
        self.assertEqual(ghost, {"display_name": "Skilla Ghost", "updated": None, "updated_ct": None,
                                 "professions": None, "history": None})
        lower = self.build(parsed(), (("skilla", "HIDE"),))  # matched case-insensitively; the saved case is shown
        self.assertEqual((lower[0]["display_name"], lower[0]["history"]), ("Skilla Hide", hide["history"]))

    def test_pair_is_positional_first_last_and_anything_else_nulls_that_history(self):
        for pair, want in (("{255, 300}", (255, 300)), ("{[1] = 264, [2] = 264}", (264, 264))):
            hide, weave = self.build(lua_sv.parse_text(LUA_TWO.format(pair=pair)), ROSTER[1::-1])
            self.assertEqual(hide["history"][1]["skills"], [sk("Skinning", *want)])
            self.assertEqual(hide["history"][0], day("2026-12-04", 7, [sk("Skinning", 3, 42)]))
        refused = {"keyed {skill, max}": '{ ["skill"] = 255, ["max"] = 300 }', "one": "{255}", "three": "{1, 2, 3}",
                   "float": "{255.0, 300}", "bool": "{true, 300}", "string": '{"255", 300}', "negative": "{-1, 300}",
                   "missing first": "{nil, 300}", "past 65535": "{255, 65536}", "empty": "{}", "scalar": "255",
                   "nested": "{{255}, 300}", "keyed 1 and 3": "{[1] = 1, [3] = 2}", "key true": "{[true]=3, [2]=42}",
                   "key 1.0": "{[1.0]=3, [2]=42}", "key 2.0": "{[1]=3, [2.0]=42}",
                   "key true between": BOOL_PAIR}  # #82 Medium (D-007): never 1/8, never 7/8
        for label, pair in refused.items():
            with self.subTest(label):
                hide, weave = self.build(lua_sv.parse_text(LUA_TWO.format(pair=pair)), ROSTER[1::-1])
                self.assertIsNone(hide["history"])  # never the good 12-04 day alone: no partial data
                self.assertEqual(hide["professions"], [prof("Skinning", 3, 75, 1)])  # other fields kept
                self.assertEqual(weave["history"], [day("2026-12-05", None, [sk("Fishing", 264, 264)])])

    def test_a_name_saved_twice_keeps_the_newest_scan_case_aside_never_the_file_order(self):
        for old, new, tie in (("HIDE", "Hide", "Old"), ("Hide", "HIDE", "New")):  # a tie: the first by name, key
            chars = {GUID: char(old, professions=[prof("Old")]), WEAVE: char(new, professions=[prof("New")])}
            for t, want in ((9, "New"), (5, tie)):
                for order in (chars, dict(reversed(chars.items()))):  # a nan or 1e999 stamp counts as none
                    db = {"chars": order, "gear": {GUID: {"t": 5}, WEAVE: {"t": t}},
                          "inv": {GUID: {"bagsScanned": float("nan")}, WEAVE: {"mailScanned": 1e999}}}
                    self.assertEqual(self.build({"MastercraftDB": db}, ROSTER[1:2])[0]["professions"], [prof(want)])

    def test_malformed_field_nulls_only_that_field(self):
        good_days = {"2026-12-04": {"g": 7}}
        profs = {"without skill": [{"name": "A", "max": 75}], "not a table": ["A"], "duplicate": [prof("A"), prof("A")],
                 "a string": "A", "empty": {}}
        hists = {"gold a string": {"2026-12-04": {"g": "7"}}, "impossible date": {"2026-02-30": {"g": 7}},
                 "date not a string": {20261204: {"g": 7}}, "day not a table": {"2026-12-04": 7},
                 "days a list": [{"g": 7}], "skills a list": {"2026-12-04": {"s": [[1, 2]]}},
                 "only empty days": {"2026-12-04": {}, "2026-12-05": {"s": {}}},
                 "empty day, impossible date": good_days | {"2026-02-30": {}},  # an empty day: checked, then omitted
                 "empty day, date not a string": good_days | {7: {"s": {}}}}
        for n, leaf in enumerate((10.0, True, BIG, -BIG, -1, 2 ** 53, 1e999, [1], "A\tB")):  # no leaf is trusted: _plain
            profs |= {f"{key} {n}": [prof("B") | {key: leaf}] for key in ("name", "skill", "max", "icon")}
            hists[f"gold {n}"] = good_days | {"2026-12-05": {"g": leaf}}
        cases = [(k, {"professions": v}, good_days, "professions") for k, v in profs.items()]
        for label, fields, days, nulled in cases + [(k, {}, v, "history") for k, v in hists.items()]:
            with self.subTest(label):
                doc = saved({GUID: char(professions=[prof("B")], updated=1796600000) | fields}, {GUID: days})
                hide = self.build(doc, ROSTER[1:2])[0]
                self.assertIsNone(hide[nulled])
                self.assertIsNotNone(hide[({"professions", "history"} - {nulled}).pop()])
                self.assertEqual(hide["updated"], 1796600000)
        for value in (1796600000.0, True, 0, -5, 2 ** 32, "1796600000", BIG):
            hide = self.build(saved({GUID: char(updated=value)}), ROSTER[1:2])[0]
            self.assertEqual((hide["updated"], hide["updated_ct"]), (None, None), type(value))
        days = {"2026-12-04": {"g": 7, "s": {}}, "2026-12-05": {}, "2026-12-06": {"s": {"A": [1, 1]}, "x": 1}}
        hist = lambda days: self.build(saved({GUID: char()}, {GUID: days}), ROSTER[1:2])[0]["history"]  # noqa: E731
        self.assertEqual(hist(days), [day("2026-12-04", 7), day("2026-12-06", None, [sk("A", 1, 1)])])
        many = {d: {"g": i} for i, d in enumerate(reversed(MANY))}
        self.assertEqual((len(h := hist(many)), h[0]["date"], h[-1]["date"]), (400, MANY[1], MANY[-1]))  # newest
        bad = ({"g": "7"}, {"s": {"A": {"skill": 1, "max": 2}}}, {"s": {"A": [1]}})  # checked before the trim
        self.assertEqual([hist(many | {MANY[0]: old}) for old in bad], [None] * 3)  # a bad oldest day nulls history
        for key in (1, True, 1.0, BIG, GUID):  # only a text key is a character: GUID "x" is no table, the rest no text
            chars = {key: "x" if key == GUID else char(professions=[prof("B")]), WEAVE: char("Weave")}
            got = self.build(saved(chars, {WEAVE: good_days, key: good_days}), ROSTER[:2])
            self.assertEqual([p["professions"] or p["history"] for p in got], [[day("2026-12-04", 7)], None])
        self.assertIsNone(self.build(saved({GUID: char()}, "x"), ROSTER[1:2])[0]["history"])  # a bad history root

    def test_deterministic_pure_idempotent(self):
        first, before = sx.dumps(sx.build(doc := parsed(), ROSTER, STAMP)), copy.deepcopy(doc)
        self.assertEqual((doc, sx.dumps(sx.build(before, ROSTER, STAMP))), (parsed(), first))  # input not changed

        def flip(value):
            if isinstance(value, dict):
                return {k: flip(v) for k, v in reversed(value.items())}
            return [flip(v) for v in reversed(value)] if isinstance(value, list) and len(value) != 2 else value
        self.assertEqual(sx.dumps(sx.build(flip(doc), ROSTER, STAMP)), first)
        self.assertEqual((sx.dumps(json.loads(first)), b"\r" in first, len(sx.read(first))), (first, False, 3))

    def test_bad_input_is_refused(self):
        for doc in ({}, {"MastercraftDB": "x"}, {"MastercraftDB": [1]}, {"MastercraftDB": None}, [], None,
                    saved("x"), saved(7)):
            with self.subTest(doc=str(doc)[:40]), self.assertRaises(sx.SkillsError):
                sx.build(doc, ROSTER, STAMP)
        for stamp in ("2026-02-30T00:00:00Z", "2026-12-07T15:00:00+00:00", "", None, "0001-01-01T00:00:00Z",
                      "1969-12-31T23:59:59Z", "2106-02-07T06:28:16Z", "9999-12-31T23:59:59Z"):
            with self.subTest(stamp=stamp), self.assertRaises(sx.SkillsError):
                sx.build(parsed(), ROSTER, stamp)
        self.assertEqual(self.build({"MastercraftDB": {}}, ROSTER[2:])[0]["professions"], None)
        with self.assertRaises(cx.CooldownsError):  # valid, but not writable: one except in the export
            sx.dumps(sx.build(saved({GUID: char(professions=[prof("A\ud800")])}), ROSTER[1:2], STAMP))


class Contract(Case):
    def test_repo_example_is_builder_output_for_the_fixtures(self):
        raw = load(os.path.join(ROOT, EXAMPLE_SRC))
        built = sx.build(parsed(), tracked_items.load_characters(ROSTER_PATH), STAMP)
        self.assertEqual((json.loads(raw), b"\r" in raw), (built, False))

    def test_output_holds_only_contract_keys_and_no_guid_or_guild(self):
        out = sx.dumps(sx.build(parsed(), ROSTER, STAMP))
        for leak in (GUID, "Player-", GUILD, "Untracked", "Mining", "Druid"):
            self.assertNotIn(leak.encode(), out)
        doc = json.loads(out)
        self.assertEqual(set(doc), {"format", "schema_version", "generated_by", "generated_at", "characters"})
        for p in doc["characters"]:
            self.assertEqual(set(p), {"display_name", "updated", "updated_ct", "professions", "history"})
            self.assertTrue(all(set(row) == {"name", "skill", "max", "icon"} for row in p["professions"] or ()))
            for d in p["history"] or ():
                self.assertEqual(set(d), {"date", "gold_copper", "skills"})
                self.assertTrue(all(set(s) == {"name", "skill_first", "skill_last"} for s in d["skills"] or ()))

    def test_vendor_set_pair_no_name_scan_and_readme(self):
        manifest = json.loads(load(os.path.join(ROOT, "contract", "vendor-set.json")))
        files = {f["source"]: f["vendor"] for f in manifest["files"]}
        self.assertEqual((files.get(SCHEMA_SRC), files.get(EXAMPLE_SRC)),
                         ("profession-skills.schema.json", "examples/profession-skills.json"))
        self.assertIn("contract/v5/daily-snapshot.schema.json", {n["source"] for n in manifest["not_vendored"]})
        self.assertTrue({SCHEMA_SRC, EXAMPLE_SRC} <= names.vendor_set_sources())
        for rel in (SCHEMA_SRC, EXAMPLE_SRC, "exchange/README.md"):  # the README last: checked again below
            readme = load(os.path.join(ROOT, rel)).decode("utf-8")
            self.assertFalse(names.hits(readme) or names.personal_hits(readme), rel)  # the owner's first name: hashed
        self.assertTrue("scripts/skills_export.py" in readme and "the player" in readme.splitlines()[6].lower())


class Export(Case):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.inputs = os.path.join(self.tmp, HIDDEN)  # a path no error may print
        os.makedirs(self.inputs)

    def run_export(self, lua=None, roster=None, stamp=STAMP, name="Mastercraft.lua", blank=None):
        paths = []
        for text, base, src in ((lua, name, LUA), (roster, "tracked_characters.json", ROSTER_PATH)):
            paths.append(os.path.join(self.inputs, base))
            with open(paths[-1], "wb") as fh:
                fh.write(load(src) if text is None else text if isinstance(text, bytes) else text.encode("utf-8"))
        # -B: a child that imports waypoint must not write waypoint/__pycache__ into the checkout.
        cmd = ["--mastercraft", paths[0], "--tracked-characters", paths[1], "--root", self.tmp, "--generated-at", stamp]
        cmd = ["" if i and cmd[i - 1] == blank else arg for i, arg in enumerate(cmd)]  # blank: that option is given ""
        return subprocess.run([sys.executable, "-B", SCRIPT, *cmd], capture_output=True, text=True, timeout=60)

    def test_writes_outbox_file_and_rerun_is_identical(self):
        for stamp, day_ in ((STAMP, "2026-12-07"), ("2026-12-08T03:00:00Z", "2026-12-07")):  # 9 PM CT: that CT day
            with self.subTest(stamp=stamp):
                first = self.run_export(stamp=stamp)
                self.assertEqual(first.returncode, 0, first.stderr)
                folder = os.path.join(self.tmp, "exchange", "outbox", day_)
                out = os.path.join(folder, f"profession-skills-{day_}.json")
                written = load(out)
                self.assertEqual(written, sx.dumps(sx.build(parsed(), ROSTER, stamp)))
                self.assertFalse(GUID.encode() in written or GUILD.encode() in written)
                self.assertEqual(self.run_export(stamp=stamp).returncode, 0)
                self.assertEqual((load(out), os.listdir(folder)), (written, [os.path.basename(out)]))

    def test_bool_key_pair_nulls_that_history_in_the_written_file(self):
        done = self.run_export(lua=LUA_TWO.format(pair=BOOL_PAIR))
        self.assertEqual(done.returncode, 0, done.stderr)
        weave, hide, ghost = sx.read(load(done.stdout.strip()))
        self.assertEqual((hide["history"], hide["professions"]), (None, [prof("Skinning", 3, 75, 1)]))
        self.assertEqual(weave["history"], [day("2026-12-05", None, [sk("Fishing", 264, 264)])])

    def test_invalid_input_exits_2_one_name_free_line(self):
        base = json.loads(load(ROSTER_PATH))
        twice = json.dumps(base | {"characters": [{"name": HIDDEN, "surname": "Hide"}] * 2})
        control = json.dumps(base | {"characters": [{"name": "Skilla", "surname": "Hide\u0001"}]})  # roster allows it
        lua = LUA_TWO.format(pair="{1, 2}").replace('"Hide"', '"Hide\\1"').replace("Skilla", HIDDEN)
        cases = [{"lua": f'{HIDDEN} = {{ ["name"] = "{HIDDEN}" }}'}, {"lua": f'MastercraftDB = "{HIDDEN}"'},
                 {"lua": f'MastercraftDB = {{ ["{HIDDEN}"'}, {"lua": f'X = "{HIDDEN}\xff"'.encode("latin-1")},
                 {"roster": twice}, {"roster": "{not json"}, {"stamp": "0001-01-01T00:00:00Z"}, {"stamp": ""},
                 {"name": "auth.json"}, {"blank": "--tracked-characters"}, {"blank": "--root"}, {"blank": "--mastercraft"},
                 {"stamp": STAMP.replace("6", "\u0666")},
                 {"lua": lua, "roster": control.replace("Skilla", HIDDEN)},
                 {"roster": twice.replace('"Hide"}]', '"HIDE"}]')}]  # one character twice, case aside: exit 2 too
        for case in cases:
            with self.subTest(case=str(case)[:50]):
                done = self.run_export(**case)
                self.assertEqual((done.returncode, len(done.stderr.splitlines())), (2, 1), done.stderr)
                self.assertNotIn(HIDDEN, done.stderr + done.stdout)
                self.assertFalse(os.path.exists(os.path.join(self.tmp, "exchange")))


if __name__ == "__main__":
    unittest.main()
