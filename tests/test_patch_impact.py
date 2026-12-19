"""KGD-coach-patch-impact-v1: waypoint.patch_impact, the offline patch-impact matcher (docs/patch-impact.md).
Synthetic placeholders only (Goldfix, Test, Alpha). Refresh the golden: python3 -B tests/test_patch_impact.py --write"""
import json, os, re, socket, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT]

from waypoint import patch_impact as pi  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "patch_impact")
STAMP = "2026-12-02T00:00:00Z"
URL = "https://news.blizzard.com/en-us/article/{}/synthetic"


def load(name):
    with open(os.path.join(FIX, name), "rb") as fh:
        return fh.read()


def golden():
    return pi.dumps(pi.build(load("news-items.json"), load("addons.json"), STAMP))


def write():
    with open(os.path.join(FIX, "expected.json"), "wb") as fh:
        fh.write(golden())


def item(n=1, title="Synthetic notes", headings=(), published="2026-12-01T00:00:00Z", url=None):
    return {"id": f"news:{n}", "url": url or URL.format(n), "title": title, "published_at": published,
            "headings": list(headings)}


def news(*items):
    return {"format": "patch-impact-news-items", "schema_version": 1, "items": list(items)}


def addons(*pairs):
    return {"format": "patch-impact-addons", "schema_version": 1,
            "addons": [{"name": name, "folders": list(folders)} for name, folders in pairs]}


GOLDFIX = ("Goldfix Bars", ["GoldfixBars", "GoldfixBars_Options"])


def matches(headings=(), title="Synthetic notes", *pairs):
    return pi.build(news(item(headings=headings, title=title)), addons(*(pairs or (GOLDFIX,))), STAMP)["matches"]


def picks(rows):
    return [(r["heading"], r["heading_from"], r["confidence"], r["matched_on"], r["matched_text"]) for r in rows]


class Golden(unittest.TestCase):
    def test_golden_bytes(self):
        self.assertEqual(golden(), load("expected.json"))

    def test_shuffled_input_same_bytes(self):
        items, mods = json.loads(load("news-items.json")), json.loads(load("addons.json"))
        items["items"].reverse(), mods["addons"].reverse()
        self.assertEqual(pi.dumps(pi.build(items, mods, STAMP)), load("expected.json"))


class Matching(unittest.TestCase):
    def test_folder_in_heading_likely_folder(self):
        self.assertEqual(picks(matches(["Goldfix Bars Options"])),
                         [("Goldfix Bars Options", "heading", "likely", "folder", "GoldfixBars_Options")])

    def test_name_in_title_likely_name(self):
        rows = matches([], "Alpha Quest Log notes", ("Alpha Quest Log", ["AQL"]))
        self.assertEqual(picks(rows), [("Alpha Quest Log notes", "title", "likely", "name", "Alpha Quest Log")])

    def test_camelcase_folder_matches_spaced_heading(self):
        rows = matches(["Goldfix Bars"], "Synthetic notes", ("Goldfix Display", ["GoldfixBars"]))
        self.assertEqual(picks(rows), [("Goldfix Bars", "heading", "likely", "folder", "GoldfixBars")])

    def test_long_token_alone_possible(self):
        self.assertEqual(picks(matches(["Goldfix"])), [("Goldfix", "heading", "possible", "token", "goldfix")])

    def test_stop_only_heading_nothing(self):
        self.assertEqual(matches(["Bars", "Tooltips", "Bars Tooltips"], "Synthetic notes", GOLDFIX,
                                 ("Alpha Tooltips", ["Tooltips"]), ("Bars", ["Bars"])), [])

    def test_four_char_token_alone_nothing(self):
        self.assertEqual(matches(["Test", "Test Bars"], "Synthetic notes", ("Test Frames", ["TestFrames"])), [])

    def test_one_match_per_heading_likely_wins(self):
        rows = matches(["Goldfix Bars", "Goldfix Bars", "Goldfix"], "Goldfix Bars")
        self.assertEqual(picks(rows), [("Goldfix", "heading", "possible", "token", "goldfix"),
                                       ("Goldfix Bars", "heading", "likely", "folder", "GoldfixBars")])

    def test_no_match_no_row(self):
        doc = pi.build(news(item(headings=["Classes"])), addons(GOLDFIX, ("Test Bags", ["TestBags"])), STAMP)
        self.assertEqual((doc["matches"], doc["counts"]), ([], {"items": 1, "addons": 2, "matches": 0}))

    def test_case_insensitive_and_nfkc(self):
        for text in ("GOLDFIX bars", "goldfix-bars", "Ｇｏｌｄｆｉｘ Ｂａｒｓ", "goldfix_bars"):
            self.assertEqual(picks(matches([text])), [(text, "heading", "likely", "folder", "GoldfixBars")], text)

    def test_tokens(self):
        self.assertEqual(pi.tokens("UIFrame_GoldfixBars2-x"), ["ui", "frame", "goldfix", "bars", "2", "x"])
        self.assertLessEqual(len(pi.STOP), 25)


class Output(unittest.TestCase):
    def setUp(self):
        self.doc = pi.read(load("expected.json"))

    def test_fields_and_reason(self):
        self.assertEqual(self.doc["evidence_note"], pi.EVIDENCE_NOTE)
        self.assertTrue(self.doc["matches"])
        for row in self.doc["matches"]:
            self.assertEqual(list(row), ["addon", "source", "heading", "heading_from", "confidence", "matched_on",
                                         "matched_text", "reason"])
            self.assertEqual(list(row["source"]), ["id", "url", "title", "published_at", "age_days"])
            self.assertEqual(row["reason"], pi.REASONS[row["matched_on"]])

    def test_counts_and_order(self):
        rows = self.doc["matches"]
        self.assertEqual(self.doc["counts"], {"items": 5, "addons": 5, "matches": len(rows)})
        key = [(r["addon"].casefold(), -pi.epoch(r["source"]["published_at"]), r["source"]["id"], r["heading_from"],
                r["heading"]) for r in rows]
        self.assertEqual(key, sorted(key))
        self.assertEqual({r["source"]["age_days"] for r in rows}, {0, 3, 12})

    def test_dumps_stable_and_round_trip(self):
        self.assertEqual(golden(), golden())
        self.assertEqual(pi.read(pi.dumps(self.doc)), self.doc)
        reordered = dict(reversed(list(self.doc.items())))
        self.assertEqual(pi.dumps(reordered), load("expected.json"))

    def test_schema_rejects(self):
        cases = [lambda d: d["matches"][0].update(extra=1), lambda d: d["matches"][0].pop("reason"),
                 lambda d: d["matches"][0].update(confidence="maybe"), lambda d: d.update(evidence_note="x"),
                 lambda d: d["counts"].update(matches=99), lambda d: d["matches"][0].update(reason="x"),
                 lambda d: d["matches"][0]["source"].update(age_days=99), lambda d: d["matches"].reverse(),
                 lambda d: d["matches"][0].update(matched_on="token")]
        for i, change in enumerate(cases):
            doc = json.loads(load("expected.json"))
            change(doc)
            with self.assertRaises(pi.PatchImpactError, msg=i):
                pi.read(json.dumps(doc).encode())


class Refusals(unittest.TestCase):
    MARK = "Goldfixmark"

    def refused(self, items=None, mods=None, stamp=STAMP, hide=MARK):
        with self.assertRaises(pi.PatchImpactError) as caught:
            pi.build(items if items is not None else news(item()), mods if mods is not None else addons(GOLDFIX),
                     stamp)
        self.assertNotIn(hide, str(caught.exception))
        return str(caught.exception)

    def test_urls(self):
        for url in ("https://example.com/Goldfixmark", "http://news.blizzard.com/Goldfixmark",
                    "https://user" + chr(64) + "news.blizzard.com/Goldfixmark", "https://news.blizzard.com/a Goldfixmark",
                    "https://[Goldfixmark/"):
            self.refused(news(item(url=url)))

    def test_duplicates(self):
        self.refused(news(item(1, self.MARK), item(1)))
        self.refused(mods=addons(("Goldfixmark", ["A1"]), ("GOLDFIXMARK", ["A2"])))
        self.refused(mods=addons(("Goldfix A", ["Goldfixmark"]), ("Goldfix B", ["goldfixmark"])))
        self.refused(mods=addons(("Goldfix A", ["Goldfixmark", "Goldfixmark"])))
        self.refused(b'{"format": "patch-impact-news-items", "format": "Goldfixmark", "schema_version": 1}')

    def test_empty_after_trim(self):
        self.refused(news(item(headings=["  \t"])))
        self.refused(news(item(title=" ")))
        self.refused(mods=addons((" ", ["GoldfixBars"])))
        self.refused(mods=addons(("Goldfix Bars", [" "])))
        self.refused(mods=addons(("Goldfix Bars", ["Interface\\AddOns\\Goldfixmark"])))

    def test_limits(self):
        long = self.MARK * 30
        self.refused(news(*[item(n) for n in range(501)]))
        self.refused(news(item(headings=["Goldfix"] * 201)))
        self.refused(mods=addons(*[(f"Goldfix {n}", [f"G{n}"]) for n in range(501)]))
        self.refused(mods=addons(("Goldfix Bars", [f"G{n}" for n in range(21)])))
        self.refused(news(item(title=long)))
        self.refused(news(item(headings=[long])))
        self.refused(mods=addons((long, ["G"])))

    def test_format_and_version(self):
        for key, value in (("format", "Goldfixmark"), ("schema_version", 2), ("schema_version", True),
                           ("schema_version", "1")):
            self.refused(dict(news(item()), **{key: value}))
            self.refused(mods=dict(addons(GOLDFIX), **{key: value}))
        self.refused(news(item()) | {"extra": 1})
        self.refused([], [])

    def test_non_list_headings_or_folders_refused(self):
        for bad in (5, "Goldfix Bars", {"a": 1}, True):
            self.assertIn("not a valid", self.refused(news(item() | {"headings": bad})))
            self.assertIn("not a valid", self.refused(mods=addons(GOLDFIX) | {
                "addons": [{"name": "Goldfix Bars", "folders": bad}]}))

    def test_schema_refusal_text_is_constant(self):
        one = news(item()) | {"extra": 1}
        many = news(item(title=5, headings=[7]) | {"other": 2}) | {"extra": 1}
        texts = {self.refused(one), self.refused(many), self.refused(news(item() | {"headings": 5}))}
        self.assertEqual(texts, {"not a valid patch-impact-news-items document"})
        mods = {self.refused(mods=addons(GOLDFIX) | {"extra": 1}),
                self.refused(mods=addons(GOLDFIX) | {"addons": [{"name": 5, "folders": 6, "x": 1}]})}
        self.assertEqual(mods, {"not a valid patch-impact-addons document"})

    def test_bad_json(self):
        for raw in (b'{"format": NaN}', b'{"format": Infinity}', b'\xff\xfe{}', b'{"format": "Goldfixmark"',
                    b"[" * 100000, b'{"n": 1' + b"0" * 5000 + b"}"):
            self.refused(raw)
            self.refused(mods=raw)

    def test_timestamps(self):
        self.assertIn("after generated_at", self.refused(news(item(published="2026-12-02T00:00:01Z"))))
        for bad in ("2026-12-1T00:00:00Z", "2026-12-01T00:00:00+00:00", "2026-02-30T00:00:00Z", "Goldfixmark", 5):
            self.refused(news(item(published=bad)))
            self.refused(stamp=bad)

    def test_unwritable_text(self):
        self.refused(news(item(title="Goldfix \ud800 Bars", headings=["Goldfix Bars"])))


class NoVerdict(unittest.TestCase):
    WORDS = re.compile(rb"\b(break|broke|broken|verdict|safe|compatible)\b", re.I)

    def authored(self, doc):  # matcher-authored text only: quoted source title/heading/matched text excluded (Lead, review 1)
        out = [doc["evidence_note"]]
        for row in doc["matches"]:
            out += [row["reason"], row["confidence"], row["matched_on"], row["heading_from"]]
        return "\n".join(out).encode()

    def test_words(self):
        self.assertIsNone(self.WORDS.search(self.authored(json.loads(golden()))))
        for template in pi.REASONS.values():
            self.assertIsNone(self.WORDS.search(template.encode()))

        def walk(node):
            if isinstance(node, dict):
                for key, value in node.items():
                    yield key
                    yield from walk(value)
            elif isinstance(node, list):
                for value in node:
                    yield from walk(value)
            elif isinstance(node, str):
                yield node

        for schema in (pi.NEWS_SCHEMA, pi.ADDONS_SCHEMA, pi.OUTPUT_SCHEMA):
            for text in walk(schema):
                self.assertIsNone(self.WORDS.search(text.encode()), text)

    def test_source_title_with_banned_word_stays_neutral(self):
        doc = pi.build(news(item(title="Goldfix Bars broken", headings=["Goldfix Bars is safe"])), addons(GOLDFIX), STAMP)
        self.assertTrue(doc["matches"])
        self.assertIn(b"broken", pi.dumps(doc))  # the source text is quoted verbatim
        self.assertIsNone(self.WORDS.search(self.authored(doc)))
        self.assertEqual(doc["evidence_note"], pi.EVIDENCE_NOTE)

    def test_reason_stays_neutral_for_addon_named_with_banned_word(self):
        rows = matches(["Broken Goldfix"], "Synthetic notes", ("Broken Goldfix", ["BrokenGoldfix"]))
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row["reason"], pi.REASONS[row["matched_on"]])
            self.assertIsNone(self.WORDS.search(row["reason"].encode()))
        self.assertIsNone(self.WORDS.search(self.authored(
            pi.build(news(item(headings=["Broken Goldfix"])), addons(("Broken Goldfix", ["BrokenGoldfix"])), STAMP))))



class Offline(unittest.TestCase):
    def test_socket_blocked(self):
        def deny(*_a, **_k):
            raise AssertionError("network used")
        keep, socket.socket = socket.socket, deny
        try:
            self.assertEqual(golden(), load("expected.json"))
        finally:
            socket.socket = keep

    def test_no_io_in_source(self):
        with open(os.path.join(ROOT, "waypoint", "patch_impact.py"), encoding="utf-8") as fh:
            text = fh.read()
        for banned in ("open(", "import os", "sqlite3", "urllib.request", "socket", "subprocess", ".now(",
                       "time.time", "getenv", "environ", "import time"):
            self.assertNotIn(banned, text)
        imports = re.findall(r"^(?:from|import) +([\w.]+)", text, re.M)
        self.assertEqual(sorted(imports), [".news_feed", ".schema_check", "datetime", "json", "re", "unicodedata"])


if __name__ == "__main__":
    write() if sys.argv[1:] == ["--write"] else unittest.main()
