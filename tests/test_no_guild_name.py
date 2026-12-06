"""No tracked file names Nathan's guild (KGD-scrub-guild-name): not its name (with or without
the leading article), not its hyphenated slug, not the old member-count aside. Docs say
"the guild"; scripts/blizzard_pull.py reads the slug from WAYPOINT_GUILD_SLUG or the gitignored
config/guild.local.json.

Checked by sha256 of lowercased phrases so this file never spells them: every 1-, 2- and 3-word
run of [a-z0-9] words (a slug split on its hyphens is also the name), plus every hyphenated
token whole. Guildmate characters who share only a surname with the guild are not banned.
The scan must cover contract/v1/, every vendor-set.json source and the daily_snapshot fixtures.
"""
import hashlib, json, os, re, subprocess, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORD = re.compile(r"[a-z0-9]+")
HYPHENATED = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)+")
BANNED_SHA256 = {
    "155fe56a003ea78c481b1d4137a94c35b20eb4664aaba870d49475d067620509",  # full name, with article
    "80562fff67807ac4106d6d45555c25199523350daa9a5f9ae2bbd11f0dea1ea8",  # hyphenated slug
    "73f55512a93d36b0c0f4d0ef027c370a0a95de7312cf27d7bc8ddcbc60032746",  # name without the article
    "156b7ecaf95c73c97720317f93ad4d577040829ab707db404a62813a879722e5",  # member-count phrase
    "3766f4ab7cf70cd0e1e24dc3ae6af81b669a2e2531e31dcfb22cf9ce8ae91b38",  # member count, short form
}


def sha(phrase):
    return hashlib.sha256(phrase.encode("utf-8")).hexdigest()


def phrases(text):
    text = text.lower()
    words = WORD.findall(text)
    out = set(HYPHENATED.findall(text))
    for n in (1, 2, 3):
        out.update(" ".join(words[i:i + n]) for i in range(len(words) - n + 1))
    return out


def hits(text, banned=BANNED_SHA256):
    """The banned phrases in text (callers report a count or a file, never the phrase)."""
    return {p for p in phrases(text) if sha(p) in banned}


def tracked_files():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    return sorted(f for f in out.decode("utf-8").split("\0") if f)


def tracked_text():
    for rel in (f for f in tracked_files() if not f.endswith(".zip")):
        path = os.path.join(ROOT, rel)
        if os.path.isfile(path):
            with open(path, "rb") as fh:
                data = fh.read()
            if b"\0" not in data:  # binaries carry no prose
                yield rel, data.decode("utf-8", "replace")


class NoGuildName(unittest.TestCase):
    def test_tracked_files_do_not_name_the_guild(self):
        bad = [rel for rel, text in tracked_text() if hits(text)]
        self.assertEqual(bad, [], "tracked files name the guild; say 'the guild' (file list only)")

    def test_scan_covers_the_v1_contract_set_and_fixtures(self):
        tracked = set(tracked_files())
        with open(os.path.join(ROOT, "contract", "vendor-set.json"), encoding="utf-8") as fh:
            vendor_set = json.load(fh)
        sources = {e["source"] for key in ("files", "not_vendored") for e in vendor_set[key]}
        groups = {
            "contract/v1/": {f for f in tracked if f.startswith("contract/v1/")},
            "vendor-set sources": sources & tracked,
            "tests/fixtures/daily_snapshot/": {f for f in tracked if f.startswith("tests/fixtures/daily_snapshot/")},
        }
        for name, paths in groups.items():
            self.assertTrue(paths, "no tracked paths for " + name)
        required = set().union(*groups.values())
        missing = sorted(required - {rel for rel, _ in tracked_text()})
        self.assertEqual(missing, [], "required paths missing from the guild-name scan (paths only)")

    def test_detector(self):
        banned = {sha("the example guild"), sha("example guild"), sha("example-guild"), sha("about 7 members")}
        self.assertEqual(len(hits("Guild: **The Example Guild** (slug `example-guild`).", banned)), 3)
        self.assertEqual(len(hits("then his guild (Example\nGuild, about 7 members), then", banned)), 2)
        self.assertEqual(len(hits("/data/wow/guild/the-example-guild-x/roster", banned)), 2)  # split words
        self.assertEqual(hits("Testg Guild and Testh Example; examples guilds; 7 members", banned), set())
        self.assertEqual(len(BANNED_SHA256), 5)


if __name__ == "__main__":
    unittest.main()
