"""LED-52: the committed roster is a synthetic example; the real one is the gitignored local file.

Also the shared fixture roster: tests that read the real-character fixture saves pin the default roster
to one rebuilt from tests/fixtures/daily_snapshot/full/expected.json (no name is written in this file):
    setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster
"""
import contextlib, hashlib, io, json, os, re, runpy, shutil, sqlite3, subprocess, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from waypoint import roster, schema_check, source_health, tracked_items  # noqa: E402
from _symlinks import require_symlinks  # noqa: E402
import names_lint  # noqa: E402

COMMITTED = os.path.join(ROOT, "config", "tracked_characters.json")
FIX = os.path.join(HERE, "fixtures", "tracked_characters_hygiene")
LOCAL_FIX = os.path.join(FIX, "tracked_characters.local.json")
EXPECTED = os.path.join(HERE, "fixtures", "daily_snapshot", "full", "expected.json")
SYNTHETIC = {"Testa", "Banker", "Testo", "Stale", "Testi", "Nobank", "Testu", "Noinv", "Testn", "Ever"}
WORDS = {"Synthetic", "The", "Placeholder"}  # sentence starts allowed in note / source
DETAILS = (("Shaman", "Dwarf"), ("Priest", "Gnome"), ("Druid", "Night Elf"), ("Hunter", "Skyborne"), ("Paladin", "Human"))


def outside_names(doc):
    """Every name, surname or capitalised word in note / source that is not in the synthetic set."""
    bad = [c[k] for c in doc["characters"] for k in ("name", "surname") if c[k] not in SYNTHETIC]
    texts = [doc.get("source", "")] + [c.get("note", "") for c in doc["characters"]]
    return bad + [w for t in texts for w in re.findall(r"[^\W\d_]+", t) if w[0].isupper() and w not in SYNTHETIC | WORDS]


def all_strings(node):
    """Every string in a JSON document, keys included (the #105 Low: not only capitalised words)."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, (dict, list)):
        for child in [*node, *node.values()] if isinstance(node, dict) else node:
            yield from all_strings(child)


def lint_hits(doc, deny):
    return [(i, d) for i, text in enumerate(all_strings(doc)) for _, d in names_lint.scan_text(text, deny)]


def fixture_characters():
    """((name, surname), ...) the daily-snapshot fixture saves were made with, in roster order."""
    with open(EXPECTED, encoding="utf-8") as fh:
        return tuple(tuple(n.split(" ", 1)) for n in json.load(fh)["tracked_characters_config"]["characters"])


def fixture_roster_path(folder):
    path = os.path.join(folder, "tracked_characters.json")
    chars = [{"name": n, "surname": s, "class": c, "race": r, "faction": "Alliance"}
             for (n, s), (c, r) in zip(fixture_characters(), DETAILS, strict=True)]
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"format": "waypoint-tracked-characters", "schema_version": 1, "owner": "Testowner", "characters": chars}, fh)
    return path


_pins = []


def pin_fixture_roster():
    """setUpModule: the default roster is the fixture one, with or without a real local file."""
    tmp = tempfile.mkdtemp()
    patch = mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", fixture_roster_path(tmp))
    patch.start()
    _pins.append((patch, tmp))


def unpin_fixture_roster():
    patch, tmp = _pins.pop()
    patch.stop()
    shutil.rmtree(tmp)

def ownerless_roster(case):
    """The default roster for this test is the committed one minus its owner (placeholder names only)."""
    path = os.path.join(tempfile.mkdtemp(), "roster.json")
    case.addCleanup(shutil.rmtree, os.path.dirname(path))
    with open(tracked_items.CHARACTERS_DEFAULT_PATH, encoding="utf-8") as src, open(path, "w", encoding="utf-8") as dst:
        json.dump({k: v for k, v in json.load(src).items() if k != "owner"}, dst)
    patch = mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", path)
    patch.start()
    case.addCleanup(patch.stop)
    return tracked_items


def read(path):
    with open(path, "rb") as fh:
        return fh.read()


class CommittedRoster(unittest.TestCase):
    def test_only_synthetic_names(self):
        with open(COMMITTED, encoding="utf-8") as fh:
            self.assertEqual(outside_names(json.load(fh)), [])

    def test_name_lint_scans_every_string_case_insensitively(self):
        with open(COMMITTED, encoding="utf-8") as fh:
            doc = json.load(fh)
        self.assertGreaterEqual(len(list(all_strings(doc))), 26)  # keys and values, note / source too
        self.assertEqual(lint_hits(doc, names_lint.load_denylist(names_lint.DENYLIST)), [])  # digests only

    def test_name_lint_catches_a_lowercase_word_the_capitalised_check_misses(self):
        with open(COMMITTED, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["source"] += " copied from xyzzy"
        doc["characters"][0]["note"] = "bank alt of plugh_ever"
        doc["characters"][1]["race"] = "Gnome"
        deny = names_lint.build_denylist(["xyzzy", "plugh"], os.urandom(16).hex())
        self.assertEqual(outside_names(doc), [])  # the old check: capitalised words only
        self.assertEqual(len(lint_hits(doc, deny)), 2)
        self.assertEqual(lint_hits(doc, names_lint.build_denylist(["gnome"], "00" * 16)), [])  # race word skipped

    def test_checker_catches_an_outside_name(self):
        with open(os.path.join(FIX, "outside_name.json"), encoding="utf-8") as fh:
            self.assertEqual(sorted(outside_names(json.load(fh))), ["Copied", "Plugh", "Xyzzy", "Élodie"])

    def test_schema_valid_and_loads(self):
        with open(COMMITTED, encoding="utf-8") as fh:
            doc = json.load(fh)
        self.assertEqual(schema_check.errors_for(doc, schema_check.load_schema(tracked_items.CHARACTERS_SCHEMA)), [])
        self.assertEqual(len(tracked_items.load_characters(COMMITTED)), 5)
        self.assertIn("tracked_characters.local.json", doc["source"])

    def test_gitignore_lists_local_file(self):
        with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as fh:
            self.assertIn("config/tracked_characters.local.json", [l.strip() for l in fh])
        git = lambda *a: subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)  # noqa: E731
        self.assertEqual(git("check-ignore", "-q", "config/tracked_characters.local.json").returncode, 0)
        self.assertEqual(git("ls-files", "config/tracked_characters.local.json").stdout, "")


class Loader(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.local = os.path.join(self.tmp, "tracked_characters.local.json")
        patch = mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", self.local)
        patch.start()
        self.addCleanup(patch.stop)
        self.committed = tracked_items.load_characters(COMMITTED)

    def test_owner_comes_from_config(self):
        """The owner value stored by scripts/write_snapshots.py is the roster config's, never a name in the code."""
        with open(COMMITTED, encoding="utf-8") as fh:
            placeholder = json.load(fh)["owner"]
        self.assertEqual(tracked_items.load_owner(), placeholder)  # local file absent -> committed placeholder
        with open(LOCAL_FIX, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["owner"] = "Zowner"
        with open(self.local, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        self.assertEqual(tracked_items.load_owner(), "Zowner")  # local file wins
        script = os.path.join(ROOT, "scripts", "write_snapshots.py")
        with open(script, encoding="utf-8") as fh:
            others = re.findall(r'^ins\(\s+"(\w+)"', fh.read(), re.M)
        db = os.path.join(self.tmp, "waypoint.db")
        con = sqlite3.connect(db)
        with open(os.path.join(ROOT, "db", "schema.sql"), encoding="utf-8") as fh:
            con.executescript(fh.read())
        for sur in set(others) - {"Quillmere"}:
            con.execute("INSERT INTO characters(name,surname,region,owner,first_seen) VALUES('Arbrook',?,'us','x','2026-11-01 00:00:00')", (sur,))
        con.commit(); con.close()
        with mock.patch.dict(os.environ, {"WAYPOINT_DB": db}), contextlib.redirect_stdout(io.StringIO()):
            runpy.run_path(script, run_name="__main__")
        con = sqlite3.connect(db)
        try:
            self.assertEqual(con.execute("SELECT owner FROM characters WHERE surname='Quillmere'").fetchone(), ("Zowner",))
        finally:
            con.close()
        del doc["owner"]
        with open(self.local, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        with self.assertRaises(tracked_items.TrackedConfigError) as ctx:  # local roster without an owner: fail closed, no default
            tracked_items.load_owner()
        self.assertEqual(str(ctx.exception), tracked_items.OWNER_MISSING)
        bad = os.path.join(self.tmp, "Zzyzxfile.json")  # explicit files: the error never carries the file name or a value
        for case, text in (("no owner", json.dumps(doc)), ("bad json", "{"), ("long owner", json.dumps({**doc, "owner": "x" * 41})),
                           ("missing", None)):
            if text is None:
                os.remove(bad)
            else:
                with open(bad, "w", encoding="utf-8") as fh:
                    fh.write(text)
            with self.subTest(case=case), self.assertRaises(tracked_items.TrackedConfigError) as ctx:
                tracked_items.load_owner(bad)
            self.assertEqual(str(ctx.exception), tracked_items.OWNER_MISSING if case == "no owner" else tracked_items.OWNER_UNREADABLE)
            self.assertIsNone(ctx.exception.__cause__)
        self.assertEqual(tracked_items.OWNER_MISSING, "tracked characters config: no owner listed")
        os.remove(self.local)  # no local file: the placeholder, with one WAYPOINT WARNING
        with mock.patch.object(tracked_items, "_warned", []), contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual((tracked_items.load_owner(), tracked_items.load_owner()), (placeholder, placeholder))
        self.assertEqual(err.getvalue().count("WAYPOINT WARNING"), 1)

    def test_committed_when_local_absent(self):
        self.assertIsNone(tracked_items.characters_path())
        self.assertEqual(tracked_items.load_characters(), self.committed)
        self.assertEqual(roster.load_details(), roster.load_details(COMMITTED))

    def test_local_wins_when_present(self):
        shutil.copy(LOCAL_FIX, self.local)
        self.assertEqual(tracked_items.characters_path(), self.local)
        self.assertEqual(tracked_items.load_characters(), (("Locala", "Alpha"), ("Localb", "Beta")))
        self.assertEqual(roster.load_details(), {("locala", "alpha"): {"class": "Mage", "race": "Gnome",
                                                                       "faction": "Alliance"}})

    def test_explicit_path_wins(self):
        shutil.copy(LOCAL_FIX, self.local)
        self.assertEqual(tracked_items.characters_path(COMMITTED), COMMITTED)
        self.assertEqual(tracked_items.load_characters(COMMITTED), self.committed)
        self.assertEqual(roster.load(COMMITTED), self.committed)
        self.assertEqual(roster.load_details(COMMITTED)[("testa", "banker")]["class"], "Shaman")

    def test_invalid_local_fails_loudly(self):
        good = json.loads(read(LOCAL_FIX))
        cases = {"not json": b"{nope", "empty file": b"", "null": b"null",
                 "no characters": json.dumps(dict(good, characters=[])).encode(),
                 "listed twice": json.dumps(dict(good, characters=good["characters"][:1] * 2)).encode(),
                 "directory": None, "dangling link": None}
        for i, (case, data) in enumerate(cases.items()):
            local = os.path.join(self.tmp, str(i), "tracked_characters.local.json")
            os.mkdir(os.path.dirname(local))
            with self.subTest(case=case), mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", local):
                if case == "directory":
                    os.mkdir(local)
                elif case == "dangling link":
                    require_symlinks(self)
                    os.symlink(os.path.join(self.tmp, "gone.json"), local)
                else:
                    with open(local, "wb") as fh:
                        fh.write(data)
                calls = [tracked_items.load_characters, lambda: source_health.load_roster(None)]
                if case not in ("no characters", "listed twice"):  # load_details reads class/race/faction only
                    calls.append(roster.load_details)
                for call in calls:
                    with self.assertRaises(tracked_items.TrackedConfigError) as ctx:
                        call()
                    self.assertNotIsInstance(ctx.exception, tracked_items.TrackedConfigDenied)
                    want = {"no characters": "tracked characters config: no characters listed",
                            "listed twice": "tracked characters config: a character is listed twice"}.get(
                        case, "tracked characters config: unreadable" if case in ("directory", "dangling link")
                        else "tracked characters config: invalid")
                    self.assertEqual(str(ctx.exception), want)  # LED-59: constant text, no file name
                    self.assertNotIn("tracked_characters.local.json", str(ctx.exception))
                    self.assertNotIn(self.tmp, str(ctx.exception))

    def test_denied_local_path(self):
        local = os.path.join(self.tmp, ".codex", "tracked_characters.local.json")
        os.makedirs(os.path.dirname(local))
        shutil.copy(LOCAL_FIX, local)
        with mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", local):
            for call in (tracked_items.load_characters, roster.load_details):
                with self.assertRaises(tracked_items.TrackedConfigDenied):
                    call()


class SourceHealth(unittest.TestCase):
    def test_reports_the_file_used(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        local = os.path.join(tmp, "tracked_characters.local.json")
        explicit = os.path.join(tmp, "roster_by_flag.json")
        os.rename(fixture_roster_path(tmp), explicit)
        with mock.patch.object(tracked_items, "CHARACTERS_LOCAL_PATH", local):
            for case, src, want, name in (("absent", None, COMMITTED, "tracked_characters.json"),
                                          ("local", None, LOCAL_FIX, "tracked_characters.local.json"),
                                          ("explicit", explicit, explicit, "roster_by_flag.json")):
                with self.subTest(case=case):
                    if case == "local":
                        shutil.copy(LOCAL_FIX, local)
                    slugs, meta = source_health.load_roster(src)
                    self.assertEqual(meta, {"kind": "tracked_characters", "file": name,
                                            "sha256": hashlib.sha256(read(want)).hexdigest()})
                    self.assertEqual(slugs, [f"{n}-{s}".lower() for n, s in tracked_items.load_characters(want)])


class FixtureRoster(unittest.TestCase):
    def test_rebuilt_roster_matches_the_fixture_saves(self):
        with open(EXPECTED, encoding="utf-8") as fh:
            want = json.load(fh)["tracked_characters_config"]
        pin_fixture_roster()
        try:
            names = [f"{n} {s}" for n, s in tracked_items.load_characters()]
            self.assertEqual(hashlib.sha256(json.dumps(names).encode("utf-8")).hexdigest(), want["sha256"])
            self.assertEqual(len(roster.load_details()), 5)
        finally:
            unpin_fixture_roster()
        self.assertEqual(_pins, [])


class PcPrecedence(unittest.TestCase):  # --tracked-characters > <Waypoint>/local file > placeholders + 1 warning
    def test_local_path_from_install_layout_else_userprofile(self):
        j, f, name = os.path.join, tracked_items.pc_local_path, "tracked_characters.local.json"
        self.assertEqual(f(j("t", "Waypoint", "Engine", "w.zip"), {"USERPROFILE": "u"}), j("t", "Waypoint", name))
        self.assertEqual(f(j("t", "dl", "w.zip"), {"USERPROFILE": "u"}), j("u", "Waypoint", name))
        self.assertFalse(f(j("t", "dl", "w.zip"), {}))

    def test_zip_modes_with_synthetic_layouts(self):
        from test_pc_readers import _build_zip
        tmp, inv = tempfile.mkdtemp(), os.path.join(HERE, "fixtures", "inventory")
        self.addCleanup(shutil.rmtree, tmp)
        fix_roster = os.path.join(inv, "tracked_characters.json")
        for zdir, home, modes in ((("Waypoint", "engine"), "nohome", ([], ["--inventory"], ["--addons"])),
                                  (("dl",), "home", ([],))):
            z = _build_zip(os.path.join(tmp, *zdir, "waypoint-pc.zip"))
            local = os.path.join(tmp, *(("home",) if home == "home" else ()), "Waypoint", "tracked_characters.local.json")
            os.makedirs(os.path.dirname(local), exist_ok=True)

            def run(*a):
                r = subprocess.run([sys.executable, "-B", z, *a, "--input", inv, "--date", "2026-11-25"], text=True,
                                   capture_output=True, env=dict(os.environ, USERPROFILE=os.path.join(tmp, home)))
                (d := json.loads(r.stdout or "{}")).get("tracked_characters_config", {}).pop("file", None)
                return r.returncode, d, r.stderr.count(tracked_items.PC_PLACEHOLDER_WARNING), r.stderr
            for mode in modes:
                with self.subTest(zip=zdir, mode=mode):
                    placeholders = run(*mode, "--tracked-characters", COMMITTED)[:3]
                    self.assertEqual((placeholders[0], placeholders[2], run(*mode)[:3]), (0, 0, placeholders[:2] + (1,)))
                    shutil.copy(fix_roster, local)
                    self.assertEqual(run(*mode)[:3], run(*mode, "--tracked-characters", fix_roster)[:3])
                    self.assertNotEqual(run(*mode)[1], placeholders[1])
                    self.assertEqual(run(*mode, "--tracked-characters", COMMITTED)[:3], placeholders)
                    with open(local, "w", encoding="utf-8") as fh:
                        fh.write("{nope")
                    rc, out, warned, err = run(*mode)
                    self.assertEqual((rc, out, warned, len(err.splitlines())), (2, {}, 0, 1))
                    self.assertIn("tracked characters config: invalid", err)  # LED-59: constant text, no file name
                    self.assertNotIn("tracked_characters.local.json", err)
                    self.assertNotIn(tmp, err)
                    os.remove(local)


if __name__ == "__main__":
    unittest.main()
