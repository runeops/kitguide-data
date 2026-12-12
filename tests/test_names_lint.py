"""KGD-names-lint-v1: the salted-hash name lint (tests/names_lint.py, docs/names-lint.md). One table row per I and O case.

Synthetic roster, guild and salt only; a failure shows redacted paths, lines and counts, never a word.
"""
import ast, contextlib, io, json, os, shutil, stat, sys, tempfile, unittest, zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import names_lint as nl  # noqa: E402

SALT = os.urandom(16).hex()
ROSTER = [{"name": "Quillanor", "surname": "Brambleton"}, {"name": "Quillanor", "surname": "\u00c9lodie"},
          {"name": "Ix", "surname": "D'rovan-Vex"}, {"name": "Idril", "surname": "Gnome"}]
SLUG = "velvet-quokka-lodge"
OWNER = "Zowner"
WORDS, UNHASHABLE, NAMES = nl.denylist_words(ROSTER, SLUG, OWNER)
DENY = nl.build_denylist(WORDS, SALT)
EXTRA = ("Zarqueth Vellimore", "Orlenna")  # synthetic guildmate and off-roster character
DENYLIST_FLOOR = 30  # entries after the guildmate sweep; raise it when the denylist grows, never lower it
SECRETS = ("quillanor", "brambleton", "elodie", "drovanvex", "idril", "velvetquokkalodge", "ix", "zowner")


def tree(files):
    root = tempfile.mkdtemp()
    for rel, data in files.items():
        path = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    return root


def zipped(text, kind=zipfile.ZIP_STORED):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", kind) as z:
        z.writestr(zipfile.ZipInfo("m/x.py", (1980, 1, 1, 0, 0, 0)), text, kind)
    return buf.getvalue()


def lines(text):
    return sorted({no for no, _ in nl.scan_text(text, DENY)})


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = nl.main(argv)
    return rc, out.getvalue(), err.getvalue()


def local_files(root, roster, slug, owner=OWNER):
    os.makedirs(os.path.join(root, "config"), exist_ok=True)
    for name, doc in (("tracked_characters.local.json", {"format": "waypoint-tracked-characters", "schema_version": 1, "characters": roster, **({"owner": owner} if owner else {})}), ("guild.local.json", {"slug": slug})):
        with open(os.path.join(root, "config", name), "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
    return root


class Inputs(unittest.TestCase):
    """I1-I11: what the scan catches."""

    def test_i1_to_i6_forms_are_found(self):
        table = {
            "I1": ("QUILLANOR", "quillanor", "QuIlLaNoR"),
            "I2": ("ix", "IX", "the Ix alt"),
            "I3": ("\u00e9lodie", "\u00c9LODIE", "elodie", "e\u0301lodie", "\u00c9lodie", "\u0131dril", "\u0130dril", "IDRIL"),
            "I4": ("D'rovan-Vex", "d.rovan.vex", "drovan2vex", "d-rovan-vex", "DrovanVex"),
            "I5": ("quillanor_brambleton", "x-brambleton-y", "Velvet Quokka Lodge", "velvet-quokka-lodge", "VELVET_QUOKKA_LODGE",
                   "velvetquokkalodge"),
            "I6": ("QuillanorBrambleton", "xQuillanor", "myVelvetQuokkaLodgeNow"),
        }
        for case, forms in table.items():
            for form in forms:
                with self.subTest(case=case, form=form.encode("unicode_escape")):
                    self.assertEqual(lines(f"ok\n{form}\nok"), [2])

    def test_i7_paths_are_scanned_at_line_zero(self):
        root = tree({"notes/Quillanor-plan.md": "clean\n", "Brambleton/readme.md": "clean\n", "ok/plain.md": "clean\n"})
        self.addCleanup(shutil.rmtree, root)
        try:
            os.symlink("plain.md", os.path.join(root, "ok", "idril.lnk"))
        except OSError:
            pass
        hits, _, bad = nl.scan_tree(root, DENY, {})
        self.assertEqual(sorted((p, n) for p, n, _ in hits)[:2], [("Brambleton/readme.md", 0), ("notes/Quillanor-plan.md", 0)])
        self.assertEqual(len(hits), 3 if os.path.islink(os.path.join(root, "ok", "idril.lnk")) else 2)
        self.assertEqual(bad, [])

    def test_i8_encodings_and_stored_zip_members(self):
        text = "x\n\u00c9lodie\n"
        root = tree({"u8.txt": text, "u16.txt": b"\xff\xfe" + text.encode("utf-16-le"), "l1.txt": "Quillanor \xe9\n".encode("latin-1"),
                     "stored.zip": zipped(text), "deflated.zip": zipped(text, zipfile.ZIP_DEFLATED)})
        self.addCleanup(shutil.rmtree, root)
        hits, _, _ = nl.scan_tree(root, DENY, {})
        self.assertEqual(sorted({p for p, _, _ in hits}), ["l1.txt", "stored.zip", "u16.txt", "u8.txt"])  # deflated is I11
        self.assertEqual({(p, n) for p, n, _ in hits if p != "l1.txt"}, {("u8.txt", 2), ("u16.txt", 2), ("stored.zip", 2)})

    def test_i9_race_and_class_words_are_never_hits(self):
        deny = nl.build_denylist(["gnome", "nightelf", "deathknight", "druid", "highorderskyborne", "quillanor"], SALT)
        self.assertEqual([n for n, _ in nl.scan_text("Gnome\nNight Elf\ndeath_knight\nDRUID\nHigh Order Skyborne\nQuillanor", deny)], [6])
        self.assertEqual(nl.denylist_words([{"name": "Gnome", "surname": "Quillanor"}], None)[0], ["quillanor"])

    def test_the_owner_value_joins_the_denylist_and_regenerate_catches_it(self):
        self.assertEqual(nl.denylist_words(ROSTER, SLUG, OWNER)[0], sorted({*nl.denylist_words(ROSTER, SLUG)[0], "zowner"}))
        root = local_files(tempfile.mkdtemp(), ROSTER, SLUG)
        self.addCleanup(shutil.rmtree, root)
        self.assertEqual(run(["--regenerate", "--root", root, "--salt", SALT])[0], 0)
        self.assertEqual(nl.scan_text("the Zowner alt", nl.read_json(os.path.join(root, "config", "names_denylist.json"))), [(1, nl.digest("zowner", SALT)[:8])])

    def test_i10_unhashable_names_fail_closed(self):
        for bad in ("X", "1", "'", "a-b-c-d", ""):
            with self.subTest(bad=bad):
                self.assertIsNone(nl.name_word(bad))
        self.assertEqual(nl.denylist_words([{"name": "X", "surname": "a-b-c-d"}, {"name": "Okay", "surname": "Name"}], "y")[1], 3)
        root = local_files(tempfile.mkdtemp(), [{"name": "Okname", "surname": "X1"}], SLUG)
        self.addCleanup(shutil.rmtree, root)
        rc, out, err = run(["--regenerate", "--root", root])
        self.assertEqual((rc, out, err), (2, "", "names lint: cannot regenerate: 1 names under 2 letters or over 3 runs, 0 not caught\n"))
        self.assertFalse(os.path.exists(os.path.join(root, "config", "names_denylist.json")))

    def test_i11_documented_limits_are_not_caught(self):
        for form in ("Quillanors", "xquillanorx", "Quill\nanor", "&#81;uillanor", "qu\u0456llanor", "ixion", "mix it"):
            with self.subTest(form=form.encode("unicode_escape")):
                self.assertEqual(lines(form), [])
        root = tree({"d.zip": zipped("Quillanor", zipfile.ZIP_DEFLATED)})
        self.addCleanup(shutil.rmtree, root)
        self.assertEqual(nl.scan_tree(root, DENY, {})[0], [])


class Outputs(unittest.TestCase):
    """O1-O8: what the lint prints."""

    def setUp(self):
        self.root = tree({"sub/b.py": "x\nQuillanor\n", "notes/Quillanor-plan.md": "clean\n", "contract/v1/c.json": "Quillanor\n",
                          "QuIlLaNoR.md": "ok\n", "clean.md": "ok\n"})
        self.addCleanup(shutil.rmtree, self.root)
        self.cfg = os.path.join(self.root, "config")
        os.makedirs(self.cfg)
        with open(os.path.join(self.cfg, "names_denylist.json"), "w", encoding="utf-8") as fh:
            fh.write(nl.dump(DENY))

    def test_o1_o2_hit_and_allowlist_lines(self):
        hits, allowed, bad = nl.scan_tree(self.root, DENY, {"contract/v1/c.json": 2})
        msgs = nl.problems(hits, allowed, {"contract/v1/c.json": 2}, DENY, bad)
        self.assertEqual(msgs, ["[redacted]:0 roster or guild word; use a placeholder", "notes/[redacted]:0 roster or guild word; use a placeholder",
                                "sub/b.py:2 roster or guild word; use a placeholder", "contract/v1/c.json: 1 hits, allowlist says 2"])

    def test_o3_unreadable_file_is_a_problem(self):
        path = os.path.join(self.root, "clean.md")
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, stat.S_IRUSR | stat.S_IWUSR)
        if os.access(path, os.R_OK):
            self.skipTest("root can read anything")
        hits, allowed, bad = nl.scan_tree(self.root, DENY, {})
        self.assertEqual(nl.problems([], allowed, {}, DENY, bad), ["clean.md: unreadable"])

    def test_o4_bad_denylist_is_a_fixed_string(self):
        with open(os.path.join(self.cfg, "names_denylist.json"), "w", encoding="utf-8") as fh:
            fh.write('{"entries": ["Quillanor"]}')
        self.assertEqual(run(["--root", self.root]), (2, "", nl.SAFE_FALLBACK + "\n"))
        os.remove(os.path.join(self.cfg, "names_denylist.json"))
        self.assertEqual(run(["--root", self.root])[2], nl.SAFE_FALLBACK + "\n")

    def test_o5_o6_regenerate_prints_counts_or_the_exception_type(self):
        self.assertEqual(run(["--regenerate", "--root", self.root]), (2, "", "names lint: cannot regenerate (FileNotFoundError); need the local roster and guild files\n"))
        local_files(self.root, ROSTER, SLUG)
        rc, out, err = run(["--regenerate", "--root", self.root, "--salt", SALT])
        self.assertEqual((rc, out, err), (0, f"names_denylist.json: {len(WORDS)} entries from {len(NAMES)} names\n", ""))
        self.assertEqual(nl.load_denylist(os.path.join(self.cfg, "names_denylist.json")), DENY)
        self.assertTrue(run(["--regenerate", "--root", self.root, "--salt", "zz"])[2].startswith("names lint: cannot regenerate (ValueError);"))

    def test_o7_any_other_exception_is_one_line_without_a_traceback(self):
        with mock.patch.object(nl, "scan_tree", side_effect=RuntimeError("Quillanor")):
            self.assertEqual(run(["--root", self.root]), (2, "", "names lint: internal error (RuntimeError)\n"))
        with self.assertRaises(SystemExit) as stop, contextlib.redirect_stderr(io.StringIO()) as err:
            nl.main(["--bogus=Quillanor"])  # argparse would print usage and echo the argument
        self.assertEqual((stop.exception.code, err.getvalue()), (2, nl.SAFE_FALLBACK + "\n"))

    def test_o8_every_emitted_line_passes_the_lint_and_holds_no_word(self):
        with mock.patch.object(nl, "ALLOWLIST", {"contract/v1/x.json": 1, "contract/v1/y.json": 1, "contract/v1/z.json": 1}):
            rc, out, err = run(["--root", self.root])
        self.assertEqual(rc, 1)
        text = out + err
        self.assertEqual(nl.scan_text(text, DENY), [])
        for word in SECRETS:
            self.assertNotIn(word, text.lower())
        self.assertNotIn("sha256", text)
        self.assertEqual(text.count("\n"), 8)  # 4 hits, 3 allowlist mismatches, the count line

    def test_name_split_across_path_components_is_found_and_the_output_rescans_clean(self):
        root = tree({"quil/lanor.txt": "clean\n", "notes/ok.md": "clean\n"})
        self.addCleanup(shutil.rmtree, root)
        hits, allowed, bad = nl.scan_tree(root, DENY, {})
        msgs = nl.problems(hits, allowed, {}, DENY, bad)
        self.assertEqual(msgs, ["[redacted-path]:0 roster or guild word; use a placeholder"])
        self.assertEqual(nl.scan_text("\n".join(msgs), DENY), [])
        self.assertEqual(nl.emit("[redacted-path] quil/lanor quil/lanor", DENY, "x"), nl.SAFE_FALLBACK)

    def test_currency_check_passes_fails_closed_or_skips_by_the_local_files_present(self):
        root = local_files(tempfile.mkdtemp(), ROSTER, SLUG)
        self.addCleanup(shutil.rmtree, root)
        roster, guild, deny, extras = (os.path.join(root, "config", n) for n in ("tracked_characters.local.json", "guild.local.json", "names_denylist.json", "names_extra.local.json"))
        for path, text in ((deny, nl.dump(DENY)), (extras, '{"format": "names-extra", "version": 1}')):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        check = Repo("test_denylist_is_current_with_the_local_roster")
        with mock.patch.object(nl, "ROSTER_LOCAL", roster), mock.patch.object(nl, "GUILD_LOCAL", guild), mock.patch.object(nl, "DENYLIST", deny), mock.patch.object(nl, "EXTRAS_LOCAL", extras):
            check.test_denylist_is_current_with_the_local_roster()  # roster + guild + extras + current denylist
            for gone, outcome, text in ((extras, AssertionError, "local extras file is missing"), (guild, AssertionError, "local guild file is missing"), (roster, unittest.SkipTest, "no local roster")):
                os.remove(gone)
                with self.assertRaisesRegex(outcome, text):
                    check.test_denylist_is_current_with_the_local_roster()

    def test_hostile_denylist_every_emitted_line_rescans_clean(self):
        strings = [v for k, v in vars(nl).items() if k.isupper() and isinstance(v, str)] + [
            "unreadable", "hits, allowlist says", "[redacted]", "names lint: problems", "names_denylist.json: entries from names",
            "names lint: cannot regenerate need the local roster and guild files", "names lint: internal error", "local guild file is missing",
            f"names lint: cannot regenerate: 1 names under 2 letters or over {nl.MAX_RUNS} runs, 0 not caught"]
        strings += [f"names lint: cannot regenerate ({n}); names lint: internal error ({n})" for n in ("FileNotFoundError", "ValueError", "KeyError", "RuntimeError")]
        hostile = nl.build_denylist(sorted({w for x in strings for h in (True, False) for w in nl.tokens(x, humps=h)}), SALT)
        root = tree({"sub/b.py": "x\nQuillanor\n", "quil/lanor.txt": "c\n", "contract/v1/c.json": "Quillanor\n"})
        self.addCleanup(shutil.rmtree, root)
        os.makedirs(os.path.join(root, "config"))
        path = os.path.join(root, "config", "names_denylist.json")
        outputs = []
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(nl.dump(hostile))
        outputs += list(run(["--root", root])[1:])
        with mock.patch.object(nl, "scan_tree", side_effect=RuntimeError("x")):
            outputs += list(run(["--root", root])[1:])
        outputs += list(run(["--regenerate", "--root", root])[1:])
        local_files(root, ROSTER, SLUG)
        outputs += list(run(["--regenerate", "--root", root, "--salt", SALT])[1:])
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(nl.dump(hostile))  # the successful regenerate replaced it
        outputs += list(run(["--regenerate", "--root", root, "--salt", "zz"])[1:])
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("{")
        outputs += list(run(["--root", root])[1:])
        self.assertEqual([l for o in outputs for l in o.split("\n") if nl.scan_text(l, hostile)], [])
        self.assertEqual(nl.SAFE_FALLBACK, "[*]")

class Extras(unittest.TestCase):
    """Box-only extras (config/names_extra.local.json) join the denylist through ONE loader."""
    def setUp(self):
        self.root = local_files(tempfile.mkdtemp(), ROSTER, SLUG)
        self.addCleanup(shutil.rmtree, self.root)

    def extras(self, doc):
        with open(os.path.join(self.root, "config", "names_extra.local.json"), "w", encoding="utf-8") as fh:
            fh.write(doc if isinstance(doc, str) else json.dumps(doc))

    def test_missing_file_adds_nothing_and_a_bad_file_fails_closed(self):
        self.assertEqual(nl.load_extras(os.path.join(self.root, "absent.json")), ())
        deny = os.path.join(self.root, "config", "names_denylist.json")
        for bad in ("not json", "", '{"format": "names-extra",', "[]", '{"format": "x", "version": 1}', '{"format": "names-extra", "version": 1, "stray": []}',
                    '{"format": "names-extra", "version": 1, "guildmates": [1]}', '{"format": "names-extra", "version": 1, "other": [" "]}'):
            self.extras(bad)
            with open(deny, "w", encoding="utf-8") as fh:
                fh.write(nl.dump(DENY))
            rc, out, err = run(["--regenerate", "--root", self.root, "--salt", SALT])
            self.assertEqual((rc, out, err.split(";")[0]), (2, "", "names lint: cannot regenerate (ValueError)"))
            self.assertEqual(nl.load_denylist(deny), DENY)  # untouched
            with self.assertRaises(ValueError) as got:
                nl.load_extras(os.path.join(self.root, "config", "names_extra.local.json"))
            self.assertEqual((type(got.exception).__name__, str(got.exception)), ("ValueError", "names lint: bad extras file"))

    def test_regenerate_hashes_extras_and_the_scan_finds_them_in_a_stored_zip_member(self):
        self.extras({"format": "names-extra", "version": 1, "guildmates": [EXTRA[0]], "characters": [EXTRA[1]], "other": []})
        self.assertEqual(run(["--regenerate", "--root", self.root, "--salt", SALT])[0], 0)
        deny = nl.load_denylist(os.path.join(self.root, "config", "names_denylist.json"))
        self.assertEqual(deny, nl.build_denylist(nl.denylist_words(ROSTER, SLUG, OWNER, EXTRA)[0], SALT))
        scan = tree({"dist/x.zip": zipped("a = 'zarqueth vellimore'\n"), "b.md": "Orlenna\n", "c.md": "clean\n"})
        self.addCleanup(shutil.rmtree, scan)
        self.assertEqual(sorted({rel for rel, _, _ in nl.scan_tree(scan, deny, {})[0]}), ["b.md", "dist/x.zip"])
        paths = tree({"notes/Orlenna.md": "clean\n", "notes/zarqueth_vellimore.txt": "clean\n", "notes/ok.md": "clean\n"})
        self.addCleanup(shutil.rmtree, paths)
        self.assertEqual(sorted(nl.scan_tree(paths, deny, {})[0]),
                         [("notes/Orlenna.md", 0, nl.digest("orlenna", SALT)[:8]),
                          ("notes/zarqueth_vellimore.txt", 0, nl.digest("zarquethvellimore", SALT)[:8])])

    def test_pin_one_extras_loader_called_by_regenerate(self):
        mod = ast.parse(open(nl.__file__, encoding="utf-8").read())
        self.assertEqual([n.name for n in ast.walk(mod) if isinstance(n, ast.FunctionDef)].count("load_extras"), 1)
        regen = next(n for n in mod.body if isinstance(n, ast.FunctionDef) and n.name == "regenerate")
        self.assertIn("load_extras", {c.func.id for c in ast.walk(regen) if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)})
        repo = os.path.dirname(HERE)
        readers = [rel for rel in nl.list_files(repo) if rel.endswith(".py") and "names_extra" in open(os.path.join(repo, rel), encoding="utf-8", errors="replace").read()]
        self.assertEqual(readers, ["tests/names_lint.py", "tests/test_names_lint.py"])


class Repo(unittest.TestCase):
    def test_denylist_file_format(self):
        doc = nl.load_denylist(nl.DENYLIST)
        self.assertEqual((doc["format"], doc["version"], doc["algo"], len(doc["salt"])), ("names-denylist", 1, "sha256", 32))
        self.assertEqual(doc["entries"], sorted(set(doc["entries"])))
        self.assertGreaterEqual(len(doc["entries"]), DENYLIST_FLOOR)  # an emptied extras file cannot shrink it unnoticed

    def test_repo_is_clean_outside_the_notice_line(self):
        self.assertEqual(nl.ALLOWLIST, {"NOTICE": 2})
        deny = nl.load_denylist(nl.DENYLIST)
        hits, allowed, bad = nl.scan_tree(os.path.dirname(HERE), deny, nl.ALLOWLIST)
        self.assertEqual(nl.problems(hits, allowed, nl.ALLOWLIST, deny, bad), [])
        self.assertEqual(allowed, nl.ALLOWLIST)

    def test_zips_are_stored_so_the_scan_sees_them(self):
        for rel in nl.list_files(os.path.dirname(HERE)):
            if rel.endswith(".zip"):
                with zipfile.ZipFile(os.path.join(os.path.dirname(HERE), rel)) as z:
                    if {i.compress_type for i in z.infolist()} != {zipfile.ZIP_STORED}:  # O8: never the path in an assertion message
                        self.fail("a tracked zip has a member that is not stored (path withheld)")

    def test_denylist_is_current_with_the_local_roster(self):
        if not os.path.isfile(nl.ROSTER_LOCAL):  # decided when the test runs, never at import
            self.skipTest("no local roster: the committed hashes still enforce")
        if not os.path.isfile(nl.GUILD_LOCAL):  # fail closed: the guild words cannot be checked without the guild file
            self.fail("local roster is present but the local guild file is missing; cannot prove the denylist is current")
        if not os.path.isfile(nl.EXTRAS_LOCAL):  # fail closed: the extras hashes cannot be checked without it
            self.fail("local roster is present but the local extras file is missing; cannot prove the denylist is current")
        deny = nl.load_denylist(nl.DENYLIST)
        local = nl.read_json(nl.ROSTER_LOCAL)
        words, unhashable, names = nl.denylist_words(local["characters"], nl.read_json(nl.GUILD_LOCAL)["slug"], local.get("owner"),
                                                     nl.load_extras(nl.EXTRAS_LOCAL))
        self.assertEqual((unhashable, nl.roundtrip_failures(names, deny)), (0, 0))  # counts only
        self.assertEqual(nl.build_denylist(words, deny["salt"]), deny)


if __name__ == "__main__":
    unittest.main()
