"""KGD-e2e-golden-exchange-v1: golden cooldowns/v1 and skills/v1 App exchange files, built by the real builders from
one committed anonymized snapshot projection (tests/fixtures/golden/, see its README). Any byte of drift fails.
Refresh after replacing snapshot.json: python3 -B tests/test_golden_exchange.py --write"""
import hashlib, importlib.util, io, json, os, re, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, ROOT]

from waypoint import cooldowns_exchange as cx, schema_check, skills_exchange as sx  # noqa: E402
import test_no_guild_name as names, test_no_third_party_ids as third  # noqa: E402

GOLDEN = os.path.join(HERE, "fixtures", "golden")
SNAPSHOT, COOLDOWNS, SKILLS, MANIFEST = "snapshot.json", "profession-cooldowns.json", "profession-skills.json", \
    "MANIFEST.json"
FILES, FIXTURES = (SNAPSHOT, COOLDOWNS, SKILLS, MANIFEST, "README.md"), (COOLDOWNS, SKILLS)
STAMP = "2026-12-07T19:00:00Z"
SOURCE = {"source_date": "2026-12-07", "source_schema_version": 5, "upgraded_from_v5": True}  # the real day
PLACEHOLDERS = ["Goldfix " + s for s in ("Alpha", "Bravo", "Charlie", "Delta", "Echo")]
PROJECTION = {"format", "schema_version", "date", "characters"}, \
    {"name", "surname", "display_name", "slug", "cooldowns", "professions"}
RAW_WORDS = {"lua", "savedvariables", "wtf", "account"}


def load(path):
    with open(path, "rb") as fh:
        return fh.read()


def _export():
    path = os.path.join(ROOT, "scripts", "cooldowns_export.py")
    spec, keep = importlib.util.spec_from_file_location("golden_cooldowns_export", path), sys.dont_write_bytecode
    module, sys.dont_write_bytecode = importlib.util.module_from_spec(spec), True  # no scripts/__pycache__
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module.export


export = _export()


def mastercraft(snapshot):
    """A parsed Mastercraft save, built in memory from the snapshot's professions only (icon, updated and history
    unknown: no save copy on the box). Keys are opaque, never a GUID."""
    chars = {f"golden-{i}": {"name": c["name"], "surname": c["surname"],
                             "professions": c["professions"] and [p | {"icon": None} for p in c["professions"]]}
             for i, c in enumerate(snapshot["characters"], 1)}
    return {"MastercraftDB": {"chars": chars, "history": {}}}


def regenerate(folder, stamp):
    snapshot = cx.loads(load(os.path.join(folder, SNAPSHOT)))
    with tempfile.TemporaryDirectory() as root:
        cooldowns = load(export(os.path.join(folder, SNAPSHOT), root, stamp))
    roster = [(c["name"], c["surname"]) for c in snapshot["characters"]]
    skills = cx.dumps(sx.build(mastercraft(snapshot), roster, stamp))
    sx.read(skills)
    return {COOLDOWNS: cooldowns, SKILLS: skills}


def drift(folder):
    """The fixtures whose committed bytes differ from a regeneration at the manifest's generated_at."""
    try:
        fresh = regenerate(folder, cx.loads(load(os.path.join(folder, MANIFEST)))["generated_at"])
    except (cx.CooldownsError, KeyError, TypeError):  # SkillsError is a CooldownsError
        return list(FIXTURES)
    return [name for name in FIXTURES if load(os.path.join(folder, name)) != fresh[name]]


def digest(folder, name):
    return hashlib.sha256(load(os.path.join(folder, name))).hexdigest()


def write():
    for name, data in regenerate(GOLDEN, STAMP).items():
        with open(os.path.join(GOLDEN, name), "wb") as fh:
            fh.write(data)
    manifest = {"format": "kitguide-golden-exchange", "version": 1, "generated_at": STAMP, **SOURCE,
                "snapshot_schema_version": schema_check.DAILY_VERSION,
                "sha256": {name: digest(GOLDEN, name) for name in (SNAPSHOT, *FIXTURES)}}
    with open(os.path.join(GOLDEN, MANIFEST), "wb") as fh:
        fh.write(cx.dumps(manifest))


class Golden(unittest.TestCase):
    def setUp(self):
        missing = [name for name in FILES if not os.path.isfile(os.path.join(GOLDEN, name))]
        self.assertEqual(missing, [], "golden files missing")  # fails at the base
        self.raw = {name: load(os.path.join(GOLDEN, name)) for name in FILES}
        self.doc = {name: cx.loads(self.raw[name]) for name in (SNAPSHOT, *FIXTURES, MANIFEST)}

    def test_committed_fixtures_regenerate_byte_for_byte(self):
        self.assertEqual(drift(GOLDEN), [])
        self.assertEqual(regenerate(GOLDEN, STAMP), regenerate(GOLDEN, STAMP))  # repeated runs: same bytes
        for name in FILES:
            data = self.raw[name]
            self.assertTrue(b"\r" not in data and data.endswith(b"\n") and not data.endswith(b"\n\n"), name)
            data.decode("utf-8")

    def test_one_byte_edit_in_a_temp_copy_is_drift(self):
        cases = [(COOLDOWNS, b'"dur": 255600', b'"dur": 255601', [COOLDOWNS]),
                 (SKILLS, b'"skill": 264', b'"skill": 265', [SKILLS]),
                 (SNAPSHOT, b'"skill": 264', b'"skill": 265', [SKILLS]),
                 (SNAPSHOT, b"1796792832", b"1796792833", [COOLDOWNS]),
                 (SNAPSHOT, b"{", b"[", list(FIXTURES))]  # not JSON any more: both fail, never a crash
        for name, old, new, expected in cases:
            with self.subTest(name=name, old=old), tempfile.TemporaryDirectory() as tmp:
                folder = shutil.copytree(GOLDEN, os.path.join(tmp, "golden"))
                self.assertEqual(drift(folder), [])
                self.assertTrue(old == b"{" or self.raw[name].count(old) == 1)
                with open(os.path.join(folder, name), "wb") as fh:
                    fh.write(self.raw[name].replace(old, new, 1))
                self.assertEqual(drift(folder), expected)
                self.assertNotEqual(digest(folder, name), self.doc[MANIFEST]["sha256"][name])

    def test_fixtures_validate_through_vendor_set_and_readers(self):
        vendor = {e["vendor"]: e["source"] for e in json.loads(load(os.path.join(ROOT, "contract", "vendor-set.json")))
                  ["files"]}
        rows = {COOLDOWNS: set(cx.FIELDS), SKILLS: {"name", "skill", "max", "icon"}}
        for name, module, field in ((COOLDOWNS, cx, "cooldowns"), (SKILLS, sx, "professions")):
            doc, schema = self.doc[name], json.loads(load(os.path.join(ROOT, vendor[name.replace("json", "schema.json")])))
            self.assertEqual(schema_check.errors_for(doc, schema), [], name)
            module.read(self.raw[name])
            self.assertEqual(set(doc), {"format", "schema_version", "generated_by", "generated_at", "characters"})
            self.assertEqual((doc["format"], doc["schema_version"], doc["generated_at"]), (name[:-5], 1, STAMP))
            self.assertEqual([p["display_name"] for p in doc["characters"]], PLACEHOLDERS)
            for person in doc["characters"]:
                self.assertTrue(all(set(row) == rows[name] for row in person[field] or ()), name)
        self.assertEqual({k for p in self.doc[SKILLS]["characters"] for k in p},
                         {"display_name", "updated", "updated_ct", "professions", "history"})

    def test_real_values_and_unknown_null(self):
        cool, skills, snap = (self.doc[n]["characters"] for n in (COOLDOWNS, SKILLS, SNAPSHOT))
        self.assertEqual([(r["name"], r["spell_id"], r["item_id"], r["dur"]) for r in cool[0]["cooldowns"]],
                         [("Transmute: Arcanite", 17187, None, 169200), ("Transmute: Fire to Earth", 17560, None,
                          169200), ("Salt Shaker", None, 15846, 255600)])
        self.assertEqual(cool[0]["cooldowns"], snap[0]["cooldowns"])  # copied unchanged
        self.assertTrue(all(r["ready_at"] > cx.epoch(STAMP) for r in cool[0]["cooldowns"]))
        self.assertEqual([p["cooldowns"] for p in cool[1:]], [None] * 4)
        for p, s in zip(skills, snap):
            self.assertEqual(p["professions"], s["professions"] and [r | {"icon": None} for r in s["professions"]])
            self.assertEqual((p["updated"], p["updated_ct"], p["history"]), (None, None, None))
        self.assertEqual([bool(p["professions"]) for p in skills], [True, True, True, False, False])
        self.assertEqual(skills[0]["professions"][3], {"name": "Fishing", "skill": 264, "max": 300, "icon": None})

    def test_snapshot_is_the_projection(self):
        """A projection of the anonymized v6-upgraded day, not a full daily snapshot: not schema-validated."""
        snap = self.doc[SNAPSHOT]
        self.assertEqual(set(snap), PROJECTION[0])
        self.assertNotIn(b"wayscribe", self.raw[SNAPSHOT])
        self.assertEqual((snap["format"], snap["schema_version"], snap["date"]),
                         ("waypoint-daily-snapshot", schema_check.DAILY_VERSION, SOURCE["source_date"]))
        self.assertEqual(schema_check.DAILY_VERSION, 6)
        for i, c in enumerate(snap["characters"]):
            surname = PLACEHOLDERS[i].split()[1]
            self.assertEqual(set(c), PROJECTION[1], i)
            self.assertEqual((c["name"], c["surname"], c["display_name"], c["slug"]),
                             ("Goldfix", surname, PLACEHOLDERS[i], "goldfix-" + surname.lower()))
        self.assertEqual(len(snap["characters"]), 5)

    def test_no_names_guids_or_raw_save_text(self):
        for name in FILES:
            text = self.raw[name].decode("utf-8")
            words = set(re.findall(r"[a-z0-9]+", text.lower()))
            tokens = {hashlib.sha256(w.encode()).hexdigest() for w in words}
            self.assertFalse(names.hits(text) or names.personal_hits(text) or tokens & third.BANNED_SHA256, name)
            self.assertEqual(words & RAW_WORDS, set(), name)
            self.assertFalse(re.search(r"(?i)player-|\.lua|@|desktop-", text), name)  # file name only on failure

    def test_no_guild_name_scan_covers_and_passes(self):
        scanned = {rel for rel, _ in names.tracked_text()}
        self.assertTrue({"tests/fixtures/golden/" + name for name in FILES} <= scanned)
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(names.NoGuildName)
        self.assertTrue(unittest.TextTestRunner(stream=io.StringIO()).run(suite).wasSuccessful())

    def test_manifest_matches_the_files(self):
        manifest = self.doc[MANIFEST]
        self.assertEqual({k: manifest[k] for k in SOURCE}, SOURCE)
        self.assertEqual((manifest["generated_at"], manifest["snapshot_schema_version"]), (STAMP, 6))
        self.assertEqual(manifest["sha256"], {name: digest(GOLDEN, name) for name in (SNAPSHOT, *FIXTURES)})


if __name__ == "__main__":
    write() if sys.argv[1:] == ["--write"] else unittest.main()
