# WTF roster discovery (v1)

`waypoint/wtf_roster.py` (KGD-wtf-roster-discovery-v1, LED-54) finds which characters have folders in a
WoW Forever WTF folder, by folder names only. It serves Ring 0 / G1 non-owner local compute (D-023, D-034).

## Contract

- `discover_characters(wtf_root)` returns a `tuple` of character folder names, sorted and
  deduplicated. `wtf_root` is the `WTF` folder (for example `_forever_\WTF`).
- Read-only and names only: no file is opened, read or written. Every listing and `lstat` goes
  through `waypoint.guarded_fs`, so the credential deny rule runs before each call.
- The result holds no account folder names, no realm numbers and no paths.

## Layout and the numeric realm dir rule

Layout: `_forever_\WTF\Account\<ACCT>\<numeric realm dir>\<CHARDIR>` (D-034). `<ACCT>` is every folder
directly under `Account` except `SavedVariables`. Only a folder whose name is ASCII digits
(`name.isascii() and name.isdigit()`) counts as a `<numeric realm dir>`; Forever has no realms, so the
number is only a folder level, and any other folder there (such as `SavedVariables`) is skipped.
`<CHARDIR>` is every folder directly inside a numeric realm dir, except `SavedVariables`. The whole
folder name is the opaque character key (D-034); the same key under several accounts or numbers is
returned once. Regular files at any listed level are skipped without being opened.

## Refusals

- A symlink or (Windows) reparse point such as a junction, live or dangling, is refused at
  `wtf_root`, `Account`, each account folder, each numeric realm dir and each listed entry inside them.
- A denied `wtf_root` or `Account` is refused. A listed child the credential deny rule refuses
  (for example `Config.wtf`, `config-cache.wtf`, `auth.json`) is skipped without being statted.
- A missing or non-directory `wtf_root` or `Account`, an unreadable folder, an invalid character
  folder name (whitespace-only, only dots and spaces, `/` or `\`, control characters, leading or
  trailing whitespace), or a tree over a limit (64 accounts, 64 numeric realm dirs per account,
  4096 character folders) is refused.
- Every refusal is a `WtfRosterError` (a `ValueError`) with constant text: no path, folder name or count.

## Status

`tracked_items.load_character_keys(wtf_root=None, tracked_characters_path=None)` returns these keys when
`wtf_root` is given, else the tracked characters config as sorted `"Name Surname"` keys; giving both fails.
`waypoint/wtf_roster.py` is bundled in `dist-pc/waypoint-pc.zip`.
