"""Name lint (KGD-real-names-sweep-v2): fail on any roster word or the guild name, case-insensitively.

config/names_denylist.json holds salted sha256 digests only, so no name is committed. A scan lowercases each
line's [A-Za-z]+ words, skips WoW race and class words, and tests every word plus the joins of 2 and 3
consecutive words (a guild name of several words). Output: path, line, digest prefix; never a word.
    python3 tests/names_lint.py                          # scan the repo (exit 1 on a hit)
    python3 tests/names_lint.py --regenerate [--salt HEX] # rebuild the denylist from the local files
Stdlib only. See docs/names-lint.md.
"""
import argparse, hashlib, json, os, re, secrets, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DENYLIST = os.path.join(ROOT, "config", "names_denylist.json")
ROSTER_LOCAL = os.path.join(ROOT, "config", "tracked_characters.local.json")
GUILD_LOCAL = os.path.join(ROOT, "config", "guild.local.json")
# Digest-pinned contract files vendored into the App: a paired App change is needed to clean them.
# Temporary: allowed only until KGD-contract-v1-names-paired lands, then this allowlist goes empty.
ALLOWLIST_UNTIL = "KGD-contract-v1-names-paired"
ALLOWLIST ={"contract/v1/addon-checks.schema.json": 1, "contract/v1/examples/waypoint-suggestions.json": 1,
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
# Skip words: each name's single words and its joined form (the scan joins 2-3 words in a row).
RACE_CLASS_WORDS = frozenset(w for n in RACE_CLASS_TABLE for p in [re.findall("[a-z]+", n.lower())]
                             for w in p + ["".join(p)])
WORD = re.compile(r"[A-Za-z]+")
HEX = re.compile(r"[0-9a-f]+")


def digest(word, salt_hex):
    return hashlib.sha256(bytes.fromhex(salt_hex) + word.encode("utf-8")).hexdigest()


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def load_denylist(path):
    doc = read_json(path)
    ok = isinstance(doc, dict) and set(doc) == {"format", "version", "algo", "salt", "entries"}
    ok = ok and (doc["format"], doc["version"], doc["algo"]) == ("names-denylist", 1, "sha256")
    ok = ok and isinstance(doc["salt"], str) and len(doc["salt"]) == 32 and bool(HEX.fullmatch(doc["salt"]))
    entries = doc.get("entries") if ok else None
    if not (isinstance(entries, list) and entries == sorted(set(entries))
            and all(isinstance(e, str) and len(e) == 64 and HEX.fullmatch(e) for e in entries)):
        raise ValueError(os.path.basename(path) + ": not a names-denylist v1 file")
    return doc


def denylist_words(characters, guild_slug):
    """Each roster name and surname (lowercase, 3+ letters, not a race or class word) + the slug's letters."""
    words = {c.get(k).lower() for c in characters if isinstance(c, dict) for k in ("name", "surname")
             if isinstance(c.get(k), str)}
    if isinstance(guild_slug, str):
        words.add(re.sub(r"[^a-z]", "", guild_slug.lower()))
    return sorted(w for w in words if len(w) >= 3 and w not in RACE_CLASS_WORDS)


def dump(doc):
    return json.dumps(doc, indent=1) + "\n"


def build_denylist(words, salt_hex):
    return {"format": "names-denylist", "version": 1, "algo": "sha256", "salt": salt_hex,
            "entries": sorted({digest(w, salt_hex) for w in words})}


def scan_text(text, deny, memo=None):
    """[(line_no, digest[:8])] per hit; the word itself is never returned."""
    memo, entries, out = {} if memo is None else memo, set(deny["entries"]), []
    for no, line in enumerate(text.split("\n"), 1):
        words = [w.lower() for w in WORD.findall(line)]
        for n in (1, 2, 3):
            for i in range(len(words) - n + 1):
                cand = "".join(words[i:i + n])
                if cand in RACE_CLASS_WORDS:
                    continue
                if cand not in memo:
                    memo[cand] = digest(cand, deny["salt"])
                if memo[cand] in entries:
                    out.append((no, memo[cand][:8]))
    return out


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
    """(hits outside allow as [(path, line, digest8)], {allow path: hit count}). Binary files read as latin-1."""
    hits, allowed, memo = [], {p: 0 for p in allow}, {}
    for rel in list_files(root):
        path = os.path.join(root, *rel.split("/"))
        if os.path.islink(path) or not os.path.isfile(path):
            continue
        with open(path, "rb") as fh:
            found = scan_text(fh.read().decode("latin-1"), deny, memo)
        if rel in allowed:
            allowed[rel] += len(found)
        else:
            hits += [(rel, no, d) for no, d in found]
    return hits, allowed


def redact_path(rel, deny):
    """Repo-relative path, every denylisted word (any case, inside a letter run, or 2-3 words joined) -> [redacted]."""
    entries, spans, words = set(deny["entries"]), [], list(WORD.finditer(rel))
    listed = lambda c: c not in RACE_CLASS_WORDS and digest(c, deny["salt"]) in entries  # noqa: E731
    for m in words:  # substrings of one letter run
        run = m.group(0).lower()
        spans += [(m.start() + i, m.start() + j) for i in range(len(run)) for j in range(i + 3, len(run) + 1)
                  if listed(run[i:j])]
    spans += [(words[i].start(), words[i + n - 1].end()) for n in (2, 3) for i in range(len(words) - n + 1)
              if listed("".join(w.group(0).lower() for w in words[i:i + n]))]
    out, pos = [], 0
    for a, b in sorted(spans):
        out, pos = (out + [rel[pos:a], "[redacted]"], b) if a >= pos else (out, max(pos, b))
    return "".join(out) + rel[pos:]


def problems(hits, allowed, allow, deny):
    out = [f"{redact_path(rel, deny)}:{no} roster or guild word; use a placeholder" for rel, no, d in hits]
    return out + [f"{redact_path(rel, deny)}: {n} hits, allowlist says {allow[rel]}"
                  for rel, n in sorted(allowed.items()) if n != allow[rel]]


def main(argv=None):
    ap = argparse.ArgumentParser(description="salted-hash name lint")
    ap.add_argument("--regenerate", action="store_true")
    ap.add_argument("--salt")
    ap.add_argument("--root", default=ROOT)
    a = ap.parse_args(argv)
    cfg = os.path.join(a.root, "config")
    if not a.regenerate:
        deny = load_denylist(os.path.join(cfg, "names_denylist.json"))
        bad = problems(*scan_tree(a.root, deny, ALLOWLIST), ALLOWLIST, deny)
        print("\n".join(bad + [f"names lint: {len(bad)} problems"]))
        return 1 if bad else 0
    try:
        roster = read_json(os.path.join(cfg, "tracked_characters.local.json"))["characters"]
        slug = read_json(os.path.join(cfg, "guild.local.json"))["slug"]
        old = os.path.join(cfg, "names_denylist.json")
        salt = a.salt or (load_denylist(old)["salt"] if os.path.isfile(old) else secrets.token_hex(16))
        if not (len(salt) == 32 and HEX.fullmatch(salt)):
            raise ValueError("salt")
    except (OSError, ValueError, KeyError, TypeError) as e:  # file name only, never content
        print(f"names lint: cannot regenerate ({type(e).__name__}); need the local roster and guild files",
              file=sys.stderr)
        return 2
    words, guild = denylist_words(roster, slug), len(denylist_words([], slug))
    with open(old, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(dump(build_denylist(words, salt)))
    print(f"names_denylist.json: {len(words)} entries ({len(words) - guild} roster words, {guild} guild form)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
