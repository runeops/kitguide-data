"""Offline tests for contract/v1 and scripts/addonwell_export.py. No network, no secrets, no PC access."""
import importlib.util, json, os, shutil, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STAMP = "2026-11-23T15:40:00Z"


def load():
    spec = importlib.util.spec_from_file_location(
        "addonwell_export", os.path.join(ROOT, "scripts", "addonwell_export.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def schema(fmt):
    path = os.path.join(ROOT, "contract", "v1", f"{fmt}.schema.json")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def jsonschema_errors(data, fmt):
    try:
        from jsonschema import Draft202012Validator
    except ImportError:
        return None
    validator = Draft202012Validator(schema(fmt))
    return [f"{'/'.join(str(p) for p in e.absolute_path) or '$'}: {e.message}"
            for e in validator.iter_errors(data)]


def fixture_root(catalog, collection, trends=None, plan=None):
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "contract", "v1", "seed"))
    os.makedirs(os.path.join(d, "pc"))
    os.makedirs(os.path.join(d, "research", "addon-trends"))
    # Schemas are loaded from the real repo for jsonschema; the script only needs the catalog.
    shutil.copytree(os.path.join(ROOT, "contract", "v1"), os.path.join(d, "contract", "v1"), dirs_exist_ok=True)
    with open(os.path.join(d, "contract", "v1", "seed", "feature-catalog.json"), "w", encoding="utf-8") as f:
        json.dump(catalog, f)
    with open(os.path.join(d, "pc", "addonwell-collection-2026-11-23-0919.json"), "w", encoding="utf-8") as f:
        json.dump(collection, f)
    if trends is not None:
        with open(os.path.join(d, "research", "addon-trends", "suggestions-latest.json"), "w", encoding="utf-8") as f:
            json.dump(trends, f)
    if plan is not None:
        plan_path = os.path.join(d, "plan.json")
        with open(plan_path, "w", encoding="utf-8") as f:
            json.dump(plan, f)
    else:
        plan_path = None
    return d, plan_path


EUI = {"url": "https://github.com/EllesmereGaming/EllesmereUI", "name": "EllesmereUI", "folders": ["EllesmereUI"]}
TOTEMS = {"url": "https://www.curseforge.com/wow/addons/forevertotems", "name": "ForeverTotems", "folders": ["ForeverTotems"]}
WAYFARER = {"name": "Wayfarer", "folders": ["Wayfarer"], "external": True}

MIN_CATALOG = {
    "protected_features": ["chronicle"],
    "features": [
        {
            "feature": "interface",
            "name": "Interface",
            "scope": "The UI.",
            "owner": EUI,
            "supports": [],
            "protected": False,
            "confidence": "verified",
            "reason": "EllesmereUI is the core UI.",
            "evidence": [{"kind": "page", "url": "https://github.com/EllesmereGaming/EllesmereUI", "date": "2026-11-23"}],
        },
        {
            "feature": "totem_bar",
            "name": "Totem bar",
            "scope": "Clickable totem bar.",
            "owner": TOTEMS,
            "supports": [],
            "protected": False,
            "confidence": "verified",
            "reason": "Not installed yet.",
            "evidence": [{"kind": "page", "url": "https://www.curseforge.com/wow/addons/forevertotems", "date": "2026-11-23"}],
        },
        {
            "feature": "chronicle",
            "name": "Chronicle",
            "scope": "Wayfarer memories.",
            "owner": WAYFARER,
            "supports": [],
            "protected": True,
            "confidence": "verified",
            "reason": "Protected. Seed only, never change later.",
            "evidence": [{"kind": "files", "date": "2026-11-23"}],
        },
    ],
    "suggestions": [
        {
            "addon": TOTEMS,
            "version_seen": "1.5.0",
            "forever_file_verified": True,
            "interface": 16001,
            "gap_feature": "totem_bar",
            "recommendation": "add",
            "confidence": "verified",
            "reason": "Clickable totem bar for shaman.",
            "overlap": {"rating": "low", "with": []},
            "sources": [{"url": "https://www.curseforge.com/wow/addons/forevertotems", "date": "2026-11-23", "quote": "Forever-only."}],
        }
    ],
}

MIN_COLLECTION = {
    "format": "addonwell-collection",
    "schema_version": 1,
    "addons": [
        {"name": "EllesmereUI", "url": "https://github.com/EllesmereGaming/EllesmereUI"}
    ],
}


class ContractSchemas(unittest.TestCase):
    def test_schemas_are_valid_json_schema(self):
        try:
            from jsonschema.validators import validator_for
        except ImportError:
            self.skipTest("jsonschema is not installed")
        for fmt in ("waypoint-suggestions", "feature-owner-map", "feature-plan-proposals", "addon-checks"):
            s = schema(fmt)
            validator_for(s).check_schema(s)
            self.assertEqual(s["properties"]["schema_version"]["const"], 1)
            # 30-item cap is encoded in the schema so Addonwell and Waypoint share it.
            item_key = {
                "waypoint-suggestions": "suggestions",
                "feature-owner-map": "features",
                "feature-plan-proposals": "proposals",
                "addon-checks": "checks",
            }[fmt]
            self.assertEqual(s["properties"][item_key]["maxItems"], 30)

    def test_examples_validate(self):
        m = load()
        example_dir = os.path.join(ROOT, "contract", "v1", "examples")
        if not os.path.isdir(example_dir):
            self.skipTest("examples not generated yet")
        found = 0
        for name in os.listdir(example_dir):
            if not name.endswith(".json"):
                continue
            path = os.path.join(example_dir, name)
            with open(path, encoding="utf-8") as fh:
                raw = fh.read()
            data = json.loads(raw)
            if data.get("format") not in m.FORMATS:
                continue
            found += 1
            errors = m.validate_document(data, raw)
            self.assertEqual(errors, [], msg=f"{name}: {errors}")
            schema_errors = jsonschema_errors(data, data["format"])
            if schema_errors is not None:
                self.assertEqual(schema_errors, [], msg=f"{name} schema: {schema_errors}")
        self.assertGreater(found, 0)


class BuiltinValidation(unittest.TestCase):
    def setUp(self):
        self.m = load()

    def _proposal(self, **over):
        base = {
            "format": "feature-plan-proposals",
            "schema_version": 1,
            "generated_by": "waypoint",
            "generated_at": STAMP,
            "based_on_plan_revision": None,
            "proposals": [{
                "id": "pp_abcd1234",
                "op": "add_feature",
                "feature": "interface",
                "expect_before": None,
                "after": {"name": "Interface", "scope": "The UI.", "owner": EUI, "supports": []},
                "reason": "Core UI.",
                "evidence": [{"kind": "page", "url": "https://github.com/EllesmereGaming/EllesmereUI", "date": "2026-11-23"}],
                "confidence": "verified",
                "requires_install": False,
            }],
        }
        base.update(over)
        return base

    def test_accepts_valid_proposal(self):
        self.assertEqual(self.m.validate_document(self._proposal()), [])

    def test_rejects_unknown_schema_version(self):
        errors = self.m.validate_document(self._proposal(schema_version=2))
        self.assertTrue(any("schema_version" in e for e in errors))

    def test_rejects_disallowed_host(self):
        doc = self._proposal()
        doc["proposals"][0]["evidence"][0]["url"] = "https://reddit.com/r/wow"
        errors = self.m.validate_document(doc)
        self.assertTrue(any("allowlist" in e or "url" in e for e in errors))

    def test_rejects_more_than_30_items(self):
        doc = self._proposal()
        proto = doc["proposals"][0]
        doc["proposals"] = [dict(proto, id=f"pp_{i:08d}", feature=f"feat_{i:02d}") for i in range(31)]
        errors = self.m.validate_document(doc)
        self.assertTrue(any("30" in e for e in errors))

    def test_rejects_oversize(self):
        doc = self._proposal()
        # Keep item count legal; blow the 256 KiB cap with a long (but single-line) reason.
        doc["proposals"][0]["reason"] = "x" * 1000
        pad = {"pad": "y" * (256 * 1024)}
        # additionalProperties are allowed, so a huge optional field should trip the byte cap
        doc["pad"] = "y" * (256 * 1024)
        errors = self.m.validate_document(doc)
        self.assertTrue(any("bytes" in e for e in errors))

    def test_rejects_notes_on_feature_owner_map(self):
        doc = {
            "format": "feature-owner-map",
            "schema_version": 1,
            "generated_by": "addonwell",
            "generated_at": STAMP,
            "plan_revision": "abc",
            "collection_digest": None,
            "features": [{
                "feature": "interface",
                "name": "Interface",
                "owner": EUI,
                "notes": "private",
            }],
        }
        errors = self.m.validate_document(doc)
        self.assertTrue(any("notes" in e for e in errors))

    def test_rejects_change_ops_on_chronicle(self):
        doc = self._proposal()
        doc["proposals"][0]["feature"] = "chronicle"
        doc["proposals"][0]["op"] = "set_owner"
        doc["proposals"][0]["after"]["owner"] = WAYFARER
        errors = self.m.validate_document(doc)
        self.assertTrue(any("never be proposed for change" in e for e in errors))

    def test_external_addon_may_omit_url(self):
        doc = self._proposal()
        doc["proposals"][0]["feature"] = "chronicle"
        doc["proposals"][0]["op"] = "add_feature"
        doc["proposals"][0]["after"]["owner"] = WAYFARER
        doc["proposals"][0]["after"]["protected"] = True
        self.assertEqual(self.m.validate_document(doc), [])

    def test_www_prefix_is_allowed(self):
        doc = self._proposal()
        doc["proposals"][0]["after"]["owner"] = dict(
            EUI, url="https://www.github.com/EllesmereGaming/EllesmereUI")
        # github.com with www. is on the allowlist by design
        self.assertEqual(self.m.validate_document(doc), [])

    def test_accepts_addonwell_isoformat_timestamps(self):
        for stamp in (
            "2026-11-23T15:40:00Z",
            "2026-11-23T15:40:00.123456Z",
            "2026-11-23T15:00:00+00:00",
            "2026-11-23T16:04:48.655094+00:00",
            "2026-11-23T16:04:48.655094-00:00",
        ):
            self.assertEqual(self.m.validate_document(self._proposal(generated_at=stamp)), [], stamp)
        errors = self.m.validate_document(self._proposal(generated_at="2026-11-23T10:04:48.655094-06:00"))
        self.assertTrue(any("generated_at" in e for e in errors))

    def test_rejects_query_strings_on_publisher_urls(self):
        doc = self._proposal()
        doc["proposals"][0]["after"]["owner"] = dict(
            EUI, url="https://github.com/EllesmereGaming/EllesmereUI?tab=readme")
        errors = self.m.validate_document(doc)
        self.assertTrue(any("url" in e or "allowlist" in e for e in errors))

    def test_feature_owner_map_may_omit_owner(self):
        doc = {
            "format": "feature-owner-map",
            "schema_version": 1,
            "generated_by": "addonwell",
            "generated_at": "2026-11-23T16:04:48.655094+00:00",
            "plan_revision": "a" * 64,
            "collection_digest": "b" * 64,
            "features": [{
                "feature": "interface",
                "name": "Interface",
                "scope": "The UI.",
                "supports": [],
                "protected": False,
                "hidden": False,
                "origin": "manual",
            }],
        }
        self.assertEqual(self.m.validate_document(doc), [])

    def test_addon_name_may_be_160_characters(self):
        doc = self._proposal()
        doc["proposals"][0]["after"]["owner"] = dict(EUI, name="N" * 160)
        self.assertEqual(self.m.validate_document(doc), [])
        doc["proposals"][0]["after"]["owner"] = dict(EUI, name="N" * 161)
        errors = self.m.validate_document(doc)
        self.assertTrue(any("name" in e for e in errors))

    def test_addon_ref_may_omit_folders_when_url_is_present(self):
        doc = self._proposal()
        doc["proposals"][0]["after"]["owner"] = {
            "url": "https://github.com/EllesmereGaming/EllesmereUI",
            "name": "EllesmereUI",
        }
        self.assertEqual(self.m.validate_document(doc), [])


class Generator(unittest.TestCase):
    def setUp(self):
        self.m = load()

    def tearDown(self):
        if getattr(self, "tmp", None):
            shutil.rmtree(self.tmp, ignore_errors=True)

    def run_gen(self, catalog=None, collection=None, trends=None, plan=None):
        self.tmp, plan_path = fixture_root(
            catalog or MIN_CATALOG, collection or MIN_COLLECTION, trends=trends, plan=plan)
        out = os.path.join(self.tmp, "out")
        return self.m.generate(
            root=self.tmp,
            out_dir=out,
            generated_at=STAMP,
            plan_path=plan_path,
        )

    def test_installed_owner_becomes_proposal_uninstalled_becomes_suggestion(self):
        result = self.run_gen()
        self.assertEqual(result["proposal_count"], 2)  # interface + chronicle (external counts as present)
        self.assertEqual(result["suggestion_count"], 1)
        self.assertEqual(result["skipped_uninstalled_features"], ["totem_bar"])
        proposals = json.load(open(result["proposal_paths"][0], encoding="utf-8"))
        self.assertEqual(proposals["format"], "feature-plan-proposals")
        self.assertIsNone(proposals["based_on_plan_revision"])
        keys = {p["feature"]: p for p in proposals["proposals"]}
        self.assertEqual(set(keys), {"interface", "chronicle"})
        self.assertIsNone(keys["interface"]["expect_before"])
        self.assertEqual(keys["interface"]["op"], "add_feature")
        self.assertTrue(keys["chronicle"]["after"]["protected"])
        self.assertEqual(keys["chronicle"]["after"]["owner"]["external"], True)
        self.assertNotIn("url", keys["chronicle"]["after"]["owner"])
        suggestions = json.load(open(result["suggestion_paths"][0], encoding="utf-8"))
        self.assertEqual(suggestions["suggestions"][0]["addon"]["url"], TOTEMS["url"])
        self.assertTrue(suggestions["based_on_collection"])
        self.assertEqual(len(suggestions["based_on_collection"]), 64)
        self.assertEqual(self.m.validate_document(proposals), [])
        self.assertEqual(self.m.validate_document(suggestions), [])
        for doc in (proposals, suggestions):
            schema_errors = jsonschema_errors(doc, doc["format"])
            if schema_errors is not None:
                self.assertEqual(schema_errors, [])

    def test_trends_are_merged_and_deduped_by_url(self):
        trends = {
            "format": "waypoint-suggestions",
            "schema_version": 1,
            "generated_by": "waypoint",
            "generated_at": STAMP,
            "suggestions": [
                {
                    "id": "sg_dup",
                    "addon": TOTEMS,
                    "reason": "Duplicate URL from the trend scan should be dropped.",
                    "recommendation": "add",
                },
                {
                    "id": "sg_newthing",
                    "addon": {
                        "url": "https://www.curseforge.com/wow/addons/lfg-forever",
                        "name": "LFG Forever",
                        "folders": ["LFGForever"],
                    },
                    "reason": "Group Finder filters.",
                    "recommendation": "consider",
                    "gap_feature": "group_finder",
                },
            ],
        }
        result = self.run_gen(trends=trends)
        suggestions = json.load(open(result["suggestion_paths"][0], encoding="utf-8"))
        urls = [s["addon"]["url"] for s in suggestions["suggestions"]]
        self.assertEqual(urls.count(TOTEMS["url"]), 1)
        self.assertIn("https://www.curseforge.com/wow/addons/lfg-forever", urls)
        self.assertEqual(result["suggestion_count"], 2)

    def test_protected_feature_is_not_changed_once_in_the_plan(self):
        plan = {
            "format": "feature-owner-map",
            "schema_version": 1,
            "generated_by": "addonwell",
            "generated_at": STAMP,
            "plan_revision": "rev123",
            "features": [{
                "feature": "chronicle",
                "name": "Chronicle",
                "scope": "Wayfarer memories.",
                "owner": WAYFARER,
                "protected": True,
            }],
        }
        result = self.run_gen(plan=plan)
        proposals = json.load(open(result["proposal_paths"][0], encoding="utf-8"))
        self.assertEqual(proposals["based_on_plan_revision"], "rev123")
        keys = [p["feature"] for p in proposals["proposals"]]
        self.assertNotIn("chronicle", keys)
        self.assertIn("interface", keys)

    def test_splits_into_numbered_batches(self):
        features = []
        addons = []
        for i in range(32):
            url = f"https://www.curseforge.com/wow/addons/demo-addon-{i:02d}"
            owner = {"url": url, "name": f"Demo {i:02d}", "folders": [f"Demo{i:02d}"]}
            addons.append({"name": owner["name"], "url": url})
            features.append({
                "feature": f"feat_{i:02d}",
                "name": f"Feature {i:02d}",
                "scope": "Demo.",
                "owner": owner,
                "supports": [],
                "protected": False,
                "confidence": "unverified",
                "reason": "Batch-split fixture.",
                "evidence": [{"kind": "page", "url": url, "date": "2026-11-23"}],
            })
        catalog = {"features": features, "suggestions": []}
        collection = {"format": "addonwell-collection", "schema_version": 1, "addons": addons}
        result = self.run_gen(catalog=catalog, collection=collection)
        self.assertEqual(result["proposal_count"], 32)
        self.assertEqual(len(result["proposal_paths"]), 2)
        self.assertTrue(result["proposal_paths"][0].endswith("feature-plan-proposals-01.json"))
        self.assertTrue(result["proposal_paths"][1].endswith("feature-plan-proposals-02.json"))
        first = json.load(open(result["proposal_paths"][0], encoding="utf-8"))
        second = json.load(open(result["proposal_paths"][1], encoding="utf-8"))
        self.assertEqual(len(first["proposals"]), 30)
        self.assertEqual(len(second["proposals"]), 2)
        self.assertEqual(self.m.validate_document(first), [])
        self.assertEqual(self.m.validate_document(second), [])

    def test_output_is_deterministic_when_timestamp_is_frozen(self):
        result_a = self.run_gen()
        text_a = open(result_a["proposal_paths"][0], encoding="utf-8").read()
        shutil.rmtree(self.tmp)
        result_b = self.run_gen()
        text_b = open(result_b["proposal_paths"][0], encoding="utf-8").read()
        self.assertEqual(text_a, text_b)
        self.assertTrue(text_a.endswith("\n"))


if __name__ == "__main__":
    unittest.main()
