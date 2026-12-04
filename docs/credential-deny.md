# Credential, token and config path deny rule (KGD-rails-deny-rule, R1 and R1b; guarded file system, R2a)

`waypoint/path_deny.py` decides whether a path names, or resolves into, a credential, token or config location. It serves KITGUIDE §3 hard rule 3 (agents never open credential, token or config files: `auth.json`, `.sandbox-secrets`, `cap_sid`, `Config.wtf`, `config-cache.wtf`, `.codex/`, anything named like a secret) and §1 (read-only extraction). Stdlib only, Python 3.11 or newer, Windows and Linux. The expected verdicts are in `tests/fixtures/path_deny_vectors.json` (path, expected rule or `null`, note), driven by `tests/test_path_deny_rule.py` on every OS.

## Rule

**Components.** A path is split on both `/` and `\` on every OS. Drive and UNC prefixes become ordinary components (`C:`, `?`, `server`, `share`); empty parts are skipped. Every component is judged: the file and every ancestor folder. Comparison is casefolded.

1. **Listed names, anywhere (files and folders):** `.codex`, `auth.json`, `.sandbox-secrets`, `cap_sid`, `config.wtf`, `config-cache.wtf`, `credentials.json` (`DENY_NAMES`). A component matches as written and as Win32 opens it: each `:`-separated segment is compared, as written and with trailing dots and spaces stripped. So `Auth.Json`, `Config.wtf.`, `Config.wtf ` (trailing space), `auth.json:stream`, `auth.json::$DATA` and drive-relative `C:auth.json` all match. Rule text: `a path component equals <name>`.
2. **Words `token`, `secret`, `credential` (`DENY_WORDS`), outside the trees:** a component is denied when, casefolded and as written (stream suffix included), it contains one of the words anywhere. Denied: `token.json`, `token2.json`, `my_tokens`, `TokenCache`, `TOKENCache`, `accesstoken`, `\\tokenserver\...`, `tokenizer`, `client-secret.txt`, `Secretariat`, `credentials`, `credentialing`, `sandbox-secrets`, `notes.txt:secret`. Words are checked in the order `token`, `secret`, `credential`. Rule text: `a path component contains <word>`. (R1b replaced R1's word-stem rule, Lead ruling of 2026-12-03 21:32 CT.)
3. **Trees: WTF account tree and AddOns tree.** Rule 2 does not apply to the components after a `WTF` component directly followed by `Account` (`<WOW>\WTF\Account\<ACCOUNT>\<Realm>\<Character>\...`), or after an `Interface` component directly followed by `AddOns` (`<WOW>\Interface\AddOns\<Addon>\...`). Both pairs are matched exactly, casefolded. Inside a tree every component (including `Account` or `AddOns`, the account, realm, character, addon, `SavedVariables` and file names) is exempt from rule 2, so `TokenRealm`, `Secretvale`, `Tokenhoof` and `Interface\AddOns\TokenTracker\TokenTracker.lua` pass. Rule 1 still applies there, so `config-cache.wtf`, `auth.json`, `.codex` or `Config.wtf` inside either tree is denied. Ancestors before `WTF` or `Interface` (a user folder named `tokens`) still get rule 2. Kitguide is an addon manager (KITGUIDE §1), so addon names must not be blocked by rule 2.

**Order.** `check_path(path, *, what, error=CredentialPathDenied)` judges the given path first, with no file system call. Only if that passes does it resolve the full path with `os.path.realpath` (follows symlinks and Windows junctions) and judge the result with the same rule. A resolve failure (`OSError`, `ValueError` such as an embedded NUL, `RuntimeError`) is refused with the rule `the full path could not be resolved` (`UNRESOLVED`): fail closed. That `realpath` call is the module's only I/O.

**Refusal.** `CredentialPathDenied` is a `ValueError` with `code` `CREDENTIAL_PATH_DENIED`, `what` (the refused input, for example `--input`), `rule` and `resolved` (true when the resolved path matched, or could not be resolved). The message is `refusing <what>: CREDENTIAL_PATH_DENIED: <rule>`, plus ` (in the resolved full path)` when `resolved`. It never contains the path, given or resolved. Readers may pass a subclass as `error`.

**Helpers for scan readers.** `path_rule(path)` is the given-path verdict only (pure, no I/O). `rule_for(path)` is the full verdict (given, then resolved) as the rule text or `None`; it never raises for a denial and returns `UNRESOLVED` when resolution fails. `is_denied(path)` is `rule_for(path) is not None`. `components(path)` returns the split components.

**Decisions** (each is a vector in the fixture file):
- `auth.json.md`, `config.wtf.bak`, `cap_sid2`, `codex`, `Configs` pass: rule 1 needs equality.
- Near-misses such as `tokenizer`, `Secretariat`, `secretary`, `detokenize` and `credentialing` are denied outside the trees (R1 allowed them). Before ruling them denied, the repo's read paths (`waypoint/*.py`, `scripts/*.py`, `config/`, `contract/`, `data/`, `research/`, `tests/fixtures/`) were searched: no file or folder a reader reads has token, secret or credential in its name. `Credentia`, `t0ken`, `tok-en` and `tok_en` pass: they do not contain a word.
- Comparison is `casefold`, not `lower`, so `ſecret` (long s) is denied.
- A tree starts only at `WTF` then `Account`, or `Interface` then `AddOns`, matched exactly (casefolded). `WTF.`, `Accounts`, `Interface.`, `AddOn`, `Interface\x\AddOns` or `AddOns` without `Interface` start no tree, so rule 2 stays on (fail closed).
- A component made of dots and spaces other than `.` (such as `..`) ends either tree's exemption, so `WTF/Account/<ACCOUNT>/../../tokens` and `Interface/AddOns/../tokens` are denied on the given path. A later `WTF/Account` or `Interface/AddOns` starts a tree again.
- A link or junction named like a secret outside the trees (`<tmp>\TokenTracker` pointing into `Interface\AddOns\TokenTracker`) is denied on the given path, before it is resolved. A link inside a tree that resolves outside both trees to a name with a word is denied on the resolved path.
- A `:` segment is judged on its own by rule 1; rule 2 judges the whole component, which also catches a stream named like a secret (`notes.txt:secret`) outside the trees.
- This suite's own temp folders and the repo checkout on the box and on both CI runners match no rule; the fixture has vectors for them and a test checks the live paths.

## Guarded file system

`waypoint/guarded_fs.py` (R2a, KGD-rails-guarded-fs-core; stdlib only, Python 3.11 or newer, Windows and Linux) wraps the calls readers use to open, list, stat or write a data path. **The rule:** every path the real call opens, lists, stats, creates or renames is passed to `check_path(path, what=what, error=error)` in that same call, before the real call runs, using the one value `os.fspath` gave. `check_path` judges the given path with no file-system call, then its resolved full path. Each path argument is converted once (to `str` or `bytes`). That value is checked and passed to the real call, so a path object (`os.PathLike`) is asked once. Anything else, an integer file descriptor included, gets `os.fspath`'s own `TypeError`. `what` is a required keyword naming the input (the message never carries the path); `error` is `CredentialPathDenied` (re-exported) or a reader's subclass. It has no `exec`, `eval`, `compile`, `__import__` or `importlib` (pinned by an AST test, `NoCodeLoading`), and `bundled_data` refuses a package that is not already imported, so `get_data` does not import one. Code loading (`load_source` in the closed PR #46) was dropped by the R2 re-plan (Lead ruling of 2026-12-03 23:21 CT); its four trunk callers stay as they are.

Arguments that would make the real call open something other than the checked path are refused with a `TypeError` before any check or call: `dir_fd=`; `opener=` by keyword or as `open`'s 8th positional argument (its place in `builtins.open`'s signature, pinned by a test); positional options to `sqlite_connect` (a positional `uri` could follow). URI parameters other than `mode`, `cache`, `immutable`, `nolock` and `psow` are refused with a `ValueError`: `vfs=` selects other files (`vfs=unix-dotfile` creates `<db>.lock`), and `modeof=` makes SQLite stat another named file.

**`str` and `bytes` paths** (R2a fix 1, review 1). A `bytes` path is checked and passed on as `bytes`; the module never joins it with a `str`. The table exports pass the value through as given. `sqlite_connect` checks and passes the `bytes` name itself, and builds the side-file names and the resolved name from `os.fsdecode` of it (the same file names). `scandir` of a `bytes` folder gives `bytes` `GuardedEntry` names and paths (as `os.scandir` does), but a `DeniedEntry` name is always `os.fsdecode` of the listed name, a `str`. `glob` takes a `str` pattern only. `bundled_data` compares folders after `os.fsdecode` of `module_file`; its `name` is a resource name, a `str` (`get_data` splits it on `/`). `replace` joins nothing: each argument is checked and passed as given. `mkstemp` follows `tempfile.mkstemp`'s rule: `dir`, `prefix` and `suffix` are all `str` or all `bytes` (a `bytes` `dir` with the default prefix and suffix gives a `bytes` path). A mix is a `TypeError` before any check or I/O.

**What each export checks and what the real call touches.** `TABLE` maps the first 15 exports to the real function, looked up when it is called; the last five are written by hand.

| Export | Real call | Checked before the call | What the real call opens, lists, stats, creates or renames |
|---|---|---|---|
| `open` | `builtins.open` | `path` | opens `path` (following links) |
| `os_open` | `os.open` | `path` | opens or creates `path` |
| `stat`, `lstat` | `os.stat`, `os.lstat` | `path` | stats `path` (`lstat`: the link itself) |
| `listdir` | `os.listdir` | `path` | lists the folder's names |
| `isfile`, `isdir`, `exists`, `getsize`, `getmtime` | `os.path.*` | `path` | stats `path` (following links) |
| `lexists`, `islink` | `os.path.*` | `path` | stats `path` itself |
| `makedirs` | `os.makedirs` | `path` | stats and creates `path` and its missing ancestors (each a component of the checked path) |
| `sqlite_connect` | `sqlite3.connect` | the database name (below), and for each name its `-journal`, `-wal` and `-shm`, beside the given name and beside its resolved full path | opens or creates the database; creates `-journal` on a write in rollback mode and may open an existing one on a read; opens or creates `-wal` and `-shm` in WAL mode (a `mode=ro` reader too) |
| `resolved` | `os.path.realpath` | `path` | stats and reads links along `path` |
| `scandir` | `os.scandir` | the folder; each child before its `stat()`, `is_*()` or `inode()` | lists the folder; stats a child only when asked |
| `glob` | `glob.glob` | the folder (or the path, when the pattern has no wildcard); each match before it is returned | lists the folder; checks a wildcard-free pattern with `lexists` |
| `bundled_data` | `pkgutil.get_data` | `<folder of the imported package>/<name>` | reads that file through the package's loader |
| `replace` | `os.replace` | `src` and `dst` | renames `src` to `dst` |
| `mkstemp` | `os.open` | the folder and each candidate name | creates the candidate (`O_CREAT` and `O_EXCL`; `O_NOFOLLOW` where it exists); on Windows a `PermissionError` retry stats the checked folder |

**SQLite names.** SQLite reads a database name as a `file:` URI only when it starts with lowercase `file:`. With `uri=True` it always does, and with `uri=False` only on a SQLite built with `SQLITE_USE_URI`. `FILE:` and `File:` are literal file names either way. So the guard checks, in order:
- the URI's path, for a lowercase `file:` name, checked as the bytes SQLite opens (R2a-fix, KGD-rails-guarded-fs-uri). The guard starts from the bytes `sqlite3.connect` hands SQLite (`os.fsencode` of a `str` name, a `bytes` name as given) and splits them as SQLite does: the path ends at the first `?` or `#`, and a tab, CR or LF stays in it (`urllib.parse.urlsplit` would drop them). An empty or `localhost` authority (in any ASCII case) is dropped; another host is kept as `//host` (SQLite itself takes only an empty or lowercase `localhost` authority and refuses any other with `invalid uri authority`, as observed on Linux). The path and the kept host are decoded with `urllib.parse.unquote_to_bytes` (each `%HH` is that byte), then `os.fsdecode`, so a byte that is not UTF-8 (`%FF`, as `Path.as_uri()` writes such a name) is checked as the name SQLite opens, not as U+FFFD. A name that does not decode (`os.fsdecode` fails, as for `%FF` on Windows) is refused with the caller's error (rule `UNDECODABLE`, never the path) before any check, so before connect. An encoded NUL (`%00`) ends the name there, as SQLite ends it (observed). The `/C:/` drive form is stripped on Windows;
- the literal name, unless the name is a `file:` URI under `uri=True`. Under `uri=False` a `file:` name is checked both ways, since the build decides.

`tests/test_guarded_fs.py` `SqliteObserved` runs the real `sqlite3` in a temp folder and pins this. On Linux on 2026-12-03 it was observed with python3 3.13.5 (SQLite 3.46.1, built with `USE_URI`) and python3.12 3.12.15 (SQLite 3.53.1, without it). The same runs showed:
- a write in rollback mode creates `<db>-journal`;
- WAL mode creates `<db>-wal` and `<db>-shm`;
- a `mode=ro` reader opens existing ones, and creates them for a closed WAL database;
- a side file that is a link fails to open (`OperationalError`, target unchanged);
- for a database that is a link, the side files go beside its resolved target.

Windows was not observed locally. There the tests only assert that the side files stay within the checked set, and the guard checks the given and the resolved side files on every OS.

**Hand-written exports.**
- `scandir(path, *, what, error=..., denied_entries=None)` returns a `Scan` (iterator and context manager) of `GuardedEntry` objects. `name` and `path` come from the listing. With a `denied_entries` list, each denied child is appended as `DeniedEntry(name, rule, resolved, reason="CREDENTIAL_PATH_DENIED")` (`name` a `str`) and skipped (Lead ruling of 2026-12-03 21:09 CT, ruling 2).
- `glob(pattern, *, what, error=..., denied_entries=None)` takes wildcards in the last component only and no `**` (otherwise `ValueError`), so the folder is the only listing. A denied match is refused, or reported in `denied_entries` and left out. A `bytes` pattern is a `ValueError`, before any check or listing.
- `bundled_data(package, module_file, name, *, what, error=...)` needs the package already imported (otherwise `ImportError`: `get_data` would import it) and `module_file` (`str`, `bytes` or a path object) in the package's folder (otherwise `ValueError`), so the checked path is the one read.
- `replace(src, dst, ...)` and `mkstemp(dir, prefix=None, suffix=None, ...)`: `mkstemp` returns `(fd, absolute path)` as `tempfile.mkstemp` does (the path in the type of `dir`; no prefix or suffix when `None`), with at most `TEMP_NAME_ATTEMPTS` (16) names and the flags and retry rule of `waypoint.raid_readiness.make_temp_file`.

**`exits_2_on_denial(prefix)`** decorates a CLI `main`: a `CredentialPathDenied` raised inside it prints one line on stderr, `<prefix>: refusing <what>: CREDENTIAL_PATH_DENIED: <rule>` (plus ` (in the resolved full path)`), and the main returns 2. The line is rebuilt from `what`, `rule` and `resolved`, so a subclass cannot add the path. Everything else passes through. It is for targets the user named (inputs and `--out`).

**Limits.** The rule covers the call, as the threat model below scopes it. Not covered:
- **Python importing its own package code.** An import reads `waypoint/` and `scripts/` files and their `__pycache__` without this module. `tests/test_no_links_in_package.py` covers this structurally. It walks both folders of the checkout, every `__pycache__` included, without following links. It fails listing any symlink, junction or other Windows reparse point it finds. It does not look at the standard library or other folders on `sys.path`.
- **`ATTACH` / `VACUUM INTO` on the returned connection.** SQL run on a connection `sqlite_connect` returned can open, create or write other files that the guard never sees: `ATTACH` (another database and its side files), `VACUUM INTO` (a new file), SQLite's own temporary files and a super-journal across attached databases.
- **Other later use of a returned object:** a file object or descriptor used after the call; a `GuardedEntry`'s path handed to another call.
- **A caller that deliberately redirects a call**, for example a `factory=` connection class, a replaced real function, or a raw `os` call. The refused arguments above are the ones the guard knows of.
- **A symlink swapped between the check and the call (TOCTOU).** It checks, then calls. A link made or changed in between is not seen, nor one made at a side file's name after `sqlite_connect` checked it and before SQLite opens that side file later in the connection's life.
- **A deny list only.** It does not limit readers to the three allowed folders of the PC hard rule, and it does not limit where `makedirs`, `replace` or `mkstemp` write.

## Status

R1 and R1b of the credential-deny re-plan (PR #43 closed unmerged; this module is its `path_deny.py` minus `bundled_data`, with a stem rule and the WTF account tree exception added in R1; R1b replaced the stem rule with the substring word rule and added the AddOns tree). **No reader calls it yet.** Only `waypoint/guarded_fs.py` (R2a, above) imports `waypoint.path_deny`; no reader imports either, and neither is in the PC bundle (`scripts/build_pc_bundle.py` is unchanged). Existing reader checks such as `lua_sv.FORBIDDEN_NAMES` and `daily_snapshot` path checks stay as they are. Wiring follows in later slices: R2a (the guarded file system calls, above), R2b (a raw-call ratchet), then R3 (PC bundle readers), R4 (TOC reader and Addonwell export), R6 (the PowerShell collector), and R5a/R5b (box readers). Scan readers will record denied entries with reason `CREDENTIAL_PATH_DENIED` and the rule.

## Threat model

In scope: **misdirected paths** (a wrong `--input`, `--out` or `--db`, or a default that points somewhere unexpected) and **links that already exist** (symlinks and Windows junctions) on or beside such a path (SQLite side files included) that lead into a denied location. The resolved full path catches the second kind. The limits of `guarded_fs` are listed under "Guarded file system".

Out of scope: a concurrent local attacker who changes the file system between the check and the open (check-then-open races). This is a deny list only. It does not limit readers to the three allowed folders of the PC hard rule; that allowlist is separate work.
