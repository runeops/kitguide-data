# Name lint

`tests/names_lint.py` fails on any roster or guild word in the repo, without committing a name. It is part of the
public-repo cleanup (KITGUIDE: no real names in public repos).

## How it works
- `config/names_denylist.json` holds salted sha256 digests only: `sha256(salt + word)`. Format `names-denylist`, version 1.
- One tokenizer feeds both the denylist and the scan: fold (NFKD, drop combining marks, casefold, dotless i), split
  camelCase humps, take runs of Unicode letters. A mixed-case run is also tried whole.
- A denylist word is a name's tokens joined: 2 letters or more, up to 3 runs. So `D'rovan-Vex` is one word.
- A scan tests each token and the joins of 2 and 3 consecutive tokens of a line. It reads file contents (UTF-8, UTF-16 with
  a BOM, else latin-1; stored zip members) and every path component (a path hit is reported at line 0).
- Race and class words are never hits.
- The allowlist is exactly 1 file, `NOTICE`, 2 hits (the copyright line: given name and surname); every other file must be clean.

## Output
A failure prints the repo-relative path (a path component holding a denylisted word becomes `[redacted]`), the line number and
fixed text. It never prints a word or a hash. Errors are fixed strings or the exception type, with no traceback.
A line that would still hold a denylisted word shows `[redacted-path]`; failing that, or with no readable denylist or bad arguments,
the line is `[*]`.

## Regenerate
`python3 tests/names_lint.py --regenerate [--salt HEX]` rebuilds the denylist from `config/tracked_characters.local.json` and
`config/guild.local.json` (key `slug`), plus the roster's `owner` value and the box-only extras file
`config/names_extra.local.json` (gitignored; format `names-extra`, version 1, lists `guildmates`, `characters`, `other`:
guildmates, off-roster characters and other real names), and prints counts only. One loader, `load_extras`, reads it; a missing
file adds nothing, a malformed one exits 2 and leaves the denylist untouched. It exits 2 if a name folds to under 2 letters, has more than 3
runs, or is not caught by its own entry. The test `test_denylist_is_current_with_the_local_roster` runs when the local roster exists.

## Limits
The salted-hash denylist only stops casual reading: short names can be recovered by dictionary guessing, and anyone who already has a candidate name can confirm it. Not caught: a name inside a longer lowercase run, split across lines,
escaped or entity-encoded, inside a deflated zip member, written with look-alike letters from another script, or the names of
non-roster people missing from the extras file. Old commits still hold the names; purging them is the owner's call. The roster file's `owner` value (the owner's given name) joins the denylist the same way.
