"""No tracked file names the player's guild (KGD-scrub-guild-name): not its name (with or without
the leading article), not its hyphenated slug, not the old member-count aside. Docs say
"the guild"; scripts/blizzard_pull.py reads the slug from WAYPOINT_GUILD_SLUG or the gitignored
config/guild.local.json.

Checked by sha256 of lowercased phrases so this file never spells them: every 1-, 2- and 3-word
run of [a-z0-9] words (a slug split on its hyphens is also the name), plus every hyphenated
token whole. Guildmate characters who share only a surname with the guild are not banned.
The scan must cover contract/v1/, every vendor-set.json source and the daily_snapshot fixtures.

contract/v1/, every vendor-set.json source (files and not_vendored) and this file also must not
name the player (KGD-scrub-contract-v1-names, KGD-scrub-vendor-set-names): no hashed personal unigram (first or last name, email stem, mail domain) and no desktop- hostname
token. Prose says "the player" / "the player's". Character names are not banned here.
One named exemption: the pinned wayscribe_note const in the v4/v5/v6 daily-snapshot schemas (below).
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
PERSONAL_SHA256 = {
    "d2653ff7cbb2d8ff129ac27ef5781ce68b2558c41a74af1f2ddca635cbeef07d",  # first name
    "3361043a1b46bb7812cd700cc3b8824550f0d55180d77e98f905541a899649d8",  # last name
    "c2170caea9f699a06fa500b6678f9b7ba2b491638fdb8ced5c7b257abc432561",  # email local-part stem
    "576ba7c2e4abb7184ca409154dbbbd5306c1a80747fbce4148ea6271fd21e776",  # a personal-mail domain unigram
}
HOSTNAME = re.compile(r"(?i)^desktop-[a-z0-9]+$")
TOKEN = re.compile(r"[a-z0-9-]+")
SELF = os.path.relpath(os.path.abspath(__file__), ROOT).replace(os.sep, "/")
# Named exemption (Lead 2026-12-06 6:05 AM CT, ruling a): in these paths only, the personal
# scan drops the exact properties.wayscribe_note.const value (a match value shared with fixtures
# and the emitter), identified by sha256 of the decoded string. No pin match, no exemption; any
# other personal hit in these files still fails. Never spell the const here. v6 carries the same
# const unchanged (KGD-bundle-char-fields-v1: a vendor-set not_vendored source since Lead 2:16 PM CT).
WAYSCRIBE_NOTE_PATHS = {"contract/v4/daily-snapshot.schema.json", "contract/v5/daily-snapshot.schema.json",
                        "contract/v6/daily-snapshot.schema.json"}
WAYSCRIBE_NOTE_SHA256 = "f6961fd0fdbe9e875d78c1b98da9883112dcca1745559bacfd5113907ff25be6"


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


def personal_hits(text, banned=PERSONAL_SHA256):
    """Banned personal unigrams and desktop- hostname tokens in text (callers report a file only)."""
    text = text.lower()
    found = {w for w in WORD.findall(text) if sha(w) in banned}
    return found | {t for t in TOKEN.findall(text) if HOSTNAME.match(t)}


def without_wayscribe_note(rel, text):
    """text minus the pinned wayscribe_note const literal, only in WAYSCRIBE_NOTE_PATHS."""
    try:
        const = json.loads(text)["properties"]["wayscribe_note"]["const"] if rel in WAYSCRIBE_NOTE_PATHS else None
    except (ValueError, KeyError, TypeError):
        return text
    literal = json.dumps(const, ensure_ascii=False)
    if not isinstance(const, str) or sha(const) != WAYSCRIBE_NOTE_SHA256 or text.count(literal) != 1:
        return text
    return text.replace(literal, '""')


def tracked_files(root=ROOT, env=None):
    cmd = ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"]  # + uncommitted, not ignored
    out = subprocess.run(cmd, cwd=root, env=env, capture_output=True, check=True).stdout
    return sorted(f for f in out.decode("utf-8").split("\0") if f)


def vendor_set_sources():
    with open(os.path.join(ROOT, "contract", "vendor-set.json"), encoding="utf-8") as fh:
        vendor_set = json.load(fh)
    return {e["source"] for key in ("files", "not_vendored") for e in vendor_set[key]}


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

    def test_contract_v1_and_vendor_set_do_not_name_the_player(self):
        sources = vendor_set_sources()
        scoped = [(rel, text) for rel, text in tracked_text()
                  if rel.startswith("contract/v1/") or rel in sources or rel == SELF]
        self.assertTrue(sources | {SELF} <= {rel for rel, _ in scoped}, "personal scan misses a source (paths only)")
        self.assertTrue(WAYSCRIBE_NOTE_PATHS <= sources, "wayscribe_note exemption names a non-source path")
        bad = [rel for rel, text in scoped if personal_hits(without_wayscribe_note(rel, text))]
        self.assertEqual(bad, [], "contract/v1 or vendor-set names the player; say 'the player' (file list only)")

    def test_wayscribe_note_exemption_is_exact(self):
        banned = PERSONAL_SHA256 | {sha("testfirst")}  # synthetic token; never a real name
        for rel in sorted(WAYSCRIBE_NOTE_PATHS):
            with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                text = fh.read()
            self.assertTrue(bool(personal_hits(text, banned)), rel + ": nothing left to exempt")
            self.assertFalse(bool(personal_hits(without_wayscribe_note(rel, text), banned)), rel)
            self.assertTrue(without_wayscribe_note("contract/v3/other.schema.json", text) == text, rel)
            schema = json.loads(text)  # mutate a copy: synthetic hit next to, not inside, the const
            schema["properties"]["wayscribe_note"]["description"] += " Testfirst edits this."
            mutated = json.dumps(schema, indent=2, ensure_ascii=False)
            self.assertTrue(personal_hits(without_wayscribe_note(rel, mutated), banned) == {"testfirst"}, rel)
            schema["properties"]["wayscribe_note"]["const"] += " Edited."  # const off the pin: no exemption
            mutated = json.dumps(schema, indent=2, ensure_ascii=False)
            self.assertTrue(without_wayscribe_note(rel, mutated) == mutated, rel)  # paths only on failure

    def test_wayscribe_note_exemption_names_every_source_with_the_pin(self):
        pinned = set()  # every vendor-set source whose wayscribe_note const is the pinned one
        for rel in sorted(vendor_set_sources()):
            with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
                text = fh.read()
            if without_wayscribe_note(next(iter(WAYSCRIBE_NOTE_PATHS)), text) != text:
                pinned.add(rel)
        self.assertEqual(pinned, WAYSCRIBE_NOTE_PATHS)  # paths only on failure

    def test_scan_covers_the_v1_contract_set_and_fixtures(self):
        tracked = set(tracked_files())
        sources = vendor_set_sources()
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

    def test_file_list_includes_uncommitted_but_not_ignored(self):
        import tempfile
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}  # no outer index
        with tempfile.TemporaryDirectory() as repo:
            subprocess.run(["git", "init", "-q", repo], env=env, capture_output=True, check=True)
            for name in (".gitignore", "staged.json", "new.json", "ignored.json"):
                with open(os.path.join(repo, name), "w", encoding="utf-8") as fh:
                    fh.write("ignored.json\n" if name == ".gitignore" else "{}")
            subprocess.run(["git", "-C", repo, "add", "staged.json"], env=env, capture_output=True, check=True)
            self.assertEqual(tracked_files(repo, env), [".gitignore", "new.json", "staged.json"])

    def test_detector(self):
        banned = {sha("the example guild"), sha("example guild"), sha("example-guild"), sha("about 7 members")}
        self.assertEqual(len(hits("Guild: **The Example Guild** (slug `example-guild`).", banned)), 3)
        self.assertEqual(len(hits("then his guild (Example\nGuild, about 7 members), then", banned)), 2)
        self.assertEqual(len(hits("/data/wow/guild/the-example-guild-x/roster", banned)), 2)  # split words
        self.assertEqual(hits("Testg Guild and Testh Example; examples guilds; 7 members", banned), set())
        self.assertEqual(len(BANNED_SHA256), 5)

    def test_personal_detector(self):
        banned = {sha("testfirst"), sha("testlast"), sha("examplemail")}
        self.assertEqual(personal_hits("Testfirst installs them; mail testfirst.testlast@examplemail.invalid", banned),
                         {"testfirst", "testlast", "examplemail"})
        host = "DESKTOP-" + "AB12CD3"  # split so this file's own scan stays clean
        self.assertEqual(personal_hits("ran on " + host + "\\share today", banned), {host.lower()})
        self.assertEqual(personal_hits("Testfirsts; the player's desktop app; my-desktop-ab1; desktop-", banned), set())
        self.assertEqual(len(PERSONAL_SHA256), 4)


if __name__ == "__main__":
    unittest.main()
