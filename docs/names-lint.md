# Name lint

The repo is public, so it carries no real character or guild names. The tests enforce this with
`tests/names_lint.py`, which `tests/test_names_lint.py` runs in every test run.

## How it works
- `config/names_denylist.json` holds salted sha256 digests only: `sha256(salt + word)` for each lowercase
  roster name and surname (3 or more letters, not a race or class word) and the guild slug with its
  non-letters removed. No name is committed.
- The scan reads every tracked or untracked file that is not gitignored, including the stored PC zip,
  one line at a time. It lowercases each `[A-Za-z]+` word and tests each word, plus the joins of 2 and 3
  words in a row, against the digests. That makes it case-insensitive and lets it find snake_case,
  hyphenated, spaced and joined forms, including a guild name of several words. WoW race and class
  words are never reported: one table (`RACE_CLASS_TABLE`) holds every playable WoW Forever race and class
  plus a marked retail superset, and the skip words are each name's words and their joined form.
- A failure prints the repo-relative path, with every denylisted word replaced by `[redacted]`, and the line number, never the word and no hash.
- Without a local roster, CI still enforces the committed digests. With
  `config/tracked_characters.local.json` present, a test also checks that the denylist covers every
  roster word. If `config/guild.local.json` is present too, the test checks that the denylist matches
  the roster and guild exactly.

## Regenerate
`python3 tests/names_lint.py --regenerate [--salt HEX]` reads the two local files, rewrites the
denylist and prints counts only. It keeps the committed salt unless you pass `--salt`. Run
`python3 tests/names_lint.py` to scan the repo.

## Allowlist
These 3 files are allowed exactly 1 hit each: `contract/v1/addon-checks.schema.json`,
`contract/v1/examples/waypoint-suggestions.json` and `contract/v1/seed/feature-catalog.json`. They are
digest-pinned and vendored into the App, so cleaning them needs a paired App change. Any other count fails.
The allowlist is temporary: it holds only until KGD-contract-v1-names-paired lands (`ALLOWLIST_UNTIL`).

## Limits
- The salted-hash denylist only stops casual reading, because short names can be recovered by
  dictionary guessing.
- The digests are salted, but the salt is public. Someone who already has a candidate name can confirm it.
- Only the current roster and guild are covered. Names of retired or non-roster characters and of other
  players are not.
- Old commits still hold the names. Purging history is the owner's call.
- The scan sees ASCII letters only. It does not split camelCase, it misses a name with a non-ASCII
  letter, and it cannot read compressed files. A test requires every zip in the repo to be stored.
- A guild name of more than 3 words, or one written differently from its slug (for example, with or
  without a leading article), is not matched.
  `tests/test_no_guild_name.py` still covers that.
