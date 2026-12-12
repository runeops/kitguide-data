"""Name lint (KGD-names-lint-v1): fail on any roster word or the guild name, without committing a name.

config/names_denylist.json holds salted sha256 digests only. ONE tokenizer feeds both the denylist and the scan:
fold (NFKD, drop combining marks, casefold, dotless i), split camelCase humps, take runs of Unicode letters.
A denylist word is a name's tokens joined (2+ letters, up to 3 runs). A scan tests each token and the joins of 2 and 3
consecutive tokens of a line, in file contents (UTF-8, UTF-16 with BOM, else latin-1; stored zip members) and in
every path component. Race and class words are never hits. Output: redacted path, line, fixed text; never a word.
Box-only extras (guildmates, off-roster characters, other) join the denylist from config/names_extra.local.json.
    python3 tests/names_lint.py                           # scan the repo (exit 1 on a hit, 2 on an error)
    python3 tests/names_lint.py --regenerate [--salt HEX]  # rebuild the denylist from the local files
Stdlib only. Limits (I11) are in docs/names-lint.md.
"""
import argparse, hashlib, io, json, os, re, secrets, subprocess, sys, unicodedata, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DENYLIST = os.path.join(ROOT, "config", "names_denylist.json")
ROSTER_LOCAL = os.path.join(ROOT, "config", "tracked_characters.local.json")
GUILD_LOCAL = os.path.join(ROOT, "config", "guild.local.json")
EXTRAS_LOCAL = os.path.join(ROOT, "config", "names_extra.local.json")
EXTRAS_KEYS = ("guildmates", "characters", "other")
ALLOWLIST = {"NOTICE": 2}  # the copyright line (the owner's given name and surname); every other file must be clean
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
    if text.isascii():
        return LETTERS.findall((HUMP.sub(" ", text) if humps else text).lower())
    s = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    if humps:
        s = "".join(" " + c if i and c.isupper() and s[i - 1].islower() else c for i, c in enumerate(s))
    return LETTERS.findall(s.casefold().replace("\u0131", "i"))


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
    runs = tokens(text)
    word = "".join(runs)
    return word if len(word) >= 2 and 1 <= len(runs) <= MAX_RUNS else None


def denylist_words(characters, guild_slug, owner=None, extras=()):
    names = [c.get(k) for c in characters if isinstance(c, dict) for k in ("name", "surname") if isinstance(c.get(k), str)]
    names += [guild_slug] if isinstance(guild_slug, str) else []
    names += [owner] if isinstance(owner, str) else []
    names += [x for x in extras if isinstance(x, str)]
    words = [name_word(n) for n in names]
    return sorted({w for w in words if w and w not in RACE_CLASS_WORDS}), words.count(None), names


def load_extras(path):
    """The ONE extras loader: box-only names from a gitignored file. Missing file: (). Bad file: ValueError, fixed text."""
    if not os.path.isfile(path):
        return ()
    try:
        doc = read_json(path)
    except ValueError:  # not JSON (bad encoding included): the fixed text, never the parser's message
        raise ValueError("names lint: bad extras file") from None
    ok = isinstance(doc, dict) and doc.get("format") == "names-extra" and doc.get("version") == 1
    ok = ok and set(doc) <= {"format", "version", *EXTRAS_KEYS}
    lists = [doc.get(k, []) for k in EXTRAS_KEYS] if ok else []
    if not ok or not all(isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v) for v in lists):
        raise ValueError("names lint: bad extras file")
    return tuple(x for v in lists for x in v)


def build_denylist(words, salt_hex):
    return {"format": "names-denylist", "version": 1, "algo": "sha256", "salt": salt_hex,
            "entries": sorted({digest(w, salt_hex) for w in words})}


def dump(doc):
    return json.dumps(doc, indent=1) + "\n"


def scan_text(text, deny, memo=None):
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
    if data[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                return [decode(z.read(i)) for i in z.infolist() if i.compress_type == zipfile.ZIP_STORED and not i.is_dir()]
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError):
            pass
    return [decode(data)]


def list_files(root):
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


SAFE_FALLBACK = "[*]"  # letter-free
REDACTED_PATH = "[redacted-path]"


def emit(line, deny=None, rel=None):
    """The ONE output chokepoint: re-scan; on a hit or no readable denylist emit exactly "[*]". Never raises."""
    try:
        if deny is None:
            return SAFE_FALLBACK
        if not scan_text(line, deny):
            return line
        line = line.replace(redact_path(rel, deny), REDACTED_PATH, 1) if rel is not None else line
        return line if not scan_text(line, deny) else SAFE_FALLBACK
    except Exception:
        return SAFE_FALLBACK


def problems(hits, allowed, allow, deny, unreadable=()):
    out = [emit(f"{redact_path(rel, deny)}:{no} {GUIDANCE}", deny, rel) for rel, no, _ in hits]
    out += [emit(f"{redact_path(rel, deny)}: unreadable", deny, rel) for rel in unreadable]
    return out + [emit(f"{redact_path(rel, deny)}: {n} hits, allowlist says {allow[rel]}", deny, rel)
                  for rel, n in sorted(allowed.items()) if n != allow[rel]]


def roundtrip_failures(names, deny):
    return sum(1 for n in names if name_word(n) not in (None, *RACE_CLASS_WORDS) and not scan_text(n, deny))


def regenerate(cfg, salt_arg):
    roster_file = os.path.join(cfg, "tracked_characters.local.json")
    sys.path.insert(0, ROOT)
    from waypoint import tracked_items  # the one roster-owner loader; stdlib only
    if not os.path.isfile(roster_file):
        raise FileNotFoundError(roster_file)  # main reports it as before: need the local roster and guild files
    try:  # first, before anything else is read or written
        owner = tracked_items.load_owner(roster_file)
    except tracked_items.TrackedConfigError:
        print("names lint: cannot regenerate: the local roster has no usable owner; denylist left untouched", file=sys.stderr)
        return 2
    roster = read_json(roster_file)["characters"]
    slug = read_json(os.path.join(cfg, "guild.local.json"))["slug"]
    extras = load_extras(os.path.join(cfg, "names_extra.local.json"))
    old = os.path.join(cfg, "names_denylist.json")
    prev = load_denylist(old) if os.path.isfile(old) else None
    salt = salt_arg or (prev["salt"] if prev else secrets.token_hex(16))
    seen = lambda d: d if not prev else (None if prev["salt"] != d["salt"] else {**d, "entries": sorted(set(d["entries"]) | set(prev["entries"]))})
    if not (len(salt) == 32 and HEX.fullmatch(salt)):
        raise ValueError("salt")
    words, unhashable, names = denylist_words(roster, slug, owner, extras)
    doc = build_denylist(words, salt)
    lost = roundtrip_failures(names, doc)
    if unhashable or lost:
        msg = f"names lint: cannot regenerate: {unhashable} names under 2 letters or over {MAX_RUNS} runs, {lost} not caught"
        print(emit(msg, seen(doc)), file=sys.stderr)
        return 2
    with open(old, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(dump(doc))
    print(emit(f"names_denylist.json: {len(doc['entries'])} entries from {len(names)} names", seen(doc)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="salted-hash name lint", add_help=False)
    ap.add_argument("--regenerate", action="store_true")
    ap.add_argument("--salt")
    ap.add_argument("--root", default=ROOT)
    ap.error = lambda _msg: sys.exit(print(emit("names lint: bad arguments"), file=sys.stderr) or 2)  # argparse would echo argv
    a = ap.parse_args(argv)
    cfg = os.path.join(a.root, "config")
    deny = None
    try:
        deny = load_denylist(os.path.join(cfg, "names_denylist.json"))
    except Exception:
        pass
    try:
        if a.regenerate:
            try:
                return regenerate(cfg, a.salt)
            except (OSError, ValueError, KeyError, TypeError) as e:  # the type only, never the message
                print(emit(f"names lint: cannot regenerate ({type(e).__name__}); need the local roster and guild files", deny), file=sys.stderr)
                return 2
        hits, allowed, unreadable = scan_tree(a.root, deny, ALLOWLIST)
        bad = problems(hits, allowed, ALLOWLIST, deny, unreadable)
        print("\n".join(bad + [emit(f"names lint: {len(bad)} problems", deny)]))
        return 1 if bad else 0
    except ValueError as e:
        print(emit(str(e) if str(e) == BAD_DENYLIST else "names lint: internal error (ValueError)", deny), file=sys.stderr)
        return 2
    except Exception as e:  # O7: no traceback, no message
        print(emit(f"names lint: internal error ({type(e).__name__})", deny), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
