"""KGD-real-names-sweep-v2: the salted-hash name lint (tests/names_lint.py, docs/names-lint.md).

Synthetic roster, guild and salt only; a failure shows paths, lines and digest prefixes, never a word.
"""
import json, os, re, shutil, subprocess, sys, tempfile, unittest, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import names_lint as nl  # noqa: E402

SALT = os.urandom(16).hex()
ROSTER = [{"name": "Quillanor", "surname": "Brambleton"}, {"name": "Quillanor", "surname": "Fenwhistle"},
          {"name": "Ix", "surname": "Gnome"}, {"name": None, "surname": 5}, {}]
GUILD = "velvet-quokka-lodge"
WORDS = ["brambleton", "fenwhistle", "quillanor", "velvetquokkalodge"]
DENY = nl.build_denylist(WORDS, SALT)
FORMS = ("QUILLANOR", "quillanor", "QuIlLaNoR", "quillanor_brambleton", "x-fenwhistle-y", "Fenwhistle2",
         "Velvet Quokka Lodge", "velvet-quokka-lodge", "VelvetQuokkaLodge", "THE_VELVET_QUOKKA_LODGE")


def tree(files):
    root = tempfile.mkdtemp()
    for rel, data in files.items():
        path = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    return root


def stored_zip(text, kind=zipfile.ZIP_STORED):
    path = os.path.join(tempfile.mkdtemp(), "b.zip")
    with zipfile.ZipFile(path, "w", kind) as z:
        z.writestr(zipfile.ZipInfo("m/x.py", (1980, 1, 1, 0, 0, 0)), text, kind)
    with open(path, "rb") as fh:
        data = fh.read()
    shutil.rmtree(os.path.dirname(path))
    return data


class Words(unittest.TestCase):
    def test_words_rule_drops_short_race_class_and_bad_types(self):
        self.assertEqual(nl.denylist_words(ROSTER, GUILD), WORDS)
        self.assertEqual(nl.denylist_words([{"name": "Night", "surname": "Elf"}, {"name": "Death"}], None), [])

    def test_build_is_salted_sorted_and_reproducible(self):
        self.assertEqual(nl.build_denylist(WORDS, SALT), DENY)
        self.assertEqual(DENY["entries"], sorted(set(DENY["entries"])))
        self.assertEqual(DENY["entries"], sorted(nl.digest(w, SALT) for w in WORDS))
        self.assertNotEqual(nl.build_denylist(WORDS, os.urandom(16).hex())["entries"], DENY["entries"])

    def test_load_rejects_a_bad_file(self):
        bad = [dict(DENY, format="x"), dict(DENY, version=2), dict(DENY, algo="md5"), dict(DENY, salt="ab"),
               dict(DENY, entries=DENY["entries"][::-1]), dict(DENY, entries=["z" * 64]), [], None]
        for i, doc in enumerate(bad):
            root = tree({"d.json": json.dumps(doc)})
            self.addCleanup(shutil.rmtree, root)
            with self.subTest(case=i), self.assertRaises(ValueError):
                nl.load_denylist(os.path.join(root, "d.json"))


class ScanText(unittest.TestCase):
    def test_every_case_and_separator_form_is_found(self):
        for form in FORMS:
            with self.subTest(form=form):
                hits = nl.scan_text(f"alpha\r\nbeta ({form}) gamma\n", DENY)
                self.assertTrue(hits)
                self.assertEqual({line for line, _ in hits}, {2})
                self.assertTrue(all(re.fullmatch(r"[0-9a-f]{8}", d) for _, d in hits))

    def test_race_and_class_words_are_never_reported(self):
        deny = nl.build_denylist(WORDS + ["gnome", "nightelf", "deathknight", "druid"], SALT)
        self.assertEqual(nl.scan_text("Ix Gnome, a Night Elf death knight; DRUID; gnome_druid", deny), [])

    def test_every_race_and_class_in_the_table_is_skipped(self):
        old = ("human dwarf night elf nightelf gnome draenei worgen pandaren dracthyr orc undead tauren troll blood"
               " bloodelf goblin void voidelf warrior paladin hunter rogue priest shaman mage warlock monk druid"
               " death knight deathknight demon demonhunter evoker nightborne").split()
        self.assertLessEqual(set(old), nl.RACE_CLASS_WORDS)  # the old set plus the review's example
        self.assertEqual((len(nl.FOREVER_RACES), len(nl.FOREVER_CLASSES)), (10, 9))
        self.assertIn("High Order Skyborne", nl.FOREVER_RACES)
        self.assertIn("Windshaper Skyborne", nl.FOREVER_RACES)
        for name in nl.RACE_CLASS_TABLE:
            parts = re.findall("[a-z]+", name.lower())
            joined = "".join(parts)
            deny = nl.build_denylist(["quillanor", joined, *parts], SALT)
            self.assertEqual(nl.denylist_words([{"name": joined.title(), "surname": parts[-1]}], None), [])
            spaced = (name, name.upper(), name.lower(), name.title())
            forms = spaced + tuple(f.replace(" ", sep) for f in spaced for sep in ("", "_", "-"))
            for form in forms:
                with self.subTest(name=name, form=form):
                    self.assertEqual(nl.scan_text(f"a {form} b", deny), [])
                    self.assertEqual(len(nl.scan_text(f"Quillanor the {form}", deny)), 1)  # not vacuous

    def test_near_misses_and_empty(self):
        for text in ("", "\n\n", "Quillanors xbrambleton fenwhistles", "velvet quokka", "Quokka Lodge", "Élodie"):
            with self.subTest(text=text):
                self.assertEqual(nl.scan_text(text, DENY), [])


class ScanTree(unittest.TestCase):
    def setUp(self):
        self.root = tree({"a.md": "ok\nThe Quillanor alt\n", "sub/b.py": "x = 'fenwhistle'\n",
                          "dist/p.zip": stored_zip("# brambleton\n"), "dist/q.zip": stored_zip("brambleton" * 9,
                          zipfile.ZIP_DEFLATED), "contract/v1/c.json": "{\"Quillanor\": 1}\n", "e.txt": ""})
        self.addCleanup(shutil.rmtree, self.root)

    def test_planted_words_are_found_by_path_and_line(self):
        hits, allowed = nl.scan_tree(self.root, DENY, {"contract/v1/c.json": 1})
        self.assertEqual([p for p, _, _ in hits], ["a.md", "dist/p.zip", "sub/b.py"])  # deflated q.zip is blind
        self.assertEqual([line for p, line, _ in hits if not p.endswith(".zip")], [2, 1])
        self.assertEqual(allowed, {"contract/v1/c.json": 1})
        self.assertTrue(nl.problems(hits, allowed, {"contract/v1/c.json": 1}, DENY)[0].startswith("a.md:2 "))

    def test_allowlist_is_exact(self):
        hits, allowed = nl.scan_tree(self.root, DENY, {"contract/v1/c.json": 2, "gone.json": 1})
        msgs = nl.problems([], allowed, {"contract/v1/c.json": 2, "gone.json": 1}, DENY)
        self.assertEqual(len(msgs), 2)
        self.assertEqual(nl.problems([], {"contract/v1/c.json": 1}, {"contract/v1/c.json": 1}, DENY), [])

    def test_messages_never_hold_the_word(self):
        hits, allowed = nl.scan_tree(self.root, DENY, {})
        msgs = nl.problems(hits, allowed, {}, DENY)
        self.assertEqual(len(msgs), 4)
        for msg in msgs:
            self.assertRegex(msg, r"^[\w./\[\]-]+:\d+ roster")
            self.assertFalse(any(w in msg.lower() for w in WORDS))

    def test_regenerate_prints_counts_only_and_keeps_the_salt(self):
        cfg = os.path.join(self.root, "config")
        os.makedirs(cfg)
        for name, doc in (("tracked_characters.local.json", {"characters": ROSTER}), ("guild.local.json", {"slug": GUILD})):
            with open(os.path.join(cfg, name), "w", encoding="utf-8") as fh:
                json.dump(doc, fh)
        run = lambda *a: subprocess.run([sys.executable, "-B", nl.__file__, "--regenerate", "--root", self.root, *a],  # noqa: E731
                                        capture_output=True, text=True)
        for args in (("--salt", SALT), ()):
            r = run(*args)
            self.assertEqual(r.returncode, 0)
            self.assertFalse(any(w in (r.stdout + r.stderr).lower() for w in WORDS + ["velvet", "quokka", "lodge"]))
            self.assertEqual(nl.load_denylist(os.path.join(cfg, "names_denylist.json")), DENY)
        os.remove(os.path.join(cfg, "guild.local.json"))
        self.assertEqual(run().returncode, 2)
        self.assertEqual(nl.load_denylist(os.path.join(cfg, "names_denylist.json")), DENY)


class Repo(unittest.TestCase):
    def test_denylist_file_format(self):
        with open(nl.DENYLIST, encoding="utf-8", newline="") as fh:
            raw = fh.read()
        doc = json.loads(raw)
        self.assertEqual(raw, nl.dump(doc))  # --regenerate writes the same bytes
        self.assertEqual(sorted(doc), ["algo", "entries", "format", "salt", "version"])
        self.assertEqual((doc["format"], doc["version"], doc["algo"]), ("names-denylist", 1, "sha256"))
        self.assertRegex(doc["salt"], r"^[0-9a-f]{32}$")
        self.assertTrue(doc["entries"] and all(re.fullmatch(r"[0-9a-f]{64}", e) for e in doc["entries"]))
        self.assertEqual(doc["entries"], sorted(set(doc["entries"])))
        self.assertEqual(nl.load_denylist(nl.DENYLIST), doc)

    def test_repo_is_clean_outside_the_exact_allowlist(self):
        self.assertEqual(nl.ALLOWLIST, {"contract/v1/addon-checks.schema.json": 1,
                                        "contract/v1/examples/waypoint-suggestions.json": 1,
                                        "contract/v1/seed/feature-catalog.json": 1})
        self.assertEqual(nl.ALLOWLIST_UNTIL, "KGD-contract-v1-names-paired")  # temporary, not permanent
        hits, allowed = nl.scan_tree(nl.ROOT, nl.load_denylist(nl.DENYLIST), nl.ALLOWLIST)
        self.assertEqual(nl.problems(hits, allowed, nl.ALLOWLIST, nl.load_denylist(nl.DENYLIST)), [])

    def test_failure_paths_redact_denylisted_words_in_file_names(self):
        root = tree({"notes/Quillanor-plan.md": "Quillanor\n", "sub/my_fenwhistle_2.txt": "fenwhistle\n", "ok/plain.md": "Quillanor\n"})
        self.addCleanup(shutil.rmtree, root)
        hits, allowed = nl.scan_tree(root, DENY, {})
        msgs = nl.problems(hits, allowed, {}, DENY)
        text = "\n".join(msgs).lower()
        for w in ("quillanor", "fenwhistle"):
            self.assertNotIn(w, text)
        self.assertIn("notes/[redacted]-plan.md", "\n".join(msgs))
        self.assertIn("sub/my_[redacted]_2.txt", "\n".join(msgs))
        self.assertIn("ok/plain.md:1", "\n".join(msgs))
        self.assertNotIn("sha256:", text)

    def test_scan_covers_the_zip_fixtures_and_new_files(self):
        files = set(nl.list_files(nl.ROOT))
        for rel in ("dist-pc/waypoint-pc.zip", "config/names_denylist.json", "tests/names_lint.py",
                    "tests/fixtures/daily_snapshot/full/expected.json", *nl.ALLOWLIST):
            self.assertIn(rel, files)
        self.assertNotIn("config/tracked_characters.local.json", files)

    def test_zips_are_stored_so_the_scan_sees_them(self):
        zips = [rel for rel in nl.list_files(nl.ROOT) if rel.endswith(".zip")]
        self.assertTrue(zips)
        for rel in zips:
            with zipfile.ZipFile(os.path.join(nl.ROOT, rel)) as z:
                self.assertEqual({i.compress_type for i in z.infolist()}, {zipfile.ZIP_STORED}, rel)

    @unittest.skipUnless(os.path.isfile(nl.ROSTER_LOCAL), "no local roster: the committed hashes still enforce")
    def test_denylist_is_current_with_the_local_roster(self):
        deny = nl.load_denylist(nl.DENYLIST)
        if not os.path.isfile(nl.GUILD_LOCAL):  # fail closed: without the guild file the guild words cannot be checked
            self.fail("local roster is present but the local guild file is missing; cannot prove the denylist is current")
        slug = nl.read_json(nl.GUILD_LOCAL)["slug"]
        want = set(nl.build_denylist(nl.denylist_words(nl.read_json(nl.ROSTER_LOCAL)["characters"], slug),
                                     deny["salt"])["entries"])
        self.assertEqual(want, set(deny["entries"]))  # digests only on failure


if __name__ == "__main__":
    unittest.main()
