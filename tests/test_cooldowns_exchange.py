"""KGD-cooldowns-exchange-v1: cooldowns/v1 (contract/v1/profession-cooldowns.schema.json). Reader first, then the
builder (v5 snapshot characters[].cooldowns -> cooldowns/v1), then the outbox export. Synthetic names only."""
import copy, hashlib, json, os, shutil, subprocess, sys, tempfile, unittest, unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, ROOT]

from waypoint import schema_check  # noqa: E402
from waypoint.sv_characters import ct_time  # noqa: E402
import test_no_guild_name as names  # noqa: E402
try:
    from waypoint import cooldowns_exchange as cx  # noqa: E402
except ImportError:  # tests first: absent at the base commit
    cx = None

FIX = os.path.join(HERE, "fixtures", "cooldowns")
APP_EXAMPLE = os.path.join(FIX, "profession-cooldowns-example.json")  # App's draft, copied byte for byte
APP_EXAMPLE_SHA256 = "3b94ae7e04a35feb5415463dd880961bee9abc161f2c209bb1b24093a974b0bc"
SCHEMA, SCHEMA_SRC = "v1/profession-cooldowns.schema.json", "contract/v1/profession-cooldowns.schema.json"
EXAMPLE_SRC = "contract/v1/examples/profession-cooldowns.json"
SCRIPT = os.path.join(ROOT, "scripts", "cooldowns_export.py")
STAMP, NOW = "2026-12-07T15:00:00Z", 1796655600


def entry(name, at, spell=17187, item=None, group=None, dur=169200):
    return {"spell_id": spell, "item_id": item, "name": name, "shared_group": group, "ready_at": at,
            "ready_at_ct": ct_time(at) if at else None, "dur": dur, "source": "Mastercraft",
            "scanned_at": "2026-12-06 20:00 CT", "time_basis": "character_updated"}


def snapshot(*people):
    return {"format": "waypoint-daily-snapshot", "schema_version": 6, "date": "2026-12-07",
            "characters": [{"slug": "fixa-x", "name": n, "display_name": n, "cooldowns": c} for n, c in people]}


def document(cooldowns, **change):
    return {"format": "profession-cooldowns", "schema_version": 1, "generated_by": "waypoint", "generated_at": STAMP,
            "characters": [{"display_name": "Fixa Anvil", "cooldowns": cooldowns}]} | change


EXAMPLE_SNAPSHOT = snapshot(  # behind contract/v1/examples/profession-cooldowns.json (App's draft characters)
    ("Alchemia", [entry("Transmute: Iron to Gold", NOW - 3600, spell=11479),
                  entry("Transmute: Arcanite", 1796760000, group="310")]),
    ("Saltwright", [entry("Salt Shaker", 1796700000, spell=None, item=15846, dur=259200)]), ("Idleford", None))


def load(path):
    with open(path, "rb") as fh:
        return fh.read()


class Case(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(cx, "waypoint.cooldowns_exchange is missing")  # tests first: fails at the base


class Reader(Case):
    def test_app_example_validates_unchanged_and_reads_sorted(self):
        raw = load(APP_EXAMPLE)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), APP_EXAMPLE_SHA256)
        self.assertEqual(schema_check.errors_for(json.loads(raw), schema_check.load_schema(SCHEMA)), [])
        rows = cx.read(raw)
        self.assertEqual([(r["display_name"], r["name"], r["ready_at"]) for r in rows], [
            ("Alchemia", "Transmute: Iron to Gold", 0), ("Saltwright", "Salt Shaker", 1796700000),
            ("Alchemia", "Transmute: Arcanite", 1796760000)])
        self.assertEqual((rows[1]["item_id"], rows[1]["spell_id"], rows[2]["shared_group"]), (15846, None, "310"))

    def test_bad_documents_are_refused(self):
        x = entry("x", NOW + 5)
        bad = {"both ids": [x | {"item_id": 7}], "neither id": [x | {"spell_id": None}], "negative": [entry("x", -1)],
               "past 2**32": [entry("x", 2 ** 32) | {"ready_at_ct": "2106-02-07 00:28 CT"}], "bool": [entry("x", True)],
               "string": [entry("x", "soon")], "zero with a time": [entry("x", 0) | {"ready_at_ct": x["ready_at_ct"]}],
               "time without ct": [x | {"ready_at_ct": None}], "ready but not 0": [entry("x", NOW)],
               "missing key": [{k: v for k, v in x.items() if k != "dur"}], "extra key": [x | {"told": 1}],
               "empty list": [], "zero": 0, "empty name": [entry("", 0)], "dur 0": [entry("x", 0, dur=0)],
               "group": [entry("x", 0, group="abc")]}
        for label, cooldowns in bad.items():
            with self.subTest(label), self.assertRaises(cx.CooldownsError):
                cx.read(document(cooldowns))
        for change in ({"format": "other"}, {"schema_version": True}, {"generated_by": "x"}, {"extra": 1},
                       {"generated_at": "2026-12-07 15:00"}, {"generated_at": "2026-12-07T15:00:00+00:00"},
                       {"generated_at": "0001-01-01T00:00:00Z"}, {"generated_at": "2106-02-07T06:28:16Z"},
                       {"characters": "x"}, {"characters": [{"display_name": "Fixa\nAnvil", "cooldowns": None}]},
                       {"characters": [{"display_name": "Fixa Anvil"}]}):
            with self.subTest(change=change), self.assertRaises(cx.CooldownsError):
                cx.read(document(None, **change))
        twice = json.dumps(document(None))[:-1] + ', "generated_by": "waypoint"}'  # valid but for the repeat
        for text in ("{not json", '{"format": NaN}', twice, "[]", b"\xff", "[" * 200000, "9" * 5000):
            with self.subTest(text=text[:20]), self.assertRaises(cx.CooldownsError):
                cx.read(text)
        self.assertEqual(cx.read(document(None, characters=[])), [])

    def test_values_a_validator_cannot_print_are_refused_by_either_validator(self):
        deep = "x"
        for _ in range(100000):
            deep = [deep]  # repr() of this raises RecursionError
        docs = (document([entry("x", 0, dur=-10 ** 5000)]), document(None, characters=[{"display_name": deep,
                                                                                       "cooldowns": None}]),
                document(None, schema_version=10 ** 5000), document(None, schema_version=deep))
        for hidden in ({}, {"jsonschema": None}):  # jsonschema when installed, then the stdlib fallback
            with unittest.mock.patch.dict(sys.modules, hidden):
                for i, doc in enumerate(docs):
                    with self.subTest(fallback=bool(hidden), doc=i), self.assertRaises(cx.CooldownsError):
                        cx.read(doc)

    def test_other_version_names_both_and_errors_name_no_character(self):
        with self.assertRaises(cx.CooldownsError) as caught:
            cx.read(document(None, schema_version=2))
        self.assertIn("schema_version 1, not 2", str(caught.exception))
        with self.assertRaises(cx.CooldownsError) as caught:
            cx.read(document(None, characters=[{"display_name": "Zyxquorn", "cooldowns": 0}]))
        self.assertNotIn("Zyxquorn", str(caught.exception))


class Builder(Case):
    def test_past_cooldown_is_ready_now_and_sorted_by_ready_then_name_then_id(self):
        snap = snapshot(("Fixa Anvil", [entry("Arcanite", NOW + 100), entry("Zulu past", NOW - 10), entry("Moon", NOW),
                                        entry("A", NOW + 9, None, 8), entry("A", NOW + 9, None, 5),
                                        entry("B", NOW + 9)]), ("Fixa Bare", None))
        snap["characters"][1]["display_name"] = None  # v5 null display_name: the v5 name
        people = cx.build(snap, STAMP)["characters"]
        self.assertEqual([(r["name"], r["item_id"], r["ready_at"], r["ready_at_ct"]) for r in people[0]["cooldowns"]], [
            ("Moon", None, 0, None), ("Zulu past", None, 0, None), ("A", 5, NOW + 9, ct_time(NOW + 9)),
            ("A", 8, NOW + 9, ct_time(NOW + 9)), ("B", None, NOW + 9, ct_time(NOW + 9)),
            ("Arcanite", None, NOW + 100, ct_time(NOW + 100))])
        self.assertEqual(people[0]["cooldowns"][1]["dur"], 169200)
        self.assertEqual(people[1], {"display_name": "Fixa Bare", "cooldowns": None})  # unknown stays null

    def test_deterministic_pure_idempotent(self):
        before, shuffled = copy.deepcopy(EXAMPLE_SNAPSHOT), copy.deepcopy(EXAMPLE_SNAPSHOT)
        first = cx.dumps(cx.build(EXAMPLE_SNAPSHOT, STAMP))
        self.assertEqual((EXAMPLE_SNAPSHOT, cx.dumps(cx.build(before, STAMP))), (before, first))  # pure, repeatable
        for person in shuffled["characters"]:
            if person["cooldowns"]:
                person["cooldowns"] = [dict(reversed(e.items())) for e in reversed(person["cooldowns"])]
        self.assertEqual(cx.dumps(cx.build(shuffled, STAMP)), first)
        self.assertEqual((cx.dumps(json.loads(first)), len(cx.read(first)), b"\r" in first), (first, 3, False))

    def test_bad_input_is_refused(self):
        good = EXAMPLE_SNAPSHOT
        for snap in (snapshot(("X", [entry("x", 2 ** 32)])), snapshot(("X", [entry("x", True)])), snapshot(("X", [])),
                     snapshot(("X", [entry("x", 0) | {"told": 1}])), snapshot(("X", [{"name": "x"}])),
                     snapshot(("X", 0)), snapshot(("", None)), good | {"schema_version": 4}, good | {"format": "x"},
                     good | {"characters": None}, good | {"characters": ["x"]}, [], None):
            with self.subTest(snap=str(snap)[:80]), self.assertRaises(cx.CooldownsError):
                cx.build(snap, STAMP)
        for stamp in ("2026-02-30T00:00:00Z", "2026-12-07T15:00:00+00:00", "2026-12-7T15:00:00Z", "", None,
                      "0001-01-01T00:00:00Z", "1969-12-31T23:59:59Z", "2106-02-07T06:28:16Z", "9999-12-31T23:59:59Z"):
            with self.subTest(stamp=stamp), self.assertRaises(cx.CooldownsError):
                cx.build(good, stamp)
        for stamp, at in (("1970-01-01T00:00:00Z", 0), ("2106-02-07T06:28:15Z", 2 ** 32 - 1)):  # both ends kept
            self.assertEqual(cx.epoch(stamp), at)
        for key in ("cooldowns", "display_name", "name"):  # v5-required: a missing one is invalid, never unknown
            snap = snapshot(("X", None))
            del snap["characters"][0][key]
            with self.subTest(missing=key), self.assertRaises(cx.CooldownsError):
                cx.build(snap, STAMP)
        unwritable = (snapshot(("X", [entry("\ud800", 0)])), snapshot(("X", [entry("x", 0, dur=10 ** 5000)])))
        for i, snap in enumerate(unwritable):
            with self.subTest(unwritable=i), self.assertRaises(cx.CooldownsError):  # valid, but not writable
                cx.dumps(cx.build(snap, STAMP))

    def test_real_v5_snapshot_from_the_cooldowns_fixtures(self):
        from waypoint import daily_snapshot as ds
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        shutil.copytree(os.path.join(FIX, "SavedVariables"), os.path.join(tmp, "acct", "SavedVariables"))
        os.makedirs(os.path.join(tmp, "hist"))
        snap = ds.build("2026-11-25", os.path.join(tmp, "acct"), history_dir=os.path.join(tmp, "hist"),
                        tracked_characters_path=os.path.join(FIX, "tracked_characters.json"))
        doc = cx.build(json.loads(json.dumps(snap)), "2026-11-01T00:00:00Z")
        cx.read(cx.dumps(doc))
        lists = [c["cooldowns"] for c in doc["characters"]]
        self.assertEqual(len(lists), len(snap["characters"]))
        self.assertEqual((None in lists, [] in lists, any(lists)), (True, False, True))  # null kept, never []
        broken = json.loads(json.dumps(snap))
        del broken["characters"][0]["cooldowns"]  # the valid v5 file made invalid: refused, not null
        self.assertRaises(cx.CooldownsError, cx.build, broken, "2026-11-01T00:00:00Z")


class Export(Case):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def run_export(self, snap, stamp=STAMP, script=SCRIPT, env=None):
        path = os.path.join(self.tmp, "snap.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(snap if isinstance(snap, str) else json.dumps(snap))
        # -B: a child that imports waypoint must not write waypoint/__pycache__ into the checkout (CI broke
        # test_no_links_in_package when path_deny.cpython-312.pyc appeared there).
        return subprocess.run([sys.executable, "-B", script, "--snapshot", path, "--root", self.tmp,
                               "--generated-at", stamp], capture_output=True, text=True, timeout=60, env=env)

    def test_export_run_writes_no_pycache(self):
        repo = os.path.join(self.tmp, "repo")
        for folder in ("waypoint", "contract"):
            shutil.copytree(os.path.join(ROOT, folder), os.path.join(repo, folder),
                            ignore=shutil.ignore_patterns("__pycache__"))
        os.makedirs(os.path.join(repo, "scripts"))
        script = shutil.copy2(SCRIPT, os.path.join(repo, "scripts"))
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX")}
        done = self.run_export(EXAMPLE_SNAPSHOT, script=script, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([d for d, dirs, _ in os.walk(repo) if "__pycache__" in dirs], [])

    def test_writes_outbox_file_and_rerun_is_identical(self):
        for stamp, day in ((STAMP, "2026-12-07"), ("2026-12-08T03:00:00Z", "2026-12-07")):  # 9 PM CT, previous CT day
            with self.subTest(stamp=stamp):
                first = self.run_export(EXAMPLE_SNAPSHOT, stamp)
                self.assertEqual(first.returncode, 0, first.stderr)
                folder = os.path.join(self.tmp, "exchange", "outbox", day)
                out = os.path.join(folder, f"profession-cooldowns-{day}.json")
                written = load(out)
                self.assertEqual(written, cx.dumps(cx.build(EXAMPLE_SNAPSHOT, stamp)))
                self.assertEqual(self.run_export(EXAMPLE_SNAPSHOT, stamp).returncode, 0)
                self.assertEqual((load(out), os.listdir(folder)), (written, [os.path.basename(out)]))

    def test_invalid_input_exits_2_one_name_free_line(self):
        bad = snapshot(("Zyxquorn", [entry("Zyxquorn's Transmute", NOW + 5) | {"item_id": 7}]))
        long_int = json.dumps(snapshot(("Zyxquorn", [entry("x", NOW + 5)]))).replace("169200", "9" * 5000)
        missing = snapshot(("Zyxquorn", None))
        del missing["characters"][0]["cooldowns"]
        cases = [(snap, STAMP) for snap in (bad, "{not json", snapshot(("Zyxquorn", [])), "[" * 200000, long_int,
                                            snapshot(("Zyxquorn", [entry("Zyxquorn \ud800", NOW + 5)])), missing)]
        for snap, stamp in cases + [(EXAMPLE_SNAPSHOT, "0001-01-01T00:00:00Z")]:  # year 1: no CT date
            with self.subTest(snap=str(snap)[:40], stamp=stamp):
                done = self.run_export(snap, stamp)
                self.assertEqual((done.returncode, len(done.stderr.splitlines())), (2, 1), done.stderr)
                self.assertNotIn("Zyxquorn", done.stderr + done.stdout)
                self.assertFalse(os.path.exists(os.path.join(self.tmp, "exchange")))


class Contract(Case):
    def test_cooldown_def_is_v5s(self):
        v1, v5 = schema_check.load_schema(SCHEMA), schema_check.load_schema("v5/daily-snapshot.schema.json")
        for name in ("cooldown", "ct_time"):
            self.assertEqual(v1["$defs"][name], v5["$defs"][name], name)

    def test_repo_example_is_builder_output_and_app_draft_in_order(self):
        raw = load(os.path.join(ROOT, EXAMPLE_SRC))  # laid out like App's draft; content is the builder's
        self.assertEqual((json.loads(raw), b"\r" in raw), (cx.build(EXAMPLE_SNAPSHOT, STAMP), False))
        app = json.loads(load(APP_EXAMPLE))
        for person in app["characters"]:
            person["cooldowns"] and person["cooldowns"].sort(key=lambda e: (e["ready_at"], e["name"]))
        self.assertEqual(json.loads(raw), app)

    def test_vendor_set_pair_and_no_name_scan(self):
        with open(os.path.join(ROOT, "contract", "vendor-set.json"), encoding="utf-8") as fh:
            manifest = json.load(fh)
        files = {f["source"]: f["vendor"] for f in manifest["files"]}
        self.assertEqual((files.get(SCHEMA_SRC), files.get(EXAMPLE_SRC)),
                         ("profession-cooldowns.schema.json", "examples/profession-cooldowns.json"))
        self.assertIn("contract/v5/daily-snapshot.schema.json", {n["source"] for n in manifest["not_vendored"]})
        self.assertTrue({SCHEMA_SRC, EXAMPLE_SRC} <= names.vendor_set_sources())
        for rel in (SCHEMA_SRC, EXAMPLE_SRC):
            text = load(os.path.join(ROOT, rel)).decode("utf-8")
            self.assertFalse(names.hits(text) or names.personal_hits(text), rel)


if __name__ == "__main__":
    unittest.main()
