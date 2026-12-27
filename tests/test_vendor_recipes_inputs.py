"""KGD-vendor-recipes-inputs-v1 (LED-48, Ring 1 Coach, D-035, slice 1 of 2): scripts/vendor_recipes_inputs.py, the strict
QuestieDB catalog loader (Table K) and the summary-confirmed Armory pull loader (Table P). Synthetic names only
(Synthcloth, Synthvendor, Synthzone, synth-alt); temp dirs; no network, no clock."""
import ast, copy, importlib.util, json, os, shutil, sys, tempfile, unittest, zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, ROOT, os.path.join(ROOT, "scripts")]
from waypoint import guarded_fs, questie_recipes  # noqa: E402
try:
    import vendor_recipes_inputs as vri  # noqa: E402
except ImportError:  # tests first: absent at the base commit
    vri = None

MODULE = os.path.join(ROOT, "scripts", "vendor_recipes_inputs.py")
SLUG, DAY, PIN = "synth-alt", "2026-12-27", questie_recipes.PIN
BAD_SLUG, BAD_FOLDER = "alt is not a lowercase slug", "pull folder missing or not a dated folder"
BAD_SUMMARY, BAD_PROFS = "pull summary unreadable or wrong shape", "professions unreadable or wrong shape"
BAD_CATALOG = "catalog unreadable or wrong format"
BAD_PIN = "catalog is not from a pinned QuestieDB commit with a recorded date"
MESSAGES = {BAD_SLUG, BAD_FOLDER, BAD_SUMMARY, BAD_PROFS, BAD_CATALOG, BAD_PIN}
P3, P5, P6 = "the pull has no summary", "the alt is not in this pull's summary", "the alt's profile was not pulled"
P7, P8 = "the professions fetch did not succeed in this pull", "the professions response was not usable"
P9, NO_LIST = "the professions file is missing", "the pull has no known-recipe list for it"
WRONG = (None, True, 0, -1, 1.5, "", "x", [], {})
OLD = 978307200  # 2001-01-01: file times in another year


def vendor(npc="Synthvendor A", faction="AH", x=40.5, y=60):
    return {"npc_id": 1, "npc": npc, "level": [50, 50], "zone": "Synthzone", "x": x, "y": y, "faction": faction}


def recipe(item_id, name, vendors, profession="Tailoring"):
    return {"item_id": item_id, "spell_id": item_id + 100, "item": "Pattern: " + name, "recipe": name, "profession": profession,
            "vendors": vendors}


def catalog_doc():
    return {"format": "questie-recipe-sources", "schema_version": 1, "pin": PIN, "recipes": [
        recipe(101, "Synthcloth Robe", [vendor("Synthvendor A", "A"), vendor("Synthvendor H", "H", None, None)]),
        recipe(102, "Synthcloth Boots", [vendor()]), recipe(103, "synthcloth boots ", []),
        recipe(104, "Enchant Synth", [vendor(faction=None, x=-1)], "Enchanting")]}


def summary_doc(stamp="2026-12-27 01:00:00"):
    return {"pulled_at_ct": stamp, "guild": None, "characters": {SLUG: {
        "name": "Synth", "owner": "owner", "statuses": {"profile": 200, "professions": 200}, "professions": []}}}


def profs_doc():
    return {"primaries": [{"profession": {"name": "Tailoring", "id": 197}, "skill_points": 300,
                           "tiers": [{"known_recipes": [{"name": "Synthcloth Robe", "id": 104}]}]}], "secondaries": None}


def paths(doc, at=()):
    yield at
    items = doc.items() if isinstance(doc, dict) else enumerate(doc) if isinstance(doc, list) else ()
    for key, value in items:
        yield from paths(value, at + (key,))


def mutations(doc):
    """(path, mutated copy) for each key deleted and each value replaced by each WRONG value."""
    for at in paths(doc):
        if not at:
            continue
        for new in (("delete",) if isinstance(at[-1], str) else ()) + WRONG:
            out = copy.deepcopy(doc)
            parent = out
            for key in at[:-1]:
                parent = parent[key]
            if new == "delete":
                del parent[at[-1]]
            else:
                parent[at[-1]] = new
            yield at, new, out


def confirmed(summary):
    entry = summary.get("characters", {}).get(SLUG) if isinstance(summary.get("characters"), dict) else None
    st = entry.get("statuses") if isinstance(entry, dict) else None
    return (isinstance(entry, dict) and "why" not in entry and isinstance(st, dict) and type(st.get("professions")) is int
            and st["professions"] == 200 and isinstance(entry.get("professions"), list))


@unittest.skipIf(vri is None, "scripts/vendor_recipes_inputs.py not written yet")
class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.day = os.path.join(self.tmp, DAY)
        os.makedirs(os.path.join(self.day, SLUG))

    def put(self, path, doc):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(doc if isinstance(doc, bytes) else json.dumps(doc).encode())
        return path

    def pull(self, summary=None, profs=None):
        if summary is not False:
            self.put(os.path.join(self.day, "summary.json"), summary_doc() if summary is None else summary)
        if profs is not False:
            self.put(os.path.join(self.day, SLUG, "professions.json"), profs_doc() if profs is None else profs)
        return vri.load_pull(self.day, SLUG)

    def catalog(self, doc=None, **kw):
        return vri.load_catalog(self.put(os.path.join(self.tmp, "recipe-sources.json"), catalog_doc() if doc is None else doc), **kw)

    def refused(self, message, fn, *args, **kw):
        with self.assertRaises(vri.InputError) as cm:
            fn(*args, **kw)
        self.assertEqual(str(cm.exception), message)
        self.assertEqual(cm.exception.args, (message,))
        return cm.exception

    def opened(self):
        seen, real = [], guarded_fs.open
        return seen, mock.patch.object(guarded_fs, "open", lambda p, *a, **k: seen.append(os.fspath(p)) or real(p, *a, **k))

    def unavailable(self, got, reason):
        self.assertIsNone(got.observed_at)
        self.assertEqual(dict(got.professions), {p: vri.Known("unavailable", None, reason) for p in vri.PROFESSIONS})


class Interface(Base):
    def test_a1_scope_no_cli_nothing_printed_not_bundled_no_raw_reads(self):
        with open(MODULE, encoding="utf-8") as fh:
            text = fh.read()
        tree = ast.parse(text)
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        defs = {n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
        mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertFalse({"print", "__name__", "open", "input", "exec", "eval"} & names)
        self.assertFalse({"main", "pc_main"} & defs)
        self.assertLessEqual(mods, {"__future__", "dataclasses", "datetime", "json", "math", "os", "re", "sys", "types",
                                    "typing", "waypoint", "zoneinfo"})
        from test_no_raw_fs import lint_source
        self.assertEqual(dict(lint_source(text,"scripts/vendor_recipes_inputs.py")), {})
        with zipfile.ZipFile(os.path.join(ROOT, "dist-pc", "waypoint-pc.zip")) as zf:
            self.assertFalse([n for n in zf.namelist() if "vendor_recipes_inputs" in n])
        self.assertEqual(set(vri.MESSAGES), MESSAGES)
        self.assertEqual((vri.PROFESSIONS, vri.FACTION_UNKNOWN), (("Tailoring", "Enchanting"), " (vendor faction unknown)"))
        self.assertTrue(issubclass(vri.InputError, Exception) and not issubclass(vri.InputError, guarded_fs.CredentialPathDenied))

    def test_reads_each_file_once_through_guarded_fs_and_a_denial_propagates(self):
        seen, spy = self.opened()
        with spy:
            got, cat = self.pull(), self.catalog()
        self.assertEqual(sorted(seen), sorted([os.path.join(self.day, "summary.json"), os.path.join(self.day, SLUG, "professions.json"),
                                               os.path.join(self.tmp, "recipe-sources.json")]))
        self.assertEqual((got.professions["Tailoring"].state, len(cat.rows)), ("known", 4))
        denied = self.put(os.path.join(self.tmp, ".codex", "recipe-sources.json"), catalog_doc())
        with self.assertRaises(guarded_fs.CredentialPathDenied) as cm:
            vri.load_catalog(denied)
        self.assertNotIsInstance(cm.exception, vri.InputError)
        self.assertNotIn(self.tmp, str(cm.exception))


class PullTable(Base):
    def test_a2_same_day_retries_through_real_blizzard_pull(self):
        spec = importlib.util.spec_from_file_location("bp_vri", os.path.join(ROOT, "scripts", "blizzard_pull.py"))
        bp = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bp)
        body = lambda *names: {"primaries": [{"profession": {"name": "Tailoring", "id": 197}, "tiers": [  # noqa: E731
            {"tier": {"name": "Synth Tier"}, "known_recipes": [{"name": n, "id": i} for i, n in enumerate(names)]}]}]}
        runs = (("2026-12-27 01:00:00", 200, body("Synthcloth Robe"), "2026-12-27T07:00:00Z", None, {"Synthcloth Robe"}),
                ("2026-12-27 01:10:00", 500, {"code": 500}, None, P7, None), ("2026-12-27 01:20:00", 200, None, None, P8, None),
                ("2026-12-27 01:30:00", 200, body("Synthcloth Boots"), "2026-12-27T07:30:00Z", None, {"Synthcloth Boots"}))
        for stamp, status, prof_body, want, reason, names in runs:
            def get(path, ns, **params):
                if path.endswith("/professions"):
                    return status, prof_body, None
                return 200, {"id": 7, "name": "Synth", "surname": "Alt", "level": 60}, None
            with mock.patch.object(bp, "get", get):
                st, docs = bp.pull_char(SLUG, self.day, subdocs=["professions"])
            summ = bp.summarize(docs, {})
            summ["statuses"], summ["owner"] = docs["_statuses"], "owner"
            bp._write_json(os.path.join(self.day, "summary.json"), {"pulled_at_ct": stamp, "guild": None,
                                                                     "characters": {SLUG: summ}}, "raw output")
            got = vri.load_pull(self.day, SLUG)
            with self.subTest(stamp=stamp):
                self.assertEqual((st, got.day, got.observed_at), (200, DAY, want))
                if reason:
                    self.unavailable(got, reason)
                    with open(os.path.join(self.day, SLUG, "professions.json"), encoding="utf-8") as fh:
                        self.assertIn("Synthcloth Robe", fh.read())  # run 1's file is still there, and not returned
                else:
                    self.assertEqual(got.professions["Tailoring"], vri.Known("known", frozenset(names), None))
                    self.assertEqual(got.professions["Enchanting"], vri.Known("not_learned", frozenset(), None))

    def test_a3_unconfirmed_summaries_never_open_the_professions_file(self):
        def entry(**kw):
            doc = summary_doc()
            doc["characters"][SLUG].update(kw)
            return doc
        statuses = [{"profile": 200}] + [{"professions": v} for v in (404, 0, "200", 200.0, True)] + [None, "200"]
        cases = [(False, P3), ({**summary_doc(), "characters": {"synth-other": {}}}, P5), (entry(why="error", status=500), P6),
                 (entry(why=None), P6)] + [(entry(statuses=s), P7) for s in statuses]
        cases += [(entry(professions=v), P8) for v in (None, {}, "text", 3)]
        for summary, reason in cases:
            with self.subTest(reason=reason, summary=summary and summary["characters"]):
                shutil.rmtree(self.day)
                os.makedirs(self.day)
                seen, spy = self.opened()
                with spy:
                    got = self.pull(summary, b"{older, not json")
                self.unavailable(got, reason)
                self.assertEqual(got.day, DAY)
                self.assertEqual(seen, [os.path.join(self.day, "summary.json")])

    def test_a4_summary_unreadable_or_wrong_shape(self):
        def doc(**kw):
            d = summary_doc()
            d.update(kw)
            return d
        bad = [b"{", b"", b"\xff\xfe\x00", b"[]", b'"x"', b"[" * 100000, doc(characters=[]), doc(characters=None),
               {k: v for k, v in summary_doc().items() if k != "pulled_at_ct"}, {k: v for k, v in summary_doc().items() if k != "characters"}]
        bad += [doc(pulled_at_ct=v) for v in (None, 1, True, "2026-12-27T01:00:00", "2026-12-27 01:00", "2026-02-30 01:00:00",
                                               "2026-12-27 24:00:00", "\u0662\u0660\u0662\u0666-12-27 01:00:00",
                                               " 2026-12-27 01:00:00", "2026-12-27 01:00:00\n", "9999-12-31 23:30:00")]
        bad += [doc(characters={SLUG: v}) for v in (None, [], "x", 200)]
        for summary in bad:
            with self.subTest(summary=str(summary)[:60]):
                self.assertNotIn(self.tmp, str(self.refused(BAD_SUMMARY, self.pull, summary, b"{not json")))
        with mock.patch.dict(vri.CAPS, summary=50):
            self.refused(BAD_SUMMARY, self.pull, summary_doc())
        os.makedirs(os.path.join(self.tmp, "x", DAY, "summary.json"))  # a folder, not a file
        self.refused(BAD_SUMMARY, vri.load_pull, os.path.join(self.tmp, "x", DAY), SLUG)

    def test_a5_times_from_pulled_at_ct_only(self):
        for stamp, want in (("2026-12-27 01:00:00", "2026-12-27T07:00:00Z"), ("2026-07-04 12:00:00", "2026-07-04T17:00:00Z"),
                            ("2026-11-01 01:30:00", "2026-11-01T06:30:00Z"), ("2026-11-01 02:30:00", "2026-11-01T08:30:00Z"),
                            ("0001-01-01 00:00:00", "0001-01-01T05:50:36Z")):
            with self.subTest(stamp=stamp):
                got = self.pull(summary_doc(stamp))
                for top, _, files in os.walk(self.tmp):
                    for f in files + [""]:
                        os.utime(os.path.join(top, f), (OLD, OLD))
                self.assertEqual((got.observed_at, vri.load_pull(self.day, SLUG).observed_at), (want, want))
        other = os.path.join(self.tmp, "2020-01-01")
        self.pull()
        shutil.copytree(self.day, other)
        got = vri.load_pull(other + os.sep, SLUG)
        self.assertEqual((got.day, got.observed_at), ("2020-01-01", "2026-12-27T07:00:00Z"))

    def test_a6_professions_file_missing_or_wrong_shape(self):
        self.unavailable(self.pull(profs=False), P9)
        shutil.rmtree(os.path.join(self.day, SLUG))
        self.unavailable(self.pull(profs=False), P9)
        tail = {"profession": {"name": "Tailoring"}}
        bad = [b"x", b"", b"[]", [], "x", {"primaries": {}}, {"primaries": "x"}, {"primaries": [1]}, {"secondaries": [None]},
               {"primaries": [{}]}, {"primaries": [{"profession": {}}]}, {"primaries": [{"profession": {"name": 5}}]},
               {"primaries": [{"profession": "Tailoring"}]}, {"primaries": [tail], "secondaries": [tail]},
               {"primaries": [tail, {"profession": {"name": "tailoring "}}]}, {"primaries": [dict(tail, tiers={})]},
               {"primaries": [dict(tail, tiers=[1])]}, {"primaries": [dict(tail, tiers=[None])]},
               {"primaries": [dict(tail, known_recipes={})]}, {"primaries": [dict(tail, known_recipes=[1])]},
               {"primaries": [dict(tail, tiers=[{"known_recipes": [{"id": 1}]}])]},
               {"primaries": [dict(tail, known_recipes=[{"name": "  "}])]}, {"primaries": [dict(tail, known_recipes=[{"name": 5}])]},
               {"primaries": [{"profession": {"name": "Synthsmithing"}, "tiers": "x"}]}]
        for profs in bad:
            with self.subTest(profs=profs):
                self.assertNotIn(self.tmp, str(self.refused(BAD_PROFS, self.pull, None, profs)))
        with mock.patch.dict(vri.CAPS, professions=20):
            self.refused(BAD_PROFS, self.pull, None, profs_doc())
        os.remove(os.path.join(self.day, SLUG, "professions.json"))
        os.makedirs(os.path.join(self.day, SLUG, "professions.json"))
        self.refused(BAD_PROFS, vri.load_pull, self.day, SLUG)

    def test_a7_not_learned_unavailable_and_empty_are_three_results(self):
        lists = {"profession": {"name": "Tailoring"}, "known_recipes": [{"name": "Synthcloth Robe"}],
                 "tiers": [{"known_recipes": [{"name": "Synthcloth Boots"}, {"name": "Synthcloth Robe"}]}, {"known_recipes": None},
                           {}, {"known_recipes": [{"name": "Synthcloth Hat"}]}]}
        got = self.pull(profs={"primaries": [lists, {"profession": {"name": "Synthsmithing"}}],
                               "secondaries": [{"profession": {"name": "Enchanting"}, "known_recipes": None, "tiers": [{}]}]})
        self.assertEqual(got.observed_at, "2026-12-27T07:00:00Z")
        self.assertEqual(got.professions["Tailoring"], vri.Known("known", frozenset({"Synthcloth Robe", "Synthcloth Boots", "Synthcloth Hat"})))
        self.assertEqual(got.professions["Enchanting"], vri.Known("unavailable", None, NO_LIST))
        results = {self.pull(profs=p).professions["Enchanting"] for p in (
            {}, {"primaries": None, "secondaries": [{"profession": {"name": "Enchanting"}}]},
            {"secondaries": [{"profession": {"name": "Enchanting"}, "tiers": [{"known_recipes": []}]}]})}
        self.assertEqual(results, {vri.Known("not_learned", frozenset(), None), vri.Known("unavailable", None, NO_LIST),
                                   vri.Known("known", frozenset(), None)})

    def test_a14_slug_and_folder_refused_before_any_read(self):
        self.pull()
        latest = os.path.join(self.tmp, "latest")
        shutil.copytree(self.day, latest)
        shutil.copytree(self.day, os.path.join(self.tmp, "2026-13-40"))
        boom = mock.Mock(side_effect=AssertionError("read"))
        with mock.patch.object(guarded_fs, "open", boom), mock.patch.object(guarded_fs, "isdir", boom):
            for slug in ("../x", "A-b", "", "a--b", "-a", "a-", "a_b", "a b", "\u00e9", "synth-alt\n", 5, None, b"synth-alt"):
                with self.subTest(slug=slug):
                    self.refused(BAD_SLUG, vri.load_pull, self.day, slug)
        seen, spy = self.opened()
        with spy:
            for folder in (latest, os.path.join(self.tmp, "2026-13-40"), os.path.join(self.tmp, "2026-12-28"),
                           os.path.join(self.day, "summary.json"), self.tmp):
                with self.subTest(folder=os.path.basename(folder)):
                    self.assertNotIn(self.tmp, str(self.refused(BAD_FOLDER, vri.load_pull, folder, SLUG)))
        self.assertEqual(seen, [])


class CatalogTable(Base):
    def test_a8_top_level_keys_and_pin(self):
        good = catalog_doc()
        bad = [b"{", b"", b"[]", b"null", b"\xff"] + [{k: v for k, v in good.items() if k != key} for key in good]
        bad += [dict(good, format=v) for v in ("other", None, 1)] + [dict(good, schema_version=v) for v in (True, 1.0, "1", 2, None)]
        bad += [dict(good, pin=v) for v in (None, 5, [PIN])] + [dict(good, recipes=v) for v in ({}, None, "x")]
        for doc in bad:
            with self.subTest(doc=str(doc)[:50]):
                self.refused(BAD_CATALOG, self.catalog, doc)
        self.refused(BAD_CATALOG, vri.load_catalog, os.path.join(self.tmp, "absent.json"))
        with mock.patch.dict(vri.CAPS, catalog=100):
            self.refused(BAD_CATALOG, self.catalog)
        for doc, pins in ((dict(good, pin="0" * 40), vri.PIN_DATES), (dict(good, pin=PIN[:7]), vri.PIN_DATES),
                          (good, {PIN: "2026-13-01"}), (good, {PIN: None}), (good, {}), (good, {PIN: "2026-12-10T00:00:00Z"})):
            with self.subTest(pins=pins):
                self.assertNotIn(self.tmp, str(self.refused(BAD_PIN, self.catalog, doc, pin_dates=pins)))
        self.assertEqual(self.catalog(dict(good, recipes=[]), pin_dates={PIN: "2026-12-11"}).as_of, "2026-12-11T00:00:00Z")

    def test_a9_recipe_and_vendor_shape(self):
        def edit(fn):
            doc = catalog_doc()
            fn(doc["recipes"][0], doc["recipes"][0]["vendors"][0])
            return doc
        cases = [(k, val) for k in ("item_id", "recipe", "profession", "vendors") for val in ("delete", None, [], {})
                 if (k, val) != ("vendors", [])]  # no vendor rows is valid (K8 counts such a recipe)
        cases += [("item_id", v) for v in (True, 0, -1, "101", 101.0)] + [("recipe", v) for v in ("", "  ", 5)]
        cases += [("profession", v) for v in ("Cooking", "tailoring", 5)] + [("vendors", v) for v in ("x", 5)]
        docs = [edit(lambda r, v, k=k, val=val: r.pop(k) if val == "delete" else r.update({k: val})) for k, val in cases]
        cases = [(k, "delete") for k in ("faction", "x", "y", "npc", "zone")] + [("faction", v) for v in (5, [], {}, True)]
        cases += [(k, v) for k in ("x", "y") for v in ("1", True, [], {})] + [(k, v) for k in ("npc", "zone") for v in (None, 5, [])]
        docs += [edit(lambda r, v, k=k, val=val: v.pop(k) if val == "delete" else v.update({k: val})) for k, val in cases]
        for bad_row in (5, None, "x", []):
            docs.append(edit(lambda r, v, b=bad_row: r["vendors"].append(b)))
            docs.append(dict(catalog_doc(), recipes=catalog_doc()["recipes"] + [bad_row]))
        docs.append(dict(catalog_doc(), recipes=catalog_doc()["recipes"] + [recipe(101, "Synthcloth Cape", [])]))
        for doc in docs:
            with self.subTest(doc=json.dumps(doc["recipes"][0])[:90]):
                self.refused(BAD_CATALOG, self.catalog, doc)

    def test_a10_factions_and_coordinates(self):
        rows = [vendor("V-A", "A"), vendor("V-H", "H", 0, 100), vendor("V-AH", "AH", None, None), vendor("V-null", None, 50, 50),
                vendor("V-X", "X"), vendor("V-blank", ""), vendor("V-a", "a"), vendor("neg", "A", -1, 5), vendor("big", "A", 100.5, 5),
                vendor("half", "A", 5, None), vendor("inf", "A", float("inf"), 5), vendor("nan", "A", float("nan"), 5),
                vendor("huge", "A", 10 ** 400, 5)]
        cat = self.catalog(dict(catalog_doc(), recipes=[recipe(110, "Synthcloth Vest", rows)]))
        got = {r.vendor_name: (r.faction, r.coords, r.source) for r in cat.rows}
        src = cat.source
        self.assertEqual(cat.dropped, 3)
        self.assertEqual(got, {"V-A": ("Alliance", (40.5, 60.0), src), "V-H": ("Horde", (0.0, 100.0), src),
                               "V-AH": ("Neutral", None, src), "V-null": ("Neutral", (50.0, 50.0), src + " (vendor faction unknown)"),
                               **{n: ("Alliance", None, src) for n in ("neg", "big", "half", "inf", "nan", "huge")}})
        self.assertEqual({(r.recipe_id, r.name, r.profession, r.zone, r.min_skill, r.limited_supply, r.observed_at) for r in cat.rows},
                         {(110, "Synthcloth Vest", "Tailoring", "Synthzone", None, False, "2026-12-10T00:00:00Z")})

    def test_a11_shared_names_and_the_join_follows_the_name(self):
        cat = self.catalog()
        self.assertEqual(cat.shared, frozenset({("Tailoring", "synthcloth boots")}))
        got = self.pull()  # the Armory lists Synthcloth Robe under id 104, the catalog's Enchant Synth item id
        self.assertEqual(vri.known_ids(cat, "Tailoring", got.professions["Tailoring"].names), frozenset({101}))
        self.assertEqual(vri.known_ids(cat, "Tailoring", ["SYNTHCLOTH BOOTS", " synthcloth robe ", "Enchant Synth"]), frozenset({101}))
        self.assertEqual(vri.known_ids(cat, "Enchanting", ["enchant synth"]), frozenset({104}))
        self.assertEqual(vri.known_ids(cat, "Enchanting", []), frozenset())
        self.assertEqual(vri.norm("  Stra\u00dfe "), vri.norm("STRASSE"))
        for names in (None, "Synthcloth Robe"):
            with self.assertRaises((TypeError, ValueError)):
                vri.known_ids(cat, "Tailoring", names)

    def test_a12_provenance_from_the_pin_day_only(self):
        self.assertEqual(dict(vri.PIN_DATES), {PIN: "2026-12-10"})
        path = self.put(os.path.join(self.tmp, "recipe-sources.json"), catalog_doc())
        os.utime(path, (OLD, OLD))
        cat = vri.load_catalog(path)
        self.assertEqual(cat.as_of, "2026-12-10T00:00:00Z")
        self.assertIn(PIN[:7], cat.source)
        self.assertNotIn(PIN[:8], cat.source)
        self.assertEqual({(r.source, r.observed_at) for r in cat.rows if r.recipe_id != 104}, {(cat.source, cat.as_of)})
        self.assertEqual(len(cat.rows), 4)


class MutationSweep(Base):
    def check(self, fn, typed):
        try:
            got = fn()
        except vri.InputError as e:
            self.assertIn(str(e), MESSAGES)
            self.assertNotIn(self.tmp, str(e))
            return None
        self.assertIsInstance(got, typed)
        return got

    def test_a13_catalog(self):
        for at, new, doc in mutations(catalog_doc()):
            with self.subTest(at=at, new=new):
                cat = self.check(lambda: self.catalog(doc), vri.Catalog)
                if cat:
                    self.assertTrue(all(r.observed_at == "2026-12-10T00:00:00Z" for r in cat.rows))

    def test_a13_summary(self):
        for at, new, doc in mutations(summary_doc()):
            with self.subTest(at=at, new=new):
                got = self.check(lambda: self.pull(doc), vri.Pull)
                if got and not (isinstance(doc, dict) and confirmed(doc)):
                    self.assertIsNone(got.observed_at)
                    self.assertFalse([k for k in got.professions.values() if k.state != "unavailable"])

    def test_a13_professions(self):
        for at, new, doc in mutations(profs_doc()):
            with self.subTest(at=at, new=new):
                got = self.check(lambda: self.pull(None, doc), vri.Pull)
                if got:
                    self.assertEqual((got.observed_at, set(got.professions)), ("2026-12-27T07:00:00Z", set(vri.PROFESSIONS)))
                    for k in got.professions.values():
                        self.assertIn((k.state, k.names is None, k.reason is None), {
                            ("known", False, True), ("not_learned", False, True), ("unavailable", True, False)})


if __name__ == "__main__":
    unittest.main()
