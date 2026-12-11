"""KGD-verified-facts-loader: overrides loader, precedence and confidence labels (synthetic fixtures only)."""
import glob, io, json, os, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from scripts import verified_facts as vf  # noqa: E402

FX = os.path.join(ROOT, "tests", "fixtures", "verified_facts")
MISSING_LOG = "VERIFIED FACTS: overrides file not found; continuing with no overrides"
SHAPE = {"schema", "recorded_at", "kind", "profession", "recipe", "field", "value", "confidence", "evidence",
         "overrides", "reported_by"}
BANNED_LABEL = "verified" + " override"


def fx(name):
    return os.path.join(FX, name)


def read(path, mode="r"):
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as fh:
        return fh.read()


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    so, se = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = out, err
    try:
        rc = vf.main(list(args))
    finally:
        sys.stdout, sys.stderr = so, se
    return rc, out.getvalue(), err.getvalue()


def full_run():
    return run("--config", fx("config.json"), "--facts", fx("source_facts.json"))


class ParseTests(unittest.TestCase):
    def test_newest_line_per_key_wins_and_malformed_lines_are_skipped_and_counted(self):
        overrides, skipped = vf.parse_jsonl(read(fx("overrides.jsonl"), "rb"))
        self.assertEqual((len(overrides), skipped), (4, 4))  # BOM and CRLF lines parse; a later bad line never wins
        self.assertEqual(overrides[("recipe_learn_rank", "Tailoring", "Runecloth Belt", "learn_rank")]["value"], 215)
        self.assertIs(overrides[("profession_tool_rule", "Enchanting", "Runed rods (all)", "higher_rod_substitutes_lower")]["value"], True)

    def test_malformed_lines_never_raise(self):
        self.assertEqual(vf.parse_jsonl(read(fx("malformed.jsonl"), "rb")), ({}, 20))
        self.assertEqual(vf.parse_jsonl("[" * 200000), ({}, 1))  # too deep for the decoder: counted, not raised
        for blank in ("", "\n\n", b"", b" \r\n"):
            self.assertEqual(vf.parse_jsonl(blank), ({}, 0))

    def test_fixture_shape_and_placeholder_reporter(self):
        lines = (x.strip().lstrip("﻿") for x in read(fx("overrides.jsonl"), "rb").decode("utf-8", "replace").split("\n"))
        rows = [json.loads(x) for x in lines if x.startswith('{"schema":"verified-facts/v1","recorded_at"')]
        self.assertEqual(len(rows), 7)
        for o in rows:
            self.assertEqual((set(o), o["reported_by"]), (SHAPE, "Testowner"))


class ConfigTests(unittest.TestCase):
    def test_path_comes_from_config_relative_to_repo_root(self):
        self.assertEqual(vf.overrides_path(fx("config.json")), fx("overrides.jsonl"))
        doc = json.loads(read(os.path.join(ROOT, "config", "verified_facts.json")))
        self.assertEqual((doc["overrides_path"], os.path.isabs(doc["overrides_path"])), ("history/verified-facts.jsonl", False))
        with tempfile.TemporaryDirectory() as d:  # an absolute overrides_path is used as given
            with open(os.path.join(d, "c.json"), "w", encoding="utf-8") as fh:
                json.dump({"format": "waypoint-verified-facts", "overrides_path": fx("overrides.jsonl")}, fh)
            self.assertEqual(len(vf.load_overrides(os.path.join(d, "c.json"))[0]), 4)

    def test_no_hardcoded_box_path_or_file_name_in_code(self):
        src = read(os.path.join(ROOT, "scripts", "verified_facts.py"))
        for bad in ("/" + "workspace", "/" + "home/", "verified-facts" + ".jsonl", "history" + "/", BANNED_LABEL):
            self.assertNotIn(bad, src)
        self.assertNotIn(BANNED_LABEL, read(os.path.join(ROOT, "docs", "verified-facts.md")))

    def test_missing_config_or_overrides_file_means_no_overrides_and_one_log_line(self):
        for cfg in (fx("config_missing.json"), fx("no-such-config.json")):
            err = io.StringIO()
            self.assertEqual((vf.load_overrides(cfg, log=err), err.getvalue().splitlines()), (({}, 0), [MISSING_LOG]))

    def test_bad_config_is_one_fixed_error_exit_2(self):
        bad = sorted(glob.glob(fx("config_bad_*.json")))
        self.assertEqual(len(bad), 7)
        for cfg in bad:
            rc, out, err = run("--config", cfg)
            self.assertEqual((rc, out, len(err.splitlines())), (2, "", 1), cfg)
            self.assertEqual((err.startswith("verified_facts: FAILED: verified facts config "), FX in err), (True, False), cfg)


class LabelTests(unittest.TestCase):
    def setUp(self):
        rc, out, err = full_run()
        self.assertEqual(rc, 0, err)
        self.out, self.err, self.doc = out, err, json.loads(out)
        self.facts = {(f["recipe"], f["field"]): f for f in self.doc["facts"]}

    def pairs(self, recipe, field="learn_rank"):
        return [(v["value"], v["source"], v["override"]) for v in self.facts[(recipe, field)]["values"]]

    def test_output_shape_and_every_fact_has_source_and_confidence_label(self):
        self.assertEqual((self.doc["format"], self.doc["schema_version"], self.doc["skipped_malformed"]),
                         ("verified-facts", 1, 4))
        keys = [(f["kind"], f["profession"], f["recipe"], f["field"]) for f in self.doc["facts"]]
        self.assertEqual((keys, len(keys)), (sorted(keys), 6))
        for f in self.doc["facts"]:
            self.assertTrue({"value", "source", "confidence", "disagreement", "values"} <= set(f))
            self.assertTrue(f["source"] and f["values"] and f["confidence"] in vf.CONFIDENCE)
            for v in f["values"]:
                self.assertTrue(v["source"] and "value" in v)

    def test_override_beats_sources_and_disagreement_shows_override_first(self):
        f = self.facts[("Runecloth Belt", "learn_rank")]
        self.assertEqual((f["value"], f["source"], f["confidence"], f["disagreement"]),
                         (215, "in-game confirmation", "confirmed_in_game", True))
        self.assertEqual(self.pairs("Runecloth Belt"), [(215, "in-game confirmation", True),
                                                        (210, "Mastercraft static DB", False), (225, "ForeverDB", False)])

    def test_agreeing_and_single_sources(self):
        f = self.facts[("Bolt of Runecloth", "learn_rank")]
        self.assertEqual((f["value"], f["source"], f["confidence"], f["disagreement"]),
                         (205, "Mastercraft static DB", "two_sources_agree", False))
        f = self.facts[("Runecloth Gloves", "learn_rank")]
        self.assertEqual((f["value"], f["source"], f["confidence"]), (200, "ForeverDB", "single_source"))
        f = vf.resolve(("k", "p", "r", "f"), [{"source": "Mastercraft", "value": 1}, {"source": "Polestar", "value": 1}], None)
        self.assertEqual((f["source"], f["confidence"], f["disagreement"]),
                         ("warcraft-forever MCP/Polestar", "two_sources_agree", False))

    def test_label_describes_the_chosen_value_without_override(self):
        f = self.facts[("Runecloth Bag", "learn_rank")]  # two lower sources agree on 255; Wowhead Forever says 260
        self.assertEqual((f["value"], f["source"], f["confidence"], f["disagreement"]),
                         (260, "Wowhead Forever", "single_source", True))
        self.assertEqual(self.pairs("Runecloth Bag"), [(260, "Wowhead Forever", False),
                                                       (255, "Mastercraft static DB", False), (255, "ForeverDB", False)])
        rows = [{"source": "ForeverDB", "value": 3}, {"source": "in-game", "value": 4}]
        f = vf.resolve(("k", "p", "r", "f"), rows, None)
        self.assertEqual((f["value"], f["source"], f["confidence"], f["disagreement"]),
                         (4, "in-game confirmation", "confirmed_in_game", True))

    def test_unconfirmed_override_is_labelled_and_ranks_last(self):
        f = self.facts[("Lesser Wizard Oil", "formula_required_level")]
        self.assertEqual((f["value"], f["source"], f["confidence"], f["disagreement"]),
                         (15, "unconfirmed override", "single_source", True))
        self.assertEqual(self.pairs("Lesser Wizard Oil", "formula_required_level"),
                         [(15, "unconfirmed override", True), (10, "Wowhead Forever", False)])
        ov = {"value": 7, "confidence": "single_source", "overrides": []}
        self.assertEqual(vf.resolve(("k", "p", "r", "f"), [{"source": "ForeverDB", "value": 7}], ov)["source"], "ForeverDB")
        ov["overrides"] = [{"source": "Wowhead Forever", "value": 7}]
        self.assertEqual(vf.resolve(("k", "p", "r", "f"), [], ov)["source"], "Wowhead Forever")
        self.assertNotIn(BANNED_LABEL, self.out + self.err)

    def test_rod_rule_override_covers_lower_rods(self):
        f = self.facts[("Runed rods (all)", "higher_rod_substitutes_lower")]
        self.assertEqual((f["value"], f["confidence"], f["disagreement"]), (True, "confirmed_in_game", True))
        self.assertEqual(self.pairs("Runed rods (all)", "higher_rod_substitutes_lower"),
                         [(True, "in-game confirmation", True), (False, "Classic behavior / Forever beta", False)])

    def test_evidence_and_reporter_never_copied(self):
        for word in ("Testowner", "placeholder evidence", "evidence", "reported_by", "recorded_at"):
            self.assertNotIn(word, self.out + self.err)

    def test_trust_order_and_aliases(self):
        self.assertEqual(vf.TRUST_ORDER, ("in-game confirmation", "saved addon data", "Wowhead Forever",
                                          "warcraft-forever MCP/Polestar", "Mastercraft static DB", "ForeverDB",
                                          "unconfirmed override"))
        self.assertEqual((vf.TRUST_ORDER[-1], vf.UNCONFIRMED), ("unconfirmed override",) * 2)
        self.assertLess(vf.rank("ForeverDB"), vf.rank(vf.UNCONFIRMED))
        self.assertLess(vf.rank(vf.UNCONFIRMED), vf.rank("Classic behavior / Forever beta"))
        self.assertEqual([vf.trust_name(x) for x in ("Mastercraft", "Polestar Tailoring guide", "Classic behavior / Forever beta")],
                         ["Mastercraft static DB", "warcraft-forever MCP/Polestar", "Classic behavior / Forever beta"])


class CliTests(unittest.TestCase):
    def test_deterministic_bytes_and_summary(self):
        a, b = full_run(), full_run()
        self.assertEqual(a, b)
        self.assertTrue(a[1].endswith("}\n") and a[1].isascii() and "\r" not in a[1])
        self.assertEqual(a[2].splitlines(), ["verified facts: 6 facts, 4 overrides, 4 malformed lines skipped"])

    def test_out_file_matches_stdout(self):
        rc, out, _ = full_run()
        with tempfile.TemporaryDirectory() as d:
            rc2, out2, _ = run("--config", fx("config.json"), "--facts", fx("source_facts.json"), "--out", d + "/o.json")
            self.assertEqual((read(d + "/o.json", "rb"), rc, rc2, out2), (out.encode(), 0, 0, ""))

    def test_bad_argument_facts_or_out_exit_2_without_path(self):
        cfg = ("--config", fx("config.json"))
        for args in (("--nope",), cfg + ("--facts", fx("facts_bad.json")), cfg + ("--facts", fx("config_bad_utf8.json")),
                     cfg + ("--facts", fx("config_bad_json.json")), cfg + ("--out", fx("no-such-dir/o.json"))):
            rc, out, err = run(*args)
            self.assertEqual((rc, out, len(err.splitlines()), err.startswith(vf.PREFIX), FX in err), (2, "", 1, True, False), args)


if __name__ == "__main__":
    unittest.main()
