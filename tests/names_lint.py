"""Name lint (KGD-names-lint-v1): fail on any roster word or the guild name, without committing a name.

config/names_denylist.json holds salted sha256 digests only. ONE tokenizer feeds both the denylist and the scan:
fold (NFKD, drop combining marks, casefold, dotless i), split camelCase humps, take runs of Unicode letters.
A denylist word is a name's tokens joined (2+ letters, up to 3 runs). A scan tests each token and the joins of 2 and 3
consecutive tokens of a line, in file contents (UTF-8, UTF-16 with BOM, else latin-1; stored zip members) and in
every path component. Race and class words are never hits. Output: redacted path, line, fixed text; never a word.
    python3 tests/names_lint.py                           # scan the repo (exit 1 on a hit, 2 on an error)
    python3 tests/names_lint.py --regenerate [--salt HEX]  # rebuild the denylist from the local files
Stdlib only. Limits (I11) are in docs/names-lint.md.
"""
import argparse, hashlib, io, json, os, re, secrets, subprocess, sys, unicodedata, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DENYLIST = os.path.join(ROOT, "config", "names_denylist.json")
ROSTER_LOCAL = os.path.join(ROOT, "config", "tracked_characters.local.json")
GUILD_LOCAL = os.path.join(ROOT, "config", "guild.local.json")
# Digest-pinned contract files vendored into the App: a paired App change is needed to clean them.
# Temporary: allowed only until KGD-contract-v1-names-paired lands, then this allowlist goes empty.
ALLOWLIST_UNTIL = "KGD-contract-v1-names-paired"
ALLOWLIST = {"contract/v1/addon-checks.schema.json": 1, "contract/v1/examples/waypoint-suggestions.json": 1,
             "contract/v1/seed/feature-catalog.json": 1}
# Playable WoW Forever races and classes (warcraft-forever API catalog v1, build 1.60.1.71346, ChrRaces / ChrClasses).
FOREVER_RACES = ("Human", "Orc", "Dwarf", "Night Elf", "Undead", "Tauren", "Gnome", "Troll", "High Order Skyborne",
                 "Windshaper Skyborne")
FOREVER_CLASSES = ("Warrior", "Paladin", "Hunter", "Rogue", "Priest", "Shaman", "Mage", "Warlock", "Druid")
# Retail superset, NOT in Forever (we do not assume Forever matches retail): harmless, an extra skip word only
# drops a false hit (a roster word equal to a race or class word is never denylisted anyway).
RETAIL_RACES = ("Draenei", "Worgen", "Pandaren", "Dracthyr", "Blood Elf", "Goblin", "Void Elf", "Nightborne",
                "Highmountain Tauren", "Lightforged Draenei", "Dark Iron Dwarf", "Kul Tiran", "Zandalari Troll",
                "Mag'har Orc", "Mechagnome", "Vulpera", "Earthen", "Haranir")
RETAIL_CLASSES = ("Monk", "Death Knight", "Demon Hunter", "Evoker")
RACE_CLASS_TABLE = FOREVER_RACES + FOREVER_CLASSES + RETAIL_RACES + RETAIL_CLASSES
LETTERS = re.compile(r"[^\W\d_]+")
HEX = re.compile(r"[0-9a-f]+")
HUMP = re.compile(r"(?<=[a-z])(?=[A-Z])")
MAX_RUNS = 3
BAD_DENYLIST = "names lint: bad denylist file"
GUIDANCE = "roster or guild word; use a placeholder"


def tokens(text, humps=True):
    """Fold, split camelCase humps (humps=True), then the runs of Unicode letters (lowercase)."""
    if text.isascii():
        return LETTERS.findall((HUMP.sub(" ", text) if humps else text).lower())
    s = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    if humps:
        s = "".join(" " + c if i and c.isupper() and s[i - 1].islower() else c for i, c in enumerate(s))
    return LETTERS.findall(s.casefold().replace("\u0131", "i"))


# Skip words: each race or class name's tokens and its joined form (the scan joins 2-3 tokens in a row).
RACE_CLASS_WORDS = frozenset(w for n in RACE_CLASS_TABLE for w in ["".join(tokens(n))] + tokens(n))


def digest(word, salt_hex):
    return hashlib.sha256(bytes.fromhex(salt_hex) + word.encode("utf-8")).hexdigest()


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_denylist(path):
    try:
        doc = read_json(path)
        ok = isinstance(doc, dict) and set(doc) == {"format", "version", "algo", "salt", "entries"}
        ok = ok and doc["format"] == "names-denylist" and doc["version"] == 1 and doc["algo"] == "sha256"
        ok = ok and isinstance(doc["salt"], str) and len(doc["salt"]) == 32 and HEX.fullmatch(doc["salt"])
        e = doc["entries"] if ok else None
        ok = ok and isinstance(e, list) and e == sorted(set(e)) and all(isinstance(x, str) and len(x) == 64 and HEX.fullmatch(x) for x in e)
    except (OSError, ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        raise ValueError(BAD_DENYLIST) from None
    return doc


def name_word(text):
    """The denylist word of one name (its tokens joined), or None if it folds to under 2 letters or over 3 runs (I10)."""
    runs = tokens(text)
    word = "".join(runs)
    return word if len(word) >= 2 and 1 <= len(runs) <= MAX_RUNS else None


def denylist_words(characters, guild_slug):
    """-> (sorted words, n names that cannot be hashed). Race and class words are dropped, never denylisted."""
    names = [c.get(k) for c in characters if isinstance(c, dict) for k in ("name", "surname") if isinstance(c.get(k), str)]
    names += [guild_slug] if isinstance(guild_slug, str) else []
    words = [name_word(n) for n in names]
    return sorted({w for w in words if w and w not in RACE_CLASS_WORDS}), words.count(None), names


def build_denylist(words, salt_hex):
    return {"format": "names-denylist", "version": 1, "algo": "sha256", "salt": salt_hex,
            "entries": sorted({digest(w, salt_hex) for w in words})}


def dump(doc):
    return json.dumps(doc, indent=1) + "\n"


def scan_text(text, deny, memo=None):
    """[(line_no, digest[:8])] per hit; the word itself is never returned."""
    memo, entries, out = {} if memo is None else memo, set(deny["entries"]), []
    for no, line in enumerate(text.split("\n"), 1):
        found = set()
        for toks in (tokens(line), tokens(line, humps=False)):  # I6 splits humps; I1 also keeps a mixed-case run whole
            for n in (1, 2, 3):
                for i in range(len(toks) - n + 1):
                    cand = "".join(toks[i:i + n])
                    if cand not in RACE_CLASS_WORDS:
                        if cand not in memo:
                            memo[cand] = digest(cand, deny["salt"])
                        if memo[cand] in entries:
                            found.add(memo[cand][:8])
        out += [(no, d) for d in sorted(found)]
    return out


def decode(data):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def file_texts(data):
    """The texts of one file: itself, or each STORED member of a zip (a deflated member is out, I11)."""
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                return [decode(z.read(i)) for i in z.infolist() if i.compress_type == zipfile.ZIP_STORED and not i.is_dir()]
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError):
            pass
    return [decode(data)]


def list_files(root):
    """git ls-files (tracked + untracked, not ignored) when root has .git, else every file under root."""
    if os.path.exists(os.path.join(root, ".git")):
        cmd = ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"]
        out = subprocess.run(cmd, cwd=root, capture_output=True, check=True).stdout.decode("utf-8")
        return sorted(f for f in out.split("\0") if f)
    out = []
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if x != ".git"]
        out += [os.path.relpath(os.path.join(d, f), root).replace(os.sep, "/") for f in files]
    return sorted(out)


def scan_tree(root, deny, allow):
    """(hits [(path, line, digest8)] outside allow, {allow path: hit count}, [unreadable paths]). Path hits are line 0."""
    hits, allowed, bad, memo = [], {p: 0 for p in allow}, [], {}
    for rel in list_files(root):
        found = [(0, d) for _, d in scan_text(rel, deny, memo)]  # I7: the whole path, joins across "/" included
        path = os.path.join(root, *rel.split("/"))
        if not os.path.islink(path):  # a symlink's name is scanned, its target is not followed
            try:
                with open(path, "rb") as fh:
                    found += [h for text in file_texts(fh.read()) for h in scan_text(text, deny, memo)]
            except FileNotFoundError:
                bad += [rel] if os.path.lexists(path) or not os.access(os.path.dirname(path), os.X_OK | os.R_OK) else []
            except OSError:
                bad.append(rel)  # O3: unreadable, including an inaccessible parent directory
        if rel in allowed:
            allowed[rel] += len(found)
        else:
            hits += [(rel, no, d) for no, d in found]
    return hits, allowed, bad


def redact_path(rel, deny):
    """Replace a whole path component if any token, join of 2-3 tokens or letter substring (2+) of it is denylisted."""
    entries, salt = set(deny["entries"]), deny["salt"]
    listed = lambda w: w not in RACE_CLASS_WORDS and digest(w, salt) in entries  # noqa: E731

    def bad(part):
        for toks in (tokens(part), tokens(part, humps=False)):
            if any(listed("".join(toks[i:i + n])) for n in (1, 2, 3) for i in range(len(toks) - n + 1)):
                return True
            if any(listed(t[i:j]) for t in toks for i in range(len(t)) for j in range(i + 2, len(t) + 1)):
                return True
        return False

    return "/".join("[redacted]" if bad(p) else p for p in rel.split("/"))


SAFE_FALLBACK = "[path withheld]: problem"
REDACTED_PATH = "[redacted-path]"


def emit(line, rel, deny):
    """Output invariant: re-scan the line (joins across "/" count). On a hit replace the whole redacted path with
    [redacted-path]; if it still hits, emit a fixed string."""
    if not scan_text(line, deny):
        return line
    line = line.replace(redact_path(rel, deny), REDACTED_PATH, 1)
    return line if not scan_text(line, deny) else SAFE_FALLBACK


def problems(hits, allowed, allow, deny, unreadable=()):
    out = [emit(f"{redact_path(rel, deny)}:{no} {GUIDANCE}", rel, deny) for rel, no, _ in hits]
    out += [emit(f"{redact_path(rel, deny)}: unreadable", rel, deny) for rel in unreadable]
    return out + [emit(f"{redact_path(rel, deny)}: {n} hits, allowlist says {allow[rel]}", rel, deny)
                  for rel, n in sorted(allowed.items()) if n != allow[rel]]


def roundtrip_failures(names, deny):
    """Names (as written) the denylist does not catch: 0 when it is sound. Race and class words are skipped by design."""
    return sum(1 for n in names if name_word(n) not in (None, *RACE_CLASS_WORDS) and not scan_text(n, deny))


def regenerate(cfg, salt_arg):
    roster = read_json(os.path.join(cfg, "tracked_characters.local.json"))["characters"]
    slug = read_json(os.path.join(cfg, "guild.local.json"))["slug"]
    old = os.path.join(cfg, "names_denylist.json")
    salt = salt_arg or (load_denylist(old)["salt"] if os.path.isfile(old) else secrets.token_hex(16))
    if not (len(salt) == 32 and HEX.fullmatch(salt)):
        raise ValueError("salt")
    words, unhashable, names = denylist_words(roster, slug)
    doc = build_denylist(words, salt)
    lost = roundtrip_failures(names, doc)
    if unhashable or lost:
        print(f"names lint: cannot regenerate: {unhashable} names under 2 letters or over {MAX_RUNS} runs, {lost} not caught", file=sys.stderr)
        return 2
    with open(old, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(dump(doc))
    print(f"names_denylist.json: {len(doc['entries'])} entries from {len(names)} names")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="salted-hash name lint")
    ap.add_argument("--regenerate", action="store_true")
    ap.add_argument("--salt")
    ap.add_argument("--root", default=ROOT)
    a = ap.parse_args(argv)
    cfg = os.path.join(a.root, "config")
    try:
        if a.regenerate:
            try:
                return regenerate(cfg, a.salt)
            except (OSError, ValueError, KeyError, TypeError) as e:  # the type only, never the message
                print(f"names lint: cannot regenerate ({type(e).__name__}); need the local roster and guild files", file=sys.stderr)
                return 2
        deny = load_denylist(os.path.join(cfg, "names_denylist.json"))
        hits, allowed, unreadable = scan_tree(a.root, deny, ALLOWLIST)
        bad = problems(hits, allowed, ALLOWLIST, deny, unreadable)
        print("\n".join(bad + [f"names lint: {len(bad)} problems"]))
        return 1 if bad else 0
    except ValueError as e:
        print(str(e) if str(e) == BAD_DENYLIST else "names lint: internal error (ValueError)", file=sys.stderr)
        return 2
    except Exception as e:  # O7: no traceback, no message
        print(f"names lint: internal error ({type(e).__name__})", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
