"""KGD-raid-readiness-exchange-v1: raid-readiness/v1 (contract/v1/raid-readiness-exchange.schema.json) for the App's
Raid readiness page. Reader first, then the builder (a v6 daily snapshot's durability_min, bags, attune_guide_steps_raw
and instance_runs, copied unchanged), then the outbox export. Synthetic names only: the v6 day is built in a temp dir
by the daily snapshot code from tests/fixtures/char_fields (read only)."""
import copy, functools, importlib.util, json, os, shutil, subprocess, sys, tempfile, unittest, unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, ROOT]

from waypoint import schema_check  # noqa: E402
from waypoint.sv_characters import ct_time  # noqa: E402
import test_no_guild_name as names  # noqa: E402
try:
    from waypoint import raid_readiness_exchange as rx  # noqa: E402
except ImportError:  # tests first: absent at the base commit
    rx = None

SCHEMA, SCHEMA_SRC = "v1/raid-readiness-exchange.schema.json", "contract/v1/raid-readiness-exchange.schema.json"
EXAMPLE_SRC = "contract/v1/examples/raid-readiness-exchange.json"
SCRIPT = os.path.join(ROOT, "scripts", "raid_readiness_export.py")
STAMP, MTIME = "2026-12-07T15:00:00Z", 1795424940
FIELDS = ("durability_min", "bags", "attune_guide_steps_raw", "instance_runs")
DESCRIPTION = "Polestar's saved to-do list from its last guide build, not progress."
T, DROP = ("characters", 0), object()


def load(path):
    with open(path, "rb") as fh:
        return fh.read()


def example():
    return json.loads(load(os.path.join(ROOT, EXAMPLE_SRC)))


@functools.lru_cache(maxsize=None)
def _snapshot_text():
    from waypoint import daily_snapshot as ds
    tmp = tempfile.mkdtemp()
    try:
        inp = os.path.join(tmp, "acct")
        shutil.copytree(os.path.join(HERE, "fixtures", "char_fields"), inp)
        for top, _, files in os.walk(inp):
            for f in files:
                os.utime(os.path.join(top, f), (MTIME, MTIME))
        return json.dumps(ds.build("2026-11-23", inp, characters=(("Testa", "Shaman"), ("Testo", "Druid")), skipped=[]))
    finally:
        shutil.rmtree(tmp)


def v6_day():
    """The synthetic v6 daily snapshot (Testa: every source; Testo: none), as the box stores it."""
    return json.loads(_snapshot_text())


def goldfix_day(*surnames):
    """v6_day() with every character renamed Goldfix, display_name null and the given surnames (placeholders)."""
    return changed(v6_day(), *[(("characters", i, key), value) for i, surname in enumerate(surnames)
                               for key, value in (("name", "Goldfix"), ("surname", surname), ("display_name", None))])


def changed(doc, *edits):
    """doc with each (path, value) set, or deleted for DROP; paths index dicts and lists."""
    doc = copy.deepcopy(doc)
    for path, value in edits:
        target = doc
        for key in path[:-1]:
            target = target[key]
        if value is DROP:
            del target[path[-1]]
        else:
            target[path[-1]] = value
    return doc


def run(name, entered, left=None, **extra):
    return {"name": name, "entered": entered, "entered_ct": ct_time(entered), "left": left, "left_ct": ct_time(left),
            "level": 60, "xp": 0} | extra


class Case(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(rx, "waypoint.raid_readiness_exchange is missing")  # tests first: fails at the base

    def refused(self, docs):
        for label, doc in docs.items():
            with self.subTest(label), self.assertRaises(rx.CooldownsError):
                rx.read(doc)


class Reader(Case):
    def test_example_validates_and_reads_in_order(self):
        raw = load(os.path.join(ROOT, EXAMPLE_SRC))
        self.assertEqual(schema_check.errors_for(json.loads(raw), schema_check.load_schema(SCHEMA)), [])
        people = rx.read(raw)
        self.assertEqual([p["display_name"] for p in people], ["Testa Shaman", "Testo Druid"])
        self.assertEqual([list(p) for p in people], [["display_name", *FIELDS]] * 2)
        self.assertEqual([people[1][k] for k in FIELDS], [None] * 4)
        self.assertEqual(rx.read(changed(example(), (("characters",), []))), [])

    def test_bad_documents_are_refused(self):
        ex, a, r = example(), (*T, "attune_guide_steps_raw"), (*T, "instance_runs", "runs", 0)
        bad = {"format": [(("format",), "profession-cooldowns")], "version 2": [(("schema_version",), 2)],
               "version true": [(("schema_version",), True)], "version text": [(("schema_version",), "1")],
               "generated_by": [(("generated_by",), "x")], "top cooldowns": [(("cooldowns",), [])],
               "top guild": [(("guild",), "x")], "characters": [(("characters",), None)],
               "char cooldowns": [((*T, "cooldowns"), None)], "char guild": [((*T, "guild"), "x")],
               "char slug": [((*T, "slug"), "x")], "char missing": [((*T, "missing"), {})],
               "char guid": [((*T, "guid"), "x")], "no bags key": [((*T, "bags"), DROP)],
               "name null": [((*T, "display_name"), None)], "name empty": [((*T, "display_name"), "")],
               "name C0": [((*T, "display_name"), "A\nB")], "name C1": [((*T, "display_name"), "A\x85B")],
               "name long": [((*T, "display_name"), "x" * 61)], "name int": [((*T, "display_name"), 5)],
               "fraction high": [((*T, "durability_min", "fraction"), 1.5)],
               "fraction low": [((*T, "durability_min", "fraction"), -0.1)],
               "fraction bool": [((*T, "durability_min", "fraction"), True)],
               "fraction text": [((*T, "durability_min", "fraction"), "0.8")],
               "fraction nan": [((*T, "durability_min", "fraction"), float("nan"))],
               "durability 0": [((*T, "durability_min"), 0)], "bags []": [((*T, "bags"), [])],
               "attune {}": [((*T, "attune_guide_steps_raw"), {})], "runs 0": [((*T, "instance_runs"), 0)],
               "durability source": [((*T, "durability_min", "source"), "Polestar")],
               "bags basis": [((*T, "bags", "time_basis"), "file_mtime")],
               "total 0": [((*T, "bags", "total"), 0), ((*T, "bags", "free"), 0)],
               "free negative": [((*T, "bags", "free"), -1)], "free bool": [((*T, "bags", "free"), True)],
               "free float": [((*T, "bags", "free"), 29.0)], "total text": [((*T, "bags", "total"), "68")],
               "status": [((*a, "status"), "verified")], "attune source": [((*a, "source"), "Mastercraft")],
               "attune basis": [((*a, "time_basis"), "character_updated")], "progress": [((*a, "done"), 1)],
               "entry key": [((*a, "entries", 0, "remaining"), 2)], "entries []": [((*a, "entries"), [])],
               "stop text": [((*a, "entries", 0, "stops", 0), "q 1")],
               "stop newline": [((*a, "entries", 0, "stops", 0), "q1\n")],
               "runs []": [((*T, "instance_runs", "runs"), [])], "run zone": [((*r, "zone"), "x")],
               "entered 0": [((*r, "entered"), 0)], "entered 2**32": [((*r, "entered"), 2 ** 32)],
               "entered bool": [((*r, "entered"), True)], "run name C1": [((*r, "name"), "Spire\x9f")],
               "run name empty": [((*r, "name"), "")], "level 0": [((*r, "level"), 0)],
               "level float": [((*r, "level"), 57.0)], "xp negative": [((*r, "xp"), -1)],
               "scanned newline": [((*T, "bags", "scanned_at"), "2026-11-23 02:53 CT\n")],
               "scanned no CT": [((*T, "bags", "scanned_at"), "2026-11-23 02:53")]}
        bad = {label: changed(ex, *edits) for label, edits in bad.items()}
        for stamp in ("2026-12-07 15:00", "2026-12-07T15:00:00+00:00", "0001-01-01T00:00:00Z", "2106-02-07T06:28:16Z",
                      "2026-02-30T00:00:00Z", STAMP + "\n", None):
            bad[f"generated_at {stamp!r}"] = changed(ex, (("generated_at",), stamp))
        twice = json.dumps(ex)[:-1] + ', "generated_by": "waypoint"}'  # valid but for the repeat
        for text in ("{not json", '{"format": NaN}', twice, "[]", b"\xff", "[" * 200000, "9" * 5000):
            bad[f"text {text[:12]!r}"] = text
        self.refused(bad)

    def test_rules_a_schema_cannot_say(self):
        ex, a, r = example(), (*T, "attune_guide_steps_raw"), (*T, "instance_runs")
        entries = ex["characters"][0]["attune_guide_steps_raw"]["entries"]
        bad = {"free > total": [((*T, "bags", "free"), 69)], "unsorted": [((*a, "entries"), entries[::-1])],
               "duplicate key": [((*a, "entries"), [entries[0], entries[0]])],
               "33 entries": [((*a, "entries"), [{"attunement": f"k{i:02d}", "stops": []} for i in range(33)])],
               "65 stops": [((*a, "entries", 0, "stops"), ["q1"] * 65)],
               "65 runs": [((*r, "runs"), [run("Spire", 1795390000 + i) for i in range(65)])],
               "entered_ct": [((*r, "runs", 0, "entered_ct"), ct_time(1795390000 + 3600))],
               "left_ct without left": [((*r, "runs", 1, "left_ct"), ct_time(1795420000))],
               "left without left_ct": [((*r, "runs", 0, "left_ct"), None)],
               "xp past 2**53-1": [((*r, "runs", 0, "xp"), 2 ** 53)],
               "scanned_at digits": [((*a, "scanned_at"), "٢٠٢٦-11-23 03:09 CT")],
               "scanned_at date": [((*T, "durability_min", "scanned_at"), "2026-13-45 99:99 CT")],
               "two names": [(("characters", 1, "display_name"), "Testa Shaman")]}
        bad = {label: changed(ex, *edits) for label, edits in bad.items()}
        for label, doc in bad.items():  # each fits the schema: only the reader refuses it
            self.assertEqual(schema_check.errors_for(doc, schema_check.load_schema(SCHEMA)), [], label)
        self.refused(bad)
        fine = changed(ex, ((*a, "entries"), [{"attunement": f"k{i:02d}", "stops": ["q1"] * 64} for i in range(32)]),
                       ((*r, "runs"), [run("Spire", 1795390000 + i, 1795400000) for i in range(64)]),
                       ((*T, "durability_min", "fraction"), 1), ((*T, "bags", "free"), 68))
        self.assertEqual(len(rx.read(fine)), 2)  # every limit and bound is inclusive

    def test_values_a_validator_cannot_print_are_refused_by_either_validator(self):
        deep = "x"
        for _ in range(100000):
            deep = [deep]
        r = (*T, "instance_runs", "runs", 0)
        docs = [changed(example(), (path, value)) for path, value in (
            ((*r, "xp"), 10 ** 5000), ((*T, "durability_min", "fraction"), 10 ** 5000), ((*T, "display_name"), deep),
            (("schema_version",), 10 ** 5000))]
        for hidden in ({}, {"jsonschema": None}):  # jsonschema when installed, then the stdlib fallback
            with unittest.mock.patch.dict(sys.modules, hidden):
                self.refused({f"fallback={bool(hidden)} {i}": doc for i, doc in enumerate(docs)})

    def test_errors_name_no_character(self):
        with self.assertRaises(rx.CooldownsError) as caught:
            rx.read(changed(example(), (("schema_version",), 2)))
        self.assertIn("schema_version 1", str(caught.exception))
        who = "Zyxquorn Qel"
        for edits in ([((*T, "display_name"), who), ((*T, "bags", "free"), 99)],
                      [((*T, "display_name"), who), (("characters", 1, "display_name"), who)],
                      [((*T, "display_name"), who), ((*T, "bags"), who)]):
            with self.subTest(edits=edits[-1][0]), self.assertRaises(rx.CooldownsError) as caught:
                rx.read(changed(example(), *edits))
            self.assertNotIn("Zyxquorn", str(caught.exception))


class Builder(Case):
    def test_char_fields_day_gives_its_four_fields_unchanged(self):
        snap = v6_day()
        self.assertEqual((snap["format"], snap["schema_version"]), ("waypoint-daily-snapshot", schema_check.DAILY_VERSION))
        doc = rx.build(snap, STAMP)
        self.assertEqual(rx.read(rx.dumps(doc)), doc["characters"])
        self.assertEqual([p["display_name"] for p in doc["characters"]], [p["display_name"] for p in snap["characters"]])
        for person, saved in zip(doc["characters"], snap["characters"], strict=True):
            self.assertEqual({k: person[k] for k in FIELDS}, {k: saved[k] for k in FIELDS})
        testa, testo = doc["characters"]
        self.assertEqual((testa["durability_min"]["fraction"], testa["bags"]["free"], testa["bags"]["total"]), (0.83, 29, 68))
        steps = testa["attune_guide_steps_raw"]
        self.assertEqual((steps["status"], [len(e["stops"]) for e in steps["entries"]]), ("unverified", [3, 0, 4]))
        self.assertEqual([run["left"] is None for run in testa["instance_runs"]["runs"]], [False, True])
        self.assertEqual([testo[k] for k in FIELDS], [None] * 4)  # no sources: unknown, never 0 or []

    def test_output_holds_only_contract_keys(self):
        snap, cd = v6_day(), {"spell_id": 17187, "item_id": None, "name": "Transmute: Arcanite", "shared_group": None,
                              "ready_at": 0, "ready_at_ct": None, "dur": None, "source": "Mastercraft",
                              "scanned_at": None, "time_basis": "character_updated"}
        for person in snap["characters"]:  # the v6 keys the file must not carry, valid so the day is still v6
            person |= {"guild": "Example Guild Placeholder", "cooldowns": [cd], "surname": "Player-0000-0000C0F1"}
        self.assertEqual(schema_check.errors_for(snap, schema_check.load_schema(schema_check.DAILY_SCHEMA)), [])
        raw = rx.dumps(rx.build(snap, STAMP))
        doc = json.loads(raw)
        self.assertEqual(list(doc), ["format", "schema_version", "generated_by", "generated_at", "characters"])
        self.assertEqual({tuple(p) for p in doc["characters"]}, {("display_name", *FIELDS)})
        for text in (b"guild", b"Guild", b"Player-", b"slug", b"testa-shaman", b"missing", b"cooldown", b"Transmute",
                     b"done", b"remaining", b"percent", b"progress"):
            self.assertNotIn(text, raw)

    def test_display_name_fallback_and_refusals(self):
        snap = changed(v6_day(), (("characters", 1, "display_name"), None))
        self.assertEqual(rx.build(snap, STAMP)["characters"][1]["display_name"], "Testo Druid")  # name + surname
        bad = {"neither": [(("characters", 1, "name"), None)],
               "all empty": [(("characters", 1, "name"), ""), (("characters", 1, "surname"), "")],  # "" is refused
               "twice": [(("characters", 1, "display_name"), "Testa Shaman")]}
        for key in ("name", "display_name", *FIELDS):  # v6 requires them: missing is invalid, never unknown
            bad[f"no {key}"] = [(("characters", 0, key), DROP)]
        for label, edits in bad.items():
            with self.subTest(label), self.assertRaises(rx.CooldownsError) as caught:
                rx.build(changed(snap, *edits), STAMP)
            self.assertNotIn("Testa", str(caught.exception))

    def test_same_name_null_display_name_different_surnames(self):
        doc = rx.build(goldfix_day("North", "South"), STAMP)  # the real-data shape: one name, surnames differ
        self.assertEqual([p["display_name"] for p in doc["characters"]], ["Goldfix North", "Goldfix South"])
        self.assertEqual(rx.read(rx.dumps(doc)), doc["characters"])
        self.assertEqual(rx.build(goldfix_day("South", "North"), STAMP)["characters"][0]["display_name"],
                         "Goldfix South")  # snapshot order
        for person, saved in zip(doc["characters"], v6_day()["characters"], strict=True):
            self.assertEqual({k: person[k] for k in FIELDS}, {k: saved[k] for k in FIELDS})

    def test_same_name_same_surname_still_refused(self):
        for snap in (goldfix_day("North", "North"), goldfix_day("", ""),
                     changed(goldfix_day("North", "South"), ((*T, "display_name"), "Goldfix South"))):
            with self.assertRaises(rx.CooldownsError) as caught:
                rx.build(snap, STAMP)
            self.assertEqual(str(caught.exception),
                             "two characters have the same display_name (the App joins on it): the file is refused")

    def test_saved_display_name_wins_and_edge_surnames(self):
        snap = changed(goldfix_day("North", "South"), ((*T, "display_name"), "Test Placeholder"))
        self.assertEqual([p["display_name"] for p in rx.build(snap, STAMP)["characters"]],
                         ["Test Placeholder", "Goldfix South"])
        snap = changed(goldfix_day("", "South"), (("characters", 1, "display_name"), "Test South"))
        self.assertEqual([p["display_name"] for p in rx.build(snap, STAMP)["characters"]], ["Goldfix", "Test South"])
        snap = changed(goldfix_day("North", "South"), ((*T, "name"), ""))  # v6 allows name "": the rule, no extra gate
        self.assertEqual([p["display_name"] for p in rx.build(snap, STAMP)["characters"]], ["North", "Goldfix South"])
        for person, want in (({"name": "Goldfix", "display_name": None}, "Goldfix"),  # no surname key: no KeyError
                             ({"name": "Goldfix", "display_name": None, "surname": None}, "Goldfix"),
                             ({"name": "Goldfix", "display_name": None, "surname": 7}, "Goldfix"),
                             ({"name": "Goldfix", "display_name": "", "surname": "North"}, "Goldfix North"),
                             ({"name": "", "display_name": None, "surname": "North"}, "North"),  # as saved
                             ({"name": "", "display_name": None, "surname": ""}, ""),
                             ({"name": "göldfix", "display_name": None, "surname": " north "}, "göldfix  north ")):
            with self.subTest(person=person):
                self.assertEqual(importlib.import_module("waypoint.display_name").display_name(person), want)  # no trim

    def test_only_a_v6_day_is_read(self):
        day, bare = v6_day(), {"format": "waypoint-daily-snapshot", "schema_version": 6, "characters": []}
        with self.assertRaises(rx.CooldownsError) as caught:  # the whole day fits the v6 schema, not only the 4 fields
            rx.build(bare, STAMP)
        self.assertIn("not a valid waypoint-daily-snapshot v6 file", str(caught.exception))
        with self.assertRaises(rx.CooldownsError) as caught:
            rx.build(day | {"schema_version": 5}, STAMP)
        self.assertTrue({"v5", "v6"} <= set(str(caught.exception).replace(",", " ").split()), caught.exception)
        for i, snap in enumerate((day | {"schema_version": 4}, day | {"schema_version": 7}, day | {"schema_version": True},
                                  day | {"schema_version": "6"}, day | {"schema_version": 10 ** 5000}, day | {"format": "x"},
                                  day | {"characters": None}, day | {"characters": ["x"]}, [], None,
                                  changed(day, ((*T, "bags", "free"), 99)), changed(day, ((*T, "durability_min"), 0)),
                                  changed(day, ((*T, "instance_runs", "runs", 0, "name"), "Spire \ud800")),
                                  bare, changed(day, (("date",), DROP)), day | {"extra": 1},
                                  changed(day, ((*T, "level"), "60")), changed(day, (("ah_writs",), 10 ** 5000)))):
            with self.subTest(i), self.assertRaises(rx.CooldownsError):  # refused, never repaired
                rx.dumps(rx.build(snap, STAMP))
        for stamp in ("2026-02-30T00:00:00Z", "2026-12-07T15:00:00+00:00", "", None, "1969-12-31T23:59:59Z",
                      "2106-02-07T06:28:16Z"):
            with self.subTest(stamp=stamp), self.assertRaises(rx.CooldownsError):
                rx.build(day, stamp)

    def test_deterministic_and_pure(self):
        snap, before = v6_day(), v6_day()
        first = rx.dumps(rx.build(snap, STAMP))
        doc = rx.build(snap, STAMP)
        doc["characters"][0]["bags"]["free"] = 0  # the output shares nothing with the input
        self.assertEqual((snap, rx.dumps(rx.build(before, STAMP))), (before, first))
        self.assertEqual((rx.dumps(json.loads(first)), b"\r" in first), (first, False))


class Export(Case):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def run_export(self, snap, stamp=STAMP):
        path = os.path.join(self.tmp, "snap.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(snap if isinstance(snap, str) else json.dumps(snap))
        return subprocess.run([sys.executable, "-B", SCRIPT, "--snapshot", path, "--root", self.tmp,
                               "--generated-at", stamp], capture_output=True, text=True, timeout=60)

    def test_writes_outbox_file_and_rerun_is_identical(self):
        for stamp, day in ((STAMP, "2026-12-07"), ("2026-12-08T03:00:00Z", "2026-12-07")):  # 9 PM CT: previous CT day
            with self.subTest(stamp=stamp):
                first = self.run_export(v6_day(), stamp)
                self.assertEqual(first.returncode, 0, first.stderr)
                folder = os.path.join(self.tmp, "exchange", "outbox", day)
                out = os.path.join(folder, f"raid-readiness-{day}.json")
                written = load(out)
                self.assertEqual(written, rx.dumps(rx.build(v6_day(), stamp)))
                self.assertEqual(self.run_export(v6_day(), stamp).returncode, 0)
                self.assertEqual((load(out), os.listdir(folder)), (written, [os.path.basename(out)]))

    def test_same_name_characters_export_exit_0(self):
        done = self.run_export(goldfix_day("North", "South"))
        self.assertEqual(done.returncode, 0, done.stderr)
        out = os.path.join(self.tmp, "exchange", "outbox", "2026-12-07", "raid-readiness-2026-12-07.json")
        self.assertEqual([p["display_name"] for p in rx.read(load(out))], ["Goldfix North", "Goldfix South"])

    def test_invalid_input_exits_2_one_name_free_line(self):
        who = "Zyxquorn Qel"
        two = changed(v6_day(), ((*T, "display_name"), who), (("characters", 1, "display_name"), who))
        cases = [(changed(v6_day(), (("schema_version",), 5)), STAMP), ("{not json", STAMP), (two, STAMP),
                 (changed(v6_day(), ((*T, "display_name"), who), ((*T, "bags", "free"), 99)), STAMP),
                 (json.dumps(changed(v6_day(), ((*T, "display_name"), who))).replace("48210", "9" * 5000), STAMP),
                 ("[" * 200000, STAMP), (v6_day(), "0001-01-01T00:00:00Z")]
        for i, (snap, stamp) in enumerate(cases):
            with self.subTest(i):
                done = self.run_export(snap, stamp)
                self.assertEqual((done.returncode, len(done.stderr.splitlines())), (2, 1), done.stderr)
                self.assertTrue(done.stderr.startswith("raid_readiness_export: FAILED: "), done.stderr)
                for text in ("Zyxquorn", "Testa", self.tmp):
                    self.assertNotIn(text, done.stderr + done.stdout)
                self.assertFalse(os.path.exists(os.path.join(self.tmp, "exchange")))
        self.assertIn("v5", self.run_export(cases[0][0]).stderr)

    def test_empty_options_and_a_malformed_day_exit_2(self):
        path = os.path.join(self.tmp, "snap.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(v6_day(), fh)
        bare = os.path.join(self.tmp, "bare.json")
        with open(bare, "w", encoding="utf-8") as fh:
            json.dump({"format": "waypoint-daily-snapshot", "schema_version": 6, "characters": []}, fh)
        for args in (["--snapshot", path, "--root", self.tmp, "--generated-at", ""],  # never read as "now"
                     ["--snapshot", path, "--root", self.tmp, "--generated-at", " "],
                     ["--snapshot", path, "--root", "", "--generated-at", STAMP],  # never the cwd
                     ["--snapshot", "", "--root", self.tmp], ["--snapshot", bare, "--root", self.tmp]):
            with self.subTest(args=args[1::2]):
                done = subprocess.run([sys.executable, "-B", SCRIPT, *args], capture_output=True, text=True,
                                      timeout=60, cwd=self.tmp)
                self.assertEqual((done.returncode, len(done.stderr.splitlines()), done.stdout), (2, 1, ""), done.stderr)
                self.assertNotIn(self.tmp, done.stderr)
                self.assertFalse(os.path.exists(os.path.join(self.tmp, "exchange")))

    def test_snapshot_over_the_byte_cap_is_refused_unread(self):
        spec = importlib.util.spec_from_file_location("raid_readiness_export", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        path = os.path.join(self.tmp, "snap.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(v6_day(), fh)
        with unittest.mock.patch.object(module, "MAX_BYTES", 100), self.assertRaises(rx.CooldownsError):
            module.export(path, self.tmp, STAMP)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "exchange")))


class Contract(Case):
    def test_block_defs_are_v6s(self):
        new, v6 = schema_check.load_schema(SCHEMA), schema_check.load_schema("v6/daily-snapshot.schema.json")
        for name in (*FIELDS, "instance_run", "ct_time"):
            self.assertEqual(new["$defs"][name], v6["$defs"][name], name)
        self.assertEqual(new["$defs"]["attune_guide_steps_raw"]["description"], DESCRIPTION)
        self.assertEqual((new["properties"]["format"]["const"], new["properties"]["schema_version"]["const"]),
                         ("raid-readiness", 1))
        self.assertTrue(new["$id"].endswith("/" + SCHEMA_SRC))
        t008 = schema_check.load_schema("v1/raid-readiness.schema.json")  # the box report keeps its own format
        self.assertEqual(t008["properties"]["format"]["const"], "waypoint-raid-readiness")

    def test_repo_example_is_builder_output(self):
        raw = load(os.path.join(ROOT, EXAMPLE_SRC))
        self.assertEqual((json.loads(raw), b"\r" in raw), (rx.build(v6_day(), STAMP), False))

    def test_vendor_set_pair_no_name_scan_and_docs(self):
        with open(os.path.join(ROOT, "contract", "vendor-set.json"), encoding="utf-8") as fh:
            manifest = json.load(fh)
        files = {f["source"]: f["vendor"] for f in manifest["files"]}
        self.assertEqual((files.get(SCHEMA_SRC), files.get(EXAMPLE_SRC)),
                         ("raid-readiness.schema.json", "examples/raid-readiness.json"))
        hidden = {n["source"] for n in manifest["not_vendored"]}
        self.assertTrue({"contract/v1/raid-readiness.schema.json", "contract/v6/daily-snapshot.schema.json"} <= hidden)
        self.assertTrue({SCHEMA_SRC, EXAMPLE_SRC} <= names.vendor_set_sources())
        for rel in (SCHEMA_SRC, EXAMPLE_SRC):
            text = load(os.path.join(ROOT, rel)).decode("utf-8")
            self.assertFalse(names.hits(text) or names.personal_hits(text), rel)
        for rel in ("exchange/README.md", "docs/contract-digest.md"):
            self.assertIn("raid_readiness_export.py", load(os.path.join(ROOT, rel)).decode("utf-8"), rel)


if __name__ == "__main__":
    unittest.main()
