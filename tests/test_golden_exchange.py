"""KGD-e2e-golden-exchange-v1: golden cooldowns/v1 and skills/v1 App exchange files, built by the real builders from
one committed anonymized snapshot projection (tests/fixtures/golden/, see its README). Any byte of drift fails.
KGD-golden-raid-readiness-v1: raid-readiness/v1 from a second input, the anonymized v6 day minus wayscribe_note
(added here in memory from the vendored v6 schema, never committed: it names the player).
Refresh after replacing an input: python3 -B tests/test_golden_exchange.py --write"""
import hashlib, importlib.util, io, json, os, re, shutil, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, ROOT]

from waypoint import cooldowns_exchange as cx, raid_readiness_exchange as rx, schema_check, \
    skills_exchange as sx  # noqa: E402
import test_no_guild_name as names, test_no_third_party_ids as third  # noqa: E402

GOLDEN = os.path.join(HERE, "fixtures", "golden")
SNAPSHOT, COOLDOWNS, SKILLS, MANIFEST = "snapshot.json", "profession-cooldowns.json", "profession-skills.json", \
    "MANIFEST.json"
SNAPSHOT_V6, RAID = "snapshot-v6.json", "raid-readiness.json"
FILES = (SNAPSHOT, SNAPSHOT_V6, COOLDOWNS, SKILLS, RAID, MANIFEST, "README.md")
FIXTURES = (COOLDOWNS, SKILLS, RAID)
BUILT = {SNAPSHOT: (COOLDOWNS, SKILLS), SNAPSHOT_V6: (RAID,)}  # each input and the fixtures built from it
STAMP, RAID_STAMP = "2026-12-07T19:00:00Z", "2026-12-08T12:00:00Z"
SOURCE = {"source_date": "2026-12-07", "source_schema_version": 5, "upgraded_from_v5": True}  # the real day
RAID_SOURCE = {"generated_at": RAID_STAMP, "source_date": "2026-12-08", "source_schema_version": 6,
               "snapshot": SNAPSHOT_V6}  # the real first v6 day
PLACEHOLDERS = ["Goldfix " + s for s in ("Alpha", "Bravo", "Charlie", "Delta", "Echo")]
PROJECTION = {"format", "schema_version", "date", "characters"}, \
    {"name", "surname", "display_name", "slug", "cooldowns", "professions"}
RAW_WORDS = {"lua", "savedvariables", "wtf", "account"}


def load(path):
    with open(path, "rb") as fh:
        return fh.read()


def _export(script):
    path = os.path.join(ROOT, "scripts", script + ".py")
    spec, keep = importlib.util.spec_from_file_location("golden_" + script, path), sys.dont_write_bytecode
    module, sys.dont_write_bytecode = importlib.util.module_from_spec(spec), True  # no scripts/__pycache__
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
    return module.export


export, raid_export = _export("cooldowns_export"), _export("raid_readiness_export")


def note():
    """The v6 wayscribe_note const, read from the vendored schema. Never printed, never committed in a fixture."""
    return json.loads(load(os.path.join(ROOT, "contract", schema_check.DAILY_SCHEMA)))["properties"][
        "wayscribe_note"]["const"]


def mastercraft(snapshot):
    """A parsed Mastercraft save, built in memory from the snapshot's professions only (icon, updated and history
    unknown: no save copy on the box). Keys are opaque, never a GUID."""
    chars = {f"golden-{i}": {"name": c["name"], "surname": c["surname"],
                             "professions": c["professions"] and [p | {"icon": None} for p in c["professions"]]}
             for i, c in enumerate(snapshot["characters"], 1)}
    return {"MastercraftDB": {"chars": chars, "history": {}}}


def professions(folder, stamp):
    snapshot = cx.loads(load(os.path.join(folder, SNAPSHOT)))
    with tempfile.TemporaryDirectory() as root:
        cooldowns = load(export(os.path.join(folder, SNAPSHOT), root, stamp))
    roster = [(c["name"], c["surname"]) for c in snapshot["characters"]]
    skills = cx.dumps(sx.build(mastercraft(snapshot), roster, stamp))
    sx.read(skills)
    return {COOLDOWNS: cooldowns, SKILLS: skills}


def raid_readiness(folder, stamp):
    """The real exporter on the full v6 day: the committed input plus the const, in a temp root only."""
    with tempfile.TemporaryDirectory() as root:
        day = os.path.join(root, SNAPSHOT_V6)
        with open(day, "wb") as fh:
            fh.write(cx.dumps(cx.loads(load(os.path.join(folder, SNAPSHOT_V6))) | {"wayscribe_note": note()}))
        return {RAID: load(raid_export(day, root, stamp))}


def regenerate(folder, stamp, raid_stamp=RAID_STAMP):
    return professions(folder, stamp) | raid_readiness(folder, raid_stamp)


def stale(folder):
    """The fixtures whose committed bytes differ from a regeneration at the manifest's stamps. A malformed input
    or manifest stamp drifts every fixture built from it, and only those."""
    fresh = {}
    for build, stamp in ((professions, lambda m: m["generated_at"]),
                         (raid_readiness, lambda m: m["raid_readiness"]["generated_at"])):
        try:
            fresh |= build(folder, stamp(cx.loads(load(os.path.join(folder, MANIFEST)))))
        except (cx.CooldownsError, KeyError, TypeError):  # SkillsError is a CooldownsError, rx raises it too
            pass
    return [name for name in FIXTURES if load(os.path.join(folder, name)) != fresh.get(name)]


def drift(folder):
    """Stale fixtures plus every fixture built from an input whose bytes differ from its MANIFEST sha256 pin: an
    input edit the exporters do not read (gold, date, whitespace) regenerates the same bytes but is still drift."""
    try:
        pins = cx.loads(load(os.path.join(folder, MANIFEST)))["sha256"]
    except (cx.CooldownsError, KeyError, TypeError):
        pins = None
    pins = pins if isinstance(pins, dict) else {}
    unpinned = {f for source, built in BUILT.items() if pins.get(source) != digest(folder, source) for f in built}
    return [name for name in FIXTURES if name in unpinned or name in stale(folder)]


def digest(folder, name):
    return hashlib.sha256(load(os.path.join(folder, name))).hexdigest()


def write():
    for name, data in regenerate(GOLDEN, STAMP).items():
        with open(os.path.join(GOLDEN, name), "wb") as fh:
            fh.write(data)
    manifest = {"format": "kitguide-golden-exchange", "version": 1, "generated_at": STAMP, **SOURCE,
                "snapshot_schema_version": schema_check.DAILY_VERSION,
                "sha256": {name: digest(GOLDEN, name) for name in (SNAPSHOT, SNAPSHOT_V6, *FIXTURES)},
                "raid_readiness": RAID_SOURCE}
    with open(os.path.join(GOLDEN, MANIFEST), "wb") as fh:
        fh.write(cx.dumps(manifest))


class Golden(unittest.TestCase):
    def setUp(self):
        missing = [name for name in FILES if not os.path.isfile(os.path.join(GOLDEN, name))]
        self.assertEqual(missing, [], "golden files missing")  # fails at the base
        self.raw = {name: load(os.path.join(GOLDEN, name)) for name in FILES}
        self.doc = {name: cx.loads(self.raw[name]) for name in (SNAPSHOT, SNAPSHOT_V6, *FIXTURES, MANIFEST)}

    def test_committed_fixtures_regenerate_byte_for_byte(self):
        self.assertEqual(drift(GOLDEN), [])
        self.assertEqual(regenerate(GOLDEN, STAMP), regenerate(GOLDEN, STAMP))  # repeated runs: same bytes
        for name in FILES:
            data = self.raw[name]
            self.assertTrue(b"\r" not in data and data.endswith(b"\n") and not data.endswith(b"\n\n"), name)
            data.decode("utf-8")

    def test_one_byte_edit_in_a_temp_copy_is_drift(self):
        """Last column: the fixtures whose regenerated bytes change. drift() also names every fixture built from
        an edited input (MANIFEST sha256 pin), so an input edit drifts exactly the fixtures built from it."""
        cases = [(COOLDOWNS, b'"dur": 255600', b'"dur": 255601', [COOLDOWNS]),
                 (SKILLS, b'"skill": 264', b'"skill": 265', [SKILLS]),
                 (SNAPSHOT, b'"skill": 264', b'"skill": 265', [SKILLS]),
                 (SNAPSHOT, b"1796792832", b"1796792833", [COOLDOWNS]),
                 (SNAPSHOT, b"{", b"[", [COOLDOWNS, SKILLS]),  # not JSON any more: both fail, never a crash
                 (SNAPSHOT, b'"date": "2026-12-07"', b'"date": "2026-12-06"', []),  # not exported: pin only
                 (RAID, b'"free": 28', b'"free": 29', [RAID]),
                 (SNAPSHOT_V6, b'"xp": 83338', b'"xp": 83339', [RAID]),
                 (SNAPSHOT_V6, b'"gold_copper": 2631895', b'"gold_copper": 2631896', []),  # valid, not exported
                 (SNAPSHOT_V6, b'"date": "2026-12-08"', b'"date":\t"2026-12-08"', []),  # whitespace only
                 (SNAPSHOT_V6, b"{", b"[", [RAID])]  # each input drifts only the fixtures built from it
        for name, old, new, regenerated in cases:
            with self.subTest(name=name, old=old), tempfile.TemporaryDirectory() as tmp:
                folder = shutil.copytree(GOLDEN, os.path.join(tmp, "golden"))
                self.assertEqual(drift(folder), [])
                self.assertTrue(old == b"{" or self.raw[name].count(old) == 1)
                with open(os.path.join(folder, name), "wb") as fh:
                    fh.write(self.raw[name].replace(old, new, 1))
                self.assertEqual(stale(folder), regenerated)
                self.assertEqual(drift(folder), list(BUILT.get(name, (name,))))
                self.assertNotEqual(digest(folder, name), self.doc[MANIFEST]["sha256"][name])

    def test_manifest_pin_edit_drifts_the_fixtures_built_from_that_input(self):
        manifest, pins = self.doc[MANIFEST], self.doc[MANIFEST]["sha256"]
        cases = [(manifest | {"sha256": pins | {source: "0" * 64}}, list(built)) for source, built in BUILT.items()]
        cases += [(manifest | {"sha256": bad}, list(FIXTURES)) for bad in ({}, [], None)]  # no usable pins
        for edited, expected in cases:
            with self.subTest(sha256=edited["sha256"]), tempfile.TemporaryDirectory() as tmp:
                folder = shutil.copytree(GOLDEN, os.path.join(tmp, "golden"))
                with open(os.path.join(folder, MANIFEST), "wb") as fh:
                    fh.write(cx.dumps(edited))
                self.assertEqual(drift(folder), expected)

    def test_fixtures_validate_through_vendor_set_and_readers(self):
        vendor = {e["vendor"]: e["source"] for e in json.loads(load(os.path.join(ROOT, "contract", "vendor-set.json")))
                  ["files"]}
        rows = {COOLDOWNS: set(cx.FIELDS), SKILLS: {"name", "skill", "max", "icon"}}
        for name, module, field, stamp in ((COOLDOWNS, cx, "cooldowns", STAMP), (SKILLS, sx, "professions", STAMP),
                                           (RAID, rx, None, RAID_STAMP)):
            doc, schema = self.doc[name], json.loads(load(os.path.join(ROOT, vendor[name.replace("json", "schema.json")])))
            self.assertEqual(schema_check.errors_for(doc, schema), [], name)
            module.read(self.raw[name])
            self.assertEqual(set(doc), {"format", "schema_version", "generated_by", "generated_at", "characters"})
            self.assertEqual((doc["format"], doc["schema_version"], doc["generated_at"]), (name[:-5], 1, stamp))
            self.assertEqual([p["display_name"] for p in doc["characters"]], PLACEHOLDERS)
            for person in doc["characters"] if field else ():
                self.assertTrue(all(set(row) == rows[name] for row in person[field] or ()), name)
        self.assertEqual({k for p in self.doc[SKILLS]["characters"] for k in p},
                         {"display_name", "updated", "updated_ct", "professions", "history"})
        self.assertEqual(vendor["raid-readiness.schema.json"], "contract/v1/raid-readiness-exchange.schema.json")
        self.assertTrue(all(set(p) == {"display_name", *rx.FIELDS} for p in self.doc[RAID]["characters"]))
        self.assertEqual(len({p["display_name"] for p in self.doc[RAID]["characters"]}), 5)  # the App's join key

    def test_raid_readiness_real_values_and_fallback(self):
        raid, snap = self.doc[RAID]["characters"], self.doc[SNAPSHOT_V6]["characters"]
        for p, s in zip(raid, snap):
            self.assertEqual({k: p[k] for k in rx.FIELDS}, {k: s[k] for k in rx.FIELDS})  # copied unchanged
        self.assertEqual([s["display_name"] for s in snap], PLACEHOLDERS[:3] + [None, None])  # as in the real day
        self.assertEqual([p["display_name"] for p in raid[3:]], ["Goldfix Delta", "Goldfix Echo"])  # the fallback
        first = raid[0]
        self.assertEqual((first["bags"]["free"], first["bags"]["total"]), (28, 90))
        self.assertEqual(first["durability_min"]["fraction"], 0.9866666666666667)
        entries, runs = first["attune_guide_steps_raw"]["entries"], first["instance_runs"]["runs"]
        self.assertEqual([(e["attunement"], e["stops"]) for e in entries[:2]],
                         [("blackrock-depths:prison-cell-key", []), ("blackrock-depths:shadowforge-key",
                                                                     ["q3801", "q3802"])])
        self.assertEqual((len(entries), len(runs)), (4, 20))
        self.assertEqual([(r["name"], r["level"], r["xp"]) for r in (runs[0], runs[-1])],
                         [("The Hall of Thanes", 20, 5943), ("Blackrock Depths", 58, 83338)])
        present = [tuple(p[k] is not None for k in rx.FIELDS) for p in raid]
        self.assertEqual(present, [(True,) * 4] + [(True, True, False, False)] * 2 + [(False,) * 4] * 2)

    def test_snapshot_v6_is_the_day_minus_the_note(self):
        """The full anonymized v6 day minus its top-level wayscribe_note: invalid alone, valid with the const."""
        snap, raw, const = self.doc[SNAPSHOT_V6], self.raw[SNAPSHOT_V6], note()
        schema = schema_check.load_schema(schema_check.DAILY_SCHEMA)
        self.assertEqual(set(snap), set(schema["required"]) - {"wayscribe_note"})
        self.assertFalse(b"wayscribe_note" in raw or const.encode("utf-8") in raw)  # never echo the const
        self.assertNotEqual(schema_check.errors_for(snap, schema), [])
        self.assertTrue(schema_check.errors_for(snap | {"wayscribe_note": const}, schema) == [])
        self.assertEqual((snap["format"], snap["schema_version"], snap["date"]),
                         (schema_check.DAILY_FORMAT, 6, RAID_SOURCE["source_date"]))
        self.assertEqual(len(snap["characters"]), 5)
        for i, c in enumerate(snap["characters"]):
            surname = PLACEHOLDERS[i].split()[1]
            self.assertEqual((c["name"], c["surname"], c["slug"]), ("Goldfix", surname, "goldfix-" + surname.lower()))
            nulls = [k for k, v in c.items() if v is None]
            nulls += ["supply_factions." + k for k, v in (c["supply_factions"] or {}).items() if v is None]
            self.assertTrue({*rx.FIELDS} & set(nulls) or i == 0, i)  # characters 2 to 5 hold unknown fields
            self.assertEqual([k for k in nulls if not (isinstance(c["missing"].get(k), str)
                                                       and c["missing"][k].strip())], [], i)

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
            self.assertEqual((c["name"], c["surname"], c["display_name"], c["slug"]),  # null for the last two, as
                             ("Goldfix", surname, PLACEHOLDERS[i] if i < 3 else None, "goldfix-" + surname.lower()))
        self.assertEqual(len(snap["characters"]), 5)  # in the real day: the cooldowns golden proves the shared fallback
        cool = [p["display_name"] for p in self.doc[COOLDOWNS]["characters"]]
        self.assertEqual(cool[3:], ["Goldfix Delta", "Goldfix Echo"])
        self.assertEqual(cool, [cx.display_name(c) for c in snap["characters"]])  # cx.display_name: the shared helper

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
        self.assertEqual(manifest["sha256"], {name: digest(GOLDEN, name) for name in (SNAPSHOT, SNAPSHOT_V6, *FIXTURES)})
        self.assertEqual((manifest["raid_readiness"], manifest["format"], manifest["version"]),
                         (RAID_SOURCE, "kitguide-golden-exchange", 1))
        self.assertEqual(set(manifest), {"format", "version", "generated_at", *SOURCE, "snapshot_schema_version",
                                         "sha256", "raid_readiness"})


if __name__ == "__main__":
    write() if sys.argv[1:] == ["--write"] else unittest.main()
