# Credential, token and config path deny rule (KGD-rails-deny-rule, R1 and R1b; guarded file system, R2a; no-raw-read lint, R2b and R2c)

`waypoint/path_deny.py` decides whether a path names, or resolves into, a credential, token or config location. It serves KITGUIDE §3 hard rule 3 (agents never open credential, token or config files: `auth.json`, `.sandbox-secrets`, `cap_sid`, `Config.wtf`, `config-cache.wtf`, `.codex/`, anything named like a secret) and §1 (read-only extraction). Stdlib only, Python 3.12 (what CI tests, on `ubuntu-latest` and `windows-latest`). The expected verdicts are in `tests/fixtures/path_deny_vectors.json` (path, expected rule or `null`, note), driven by `tests/test_path_deny_rule.py` on every OS.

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

`waypoint/guarded_fs.py` (R2a, KGD-rails-guarded-fs-core; stdlib only, Python 3.12 (what CI tests), Windows and Linux) wraps the calls readers use to open, list, stat or write a data path. **The rule:** every path the real call opens, lists, stats, creates or renames is passed to `check_path(path, what=what, error=error)` in that same call, before the real call runs, using the one value `os.fspath` gave. `check_path` judges the given path with no file-system call, then its resolved full path. Each path argument is converted once (to `str` or `bytes`). That value is checked and passed to the real call, so a path object (`os.PathLike`) is asked once. Anything else, an integer file descriptor included, gets `os.fspath`'s own `TypeError`. `what` is a required keyword naming the input (the message never carries the path); `error` is `CredentialPathDenied` (re-exported) or a reader's subclass. It has no `exec`, `eval`, `compile`, `__import__` or `importlib` (pinned by an AST test, `NoCodeLoading`), and `bundled_data` refuses a package that is not already imported, so `get_data` does not import one. Code loading (`load_source` in the closed PR #46) was dropped by the R2 re-plan (Lead ruling of 2026-12-03 23:21 CT); its four trunk callers stay as they are.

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

## No-raw-read lint

`tests/test_no_raw_fs.py` (R2b, KGD-rails-raw-fs-lint; capped in R2c, KGD-rails-raw-fs-lint-cap) turns "read through `guarded_fs`" into a test: it fails when a function in `waypoint/` or `scripts/` has more unguarded opens or reads of a symbol than the baseline lists, and the baseline can only shrink. It counts per file, function and symbol, not per line (see Baseline). It is a ratchet against ordinary code, not a proof. A deliberate dodge through one of the known limits below, or through a form nobody has listed yet, is a review finding, not a lint finding.

**Scope cap** (Lead ruling of 2026-12-04 08:41 CT, R2c). The lint's resolution rules and symbol lists are frozen as they were at R2b's last commit (3814c4a): it follows names only in the ways listed under "How names are resolved", and no module or call is added to its lists, nor a rule to its resolution, in answer to a review. Counting stays per file, function and symbol. The lint is reopened only by a raw read written in ordinary code that passes it, which is a bug, fixed with a test. Ordinary code is a raw read written the way the scanned files and the stdlib docs write one: a direct call of a flagged function, through an import alias or a from-import, or through one plain name bound to it, in any scope, branch or order, and any import of a listed module. A form written to avoid the lint is a review finding against the change that uses it, not a lint finding. The run-time control for hard rule 3 is `waypoint/path_deny.py` and `waypoint/guarded_fs.py`, which check each path in the call that opens it; the cap narrows this secondary check, not the rule. The known limits below are not exhaustive.

**What is scanned.** Every `waypoint/*.py` and `scripts/*.py`, parsed with `ast`, except two kinds of file:
- `waypoint/guarded_fs.py` (`GUARDED`), the guarded module itself. It holds the real open, list and connect calls, and each runs only after `check_path` in the same call (`tests/test_guarded_fs.py`). A test pins the constant and its one-line reason (`GUARDED_REASON`).
- the three allowlisted scripts (below).

There is no other exclusion. `waypoint/path_deny.py` is scanned (its only I/O is `os.path.realpath`), and a test pins that it has no lines. The scan is flat, so a test fails if a `.py` or `.pyw` file (any case) sits anywhere under `waypoint/` or `scripts/` that the scan does not list, a subfolder for example. Today the only subfolder entry is `scripts/pc/source-health-collect.ps1`, which is not Python. A file that Python parses but that nests more than `MAX_DEPTH` (200) AST levels deep, too deep for the recursive walk, or whose walk still runs out of stack, is not walked: it is recorded as the one symbol `<module>::unscannable` (R2c fix 1), so it fails the baseline test as a new line, while a file Python cannot parse fails it with the parse error, as before.

**What is flagged.** Only calls that open or read a path's contents (Lead ruling of 2026-12-03 21:56 CT), each reference to one (a call, the function passed as a value, a `from os import listdir`):
- builtin `open`, `io.open`, `os.open`, `os.listdir`, `os.scandir`, `os.walk`, `sqlite3.connect`, `pkgutil.get_data`, `importlib.util.spec_from_file_location`;
- the other stdlib openers `io.open_code`, `io.FileIO`, `codecs.open`, `os.fwalk`, `runpy.run_path`, `importlib.machinery.SourceFileLoader`, and the import and run paths `runpy.run_module`, `importlib.machinery.SourcelessFileLoader`, `zipimport.zipimporter` (none is used on trunk);
- imports of `glob`, `pathlib`, `shutil`, `tempfile`, `zipfile`, `fileinput` and `linecache` (symbol `import:<module>`);
- the stdlib's other readers (review 2 of R2b; none is used on trunk). A module whose API opens, lists, loads or writes a path the caller gives is flagged on import, like `pathlib`: `gzip`, `bz2`, `lzma`, `tarfile`, `zipapp`, `dbm`, `shelve`, `wave`, `mailbox`, `netrc`, `configparser`, `mimetypes`, `gettext`, `http.cookiejar`, `http.server`, `xml.etree`, `xml.dom`, `xml.sax`, `filecmp`, `tabnanny`, `py_compile`, `compileall`, `pyclbr`, `modulefinder`, `tokenize`, `trace`, `profile`, `cProfile`, `pstats`, `tracemalloc`, `doctest`, `pydoc`, `site`, `unittest`, `optparse`, `ssl`, `ctypes`, `tkinter`, `turtle`, `webbrowser`, `pty`, `venv`, `ensurepip`, `logging.config`, `logging.handlers`, `importlib.resources`, `importlib.metadata`, `importlib.readers`, `importlib.simple`, the modules removed in 3.13 but importable on 3.12 (`aifc`, `sunau`, `imghdr`, `sndhdr`, `uu`, `pipes`, `mailcap`, `nntplib`, `msilib`, `spwd`), and the C modules `_winapi`, `_dbm`, `_gdbm`, `_ssl`, `_ctypes`, `_tkinter`, `_imp`. The import counts in any form: `import`, `from`, `from importlib import resources`, a literal import call (the module `__import__("a.b")` loads, though it returns `a`), or the module reached as an attribute of its package (`importlib.resources` after `import importlib`, `getattr(importlib, "metadata")`). As for `pathlib`, the calls into a module flagged on import are not counted one by one;
- readers in modules that code imports for other reasons, flagged by name so each call counts: `os.startfile`, `sqlite3.Connection`, `pkgutil.iter_modules`, `pkgutil.walk_packages`, `pkgutil.get_importer`, `importlib.machinery.ExtensionFileLoader`, `importlib.machinery.FileFinder`, `importlib.machinery.PathFinder`, `importlib.abc.FileLoader`, `argparse.FileType`, `logging.FileHandler`, `logging.basicConfig`, `platform.libc_ver`, `winreg.LoadKey`, `winreg.SaveKey`, and `importlib.resources`' readers `files`, `as_file`, `read_binary`, `read_text`, `open_binary`, `open_text`, `path`, `contents`, `is_resource` (also reachable as attributes of `importlib`, so flagged by name as well as on import). `sqlite3.Connection` and `io.FileIO` used as an annotation are types and record nothing; used as a value (`isinstance(c, sqlite3.Connection)`) they are recorded. Trunk annotates with `sqlite3.Connection` in `news_feed.py`.

Resolve and metadata calls (`os.path.realpath`/`abspath`, `os.stat`/`lstat`, `os.path.exists`/`isfile`/`isdir`/`islink`/`getsize`/`getmtime`) are not flagged, nor are calls that take a descriptor or an open file rather than a path (`os.fdopen`, `mmap.mmap`, `json.load`, `csv.reader`, `plistlib.load`, `zoneinfo.ZoneInfo.from_file`). A module-level `main` or `pc_main` not decorated with `exits_2_on_denial(...)` from `waypoint.guarded_fs` is listed as symbol `main::undecorated` (or `pc_main::undecorated`).

**How names are resolved.** Each name is resolved through:
- the bindings of its scope: the import statements (`import os as o`, `import os.path as p`, `from os import listdir as ld`, `from importlib import util`, `from os import *`); assignments (`=`, `:=`, annotated, chained, a tuple to a tuple of the same length) and parameters with a default, which hold what their value resolves to (review 2 of R2b, below); and `def`, `class`, parameters' passed values, `for`/`with`/`except`/`match` targets, `del`, other unpacking and call results, which bind a value the lint does not resolve. The bindings are flow-insensitive (review 1 of R2b): a name bound more than once in one scope may be any of them, whatever their order, branch (`if`/`else`, `try`/`except`) or a later `del`, and a reference is recorded once for each flagged candidate. So `from waypoint import guarded_fs as fs; import os as fs; fs.open(p, 0)` records `os.open` in either order, and `import os as fs; import io as fs; fs.open(p)` records `os.open` and `io.open`;
- Python's scope rules for which scope that is. A scope's own names hide the outer ones, unless declared `global` or `nonlocal`, in which case its bindings count in the module or the enclosing function. Otherwise the name comes from the enclosing functions, then the module, then builtins. Methods skip their class body. Lambdas and comprehensions are scopes too, recorded under the enclosing function. So a function-local `from waypoint import guarded_fs as fs` hides a module-level `import os as fs` inside that function (there `fs` is never `os`), and a function-local `import os as fs` is `os` there whatever the module binds. A parameter or comprehension variable named `os` is local too: a module passed in is recorded where it is passed (`alias:os`);
- builtins, `builtins.open` and `__builtins__`;
- the other spellings of the same modules: `_io`, `_pyio`, `posix`, `nt`, `posixpath`, `ntpath`, `genericpath`, `sqlite3.dbapi2`, `_sqlite3`, `importlib._bootstrap_external`, `_frozen_importlib_external` and `_frozen_importlib`;
- `getattr(<x>, "<literal>")`;
- import calls with a literal name: `__import__`, `importlib.import_module`, `importlib.__import__` and `pkgutil.resolve_name`. Each resolves to the module it returns, so `__import__("os").open` is `os.open`;
- either arm of `a if c else b` and `a or b`.

**Calls through a bound name** (review 2 of R2b). A name bound to a flagged function or module is itself a flagged reference wherever it is used. `opener = os.open` records `os.open` where it is written, and each later reference to `opener`, a call or a value, records `os.open` again, so a binding and N calls count N + 1, and one more call fails the baseline. The same holds for `from os import open as o` (the import and each call), `rd = io.open`, `def f(p, opener=open)` (the default where the `def` is, each call in `f`), `opener = guarded_fs.open if c else os.open` and the multi-binding rule above (one branch binding `os.open` is enough). A module bound to a name is an alias where it is bound and resolves through the name after: `fs = os; fs.open(p, 0)` records `alias:os` and `os.open`. A name bound to another bound name follows it, however long the chain and in whatever order it is written: before the visit, the lint resolves every bound value in the file again and again until none changes (R2c; R2b stopped after 20 rounds, so a chain of 21 names written in reverse order lost the call). A bound value keeps dotted names of at most `NAME_PARTS` (5) parts; a longer one becomes a value the lint does not resolve. So the values can hold only finitely many names, and since they only grow, the loop ends, also on a name bound to its own attribute (`datetime = datetime.datetime`, or `c = c.dev` and `c = c.prod` in two branches). The longest flagged name or spelling has 3 parts (a test pins that it plus 2 is at most `NAME_PARTS`), so a bound value can still hold a flagged name with a private name beneath it. A cycle of names with nothing else bound ends as a value the lint does not resolve.

**Aliases** (Lead ruling of 2026-12-03 23:21 CT: an alias of an open is still an open). The modules that own a flagged call are `os`, `io`, `builtins`, `sqlite3`, `pkgutil`, `importlib`, `importlib.util`, `importlib.machinery`, `importlib.abc`, `importlib.resources`, `runpy`, `zipimport`, `codecs`, `argparse`, `logging`, `platform` and `winreg`, under any spelling above. Such a module may appear in only two places:
- as the base of `module.name`;
- as the first argument of `getattr` or `hasattr` with a literal name. `getattr(os, "open")` is `os.open` and is flagged as such; `getattr(os, "O_BINARY", 0)` and `hasattr(os, "fchmod")` are nothing.

Anything else is recorded as `alias:<module>`, whether or not a flagged call follows. Recorded forms:
- assignment (`fs = os; fs.open(p, 0)`), function argument, default value (`def f(m=os)`), container, return value;
- `getattr` or `hasattr` with a non-literal name, and `vars(os)`;
- a module that a literal import call returns, kept or passed on (`m = __import__("os")`);
- a private or dunder name under the module: `os.__dict__`, `os.stat.__self__`, `importlib._bootstrap`. Under `builtins` this counts only directly (`builtins.__dict__`), since calls such as `Exception.__init__` are ordinary code.

Two decisions:
- `os.path` owns no flagged call, so `p = os.path` records nothing.
- An import call with a non-literal name (`importlib.import_module(name)`), or an import function used as a value (`load = importlib.import_module`), is recorded as `import:<dynamic>`. The lint cannot tell which module it loads.

**Known limits.** These are the changes the lint does not catch today. Each is one of the 8 rows of `KNOWN_LIMITS` in the test (R2c regrouped them; a test pins exactly 8), pinned as not flagged (or, for the swap, as no baseline change), so that the lint learning one is a visible change, and each row has its own test showing what it says. The list is not exhaustive (see Scope cap).
1. a name looked up at run time: `sys.modules["os"].open(p, 0)`, `globals()["os"]` or `locals()["os"]`, and `eval` or `exec` of text;
2. a flagged function or module held anywhere but a plain name: an object attribute (`self.opener`), a container (`d["open"]`), a call's result (`functools.partial(os.open)`, `make()(p)`), a `for` or `with` target (`for opener in openers: opener(p, 0)`). It is recorded once, where it is stored (`d = {"o": os.open}` records `os.open`); calls through it are not counted;
3. a module or function reached at run time through another object's attributes: `os.path.os.open(p, 0)`, `len.__self__.open(p)`, `__loader__.get_data(p)`;
4. a use in a module or class body that runs before that body binds the name: `open(p)` followed by `from waypoint.guarded_fs import open` at module level is taken as the guarded `open`, though the first call is the builtin. The same holds in a class body (`class A:` whose body calls `open(p)` and then runs `from waypoint.guarded_fs import open`) when no guarded `open` is bound at module level before the class. The row's test runs each form with a recording builtin `open` to show the early call is the builtin, and the lint records neither;
5. a swap inside one function that keeps its count: a raw `open` replaced by a guarded call while a new raw `open` is added in the same function leaves the line `file::f::open::1` as it was. The baseline counts, it does not locate (see Baseline). This row is a (before, after) pair pinned as giving the same baseline lines;
6. a reader the lint cannot tell from a network call or a command: `urllib.request.urlopen` of a `file:` URL (trunk uses `urlopen` for HTTP, and the lint does not read strings), and a program run by `subprocess` or `os.system` that opens the path in its own process;
7. a reader the lists do not name: a third-party package (`numpy.load(p)`), or a stdlib module the lists miss (`readline.read_history_file(p)`). The stdlib search behind the lists covered Python 3.12 and 3.13 only;
8. a flagged type called inside an annotation: `def f(p, c: sqlite3.Connection(p)): ...` opens `p` when the `def` runs, but the two flagged types (`sqlite3.Connection`, `io.FileIO`, `ANNOTATION_TYPES`) record nothing anywhere inside an annotation, so that they can be used as types. The same call as a default value or in a body is recorded, and so is any other flagged call inside an annotation (`def f(p, c: open(p))` records `open`).

Also not flagged, by decision (R2b fix 2; none is used on trunk): `argparse.ArgumentParser(fromfile_prefix_chars=...)`, which reads `@file` arguments given on the command line; `shlex` include files (an attribute set on the object); `zoneinfo` (time zone data by key under `TZPATH`; `ZoneInfo.from_file` takes an open file); `traceback`, `inspect`, `pdb` and `dis` (the program's own source lines, a debugger, a command line tool); `sysconfig` (the installation's own files).

A local `def` or assignment that shadows a builtin was a known limit before R2b fix 1. It is now a binding like any other, so `def getattr(m, n): return m` followed by `getattr(os, "path")` records `alias:os`.

**Baseline.** The lint result must equal `tests/raw_fs_baseline.txt` exactly:
- the format is sorted `file::function::symbol::count  # <owner>` lines, one per file, function and symbol, with `/` in paths on every OS;
- `function` is the qualified name, or `<module>` at module level.

A new line or a higher count fails, and so does a stale line or a lower count, so a migration must shrink the file. The ratchet is per file, function and symbol count, not per line (a Lead-accepted design). A raw read in a new function, a new symbol in a function, or one more of a symbol in a function fails. A swap inside one function at the same count does not: one raw read replaced by a guarded call while another raw read of the same symbol is added elsewhere in that function. That is a review item, and a known limit above. The failure prints both kinds of line and the command to regenerate. The test never writes the baseline (a structural test pins that only `write_baseline()` opens it for writing, from the `__main__` block). When a change is intended, regenerate it with `python3 tests/test_no_raw_fs.py --write-baseline`.

Owners (`OWNERS` in the test) follow the re-plan's stack:

| Owner | Files |
|---|---|
| R3 (PC bundle readers) | `addon_integrations`, `ah_writs`, `daily_snapshot`, `inventory`, `lua_sv`, `schema_check`, `tracked_items`, `wayscribe` |
| R4 | `waypoint/toc_reader.py`, `scripts/toc_reader.py`, `scripts/addonwell_export.py`, `waypoint/addon_checks.py` |
| R5a | `day_diff`, `gear_upgrades`, `import_snapshot`, `lockouts`, `raid_readiness`, `source_health` |
| R5b | `ah_prices`, `itemdb`, `leather_prices`, `news_feed`, `scripts/bbb_crosscheck.py`, `scripts/blizzard_pull.py`, `scripts/export_companion.py`, `scripts/onyxia_attunement.py`, `scripts/write_snapshots.py` |

At R2c the baseline has 116 lines: R3 35, R4 13, R5a 31, R5b 37, C8r5 0 (R2b's 113 plus the three `waypoint/addon_checks.py` lines below). By symbol:

| Symbol | Lines |
|---|---|
| `open` | 45 |
| `main::undecorated` / `pc_main::undecorated` | 21 |
| `os.listdir` | 13 |
| `import:` (`tempfile` 8, `pathlib` 3, `shutil` 1, `glob` 1) | 13 |
| `sqlite3.connect` | 11 |
| `pkgutil.get_data` | 4 |
| `importlib.util.spec_from_file_location` | 5 |
| `os.open` | 3 |
| `os.scandir` | 1 |

No trunk line is an `alias:` or `import:<dynamic>`. The only `getattr` calls on these modules on trunk are `getattr(os, "O_…", 0)` flag lookups, which record nothing. The five `spec_from_file_location` lines are trunk's dynamic loads: the four the R2 re-plan left to their owners when it dropped `load_source`, and `addon_checks`' own (below). Each owner retires its own line.

`waypoint/addon_checks.py` came with C8 round 5 (PR #42). It has three lines, all owned by R4 through its one `OWNERS` entry (Lead ruling of 2026-12-04 09:06 CT; no product or lint change, no `open(fd)` exemption):
- `_load_export::importlib.util.spec_from_file_location`, the fifth dynamic load (it loads `scripts/addonwell_export.py`);
- `main::main::undecorated`: its `main` catches `CredentialPathDenied` itself and exits 2, but is not decorated with `exits_2_on_denial(...)`;
- `write_output::open`: `open(fd, "wb")` on the descriptor `guarded_fs.mkstemp` returned. It opens no path, but the lint flags builtin `open` by name and does not read arguments.

**Allowlist, exactly three scripts by name** (they cannot import `waypoint`; Lead ruling of 2026-12-03 21:09 CT, ruling 5). A test asserts exactly these three, each with a non-empty one-line reason. If `path_deny` ever needs an exemption it goes here with a reason and the test asserts four; there is never a separate skip.
- `scripts/build_pc_bundle.py`: builds the PC zip from repo files and must run with no `waypoint` import side effects.
- `scripts/contract_digest.py`: self-contained contract digest guard that hashes this repo's tree, a git revision, or the App's vendored copy, with no `waypoint` import.
- `scripts/slice_guard.py`: self-contained D-015 slice gate that reads slice files and git state and must not depend on the package it guards.

## Status

R1 and R1b of the credential-deny re-plan (PR #43 closed unmerged; this module is its `path_deny.py` minus `bundled_data`, with a stem rule and the WTF account tree exception added in R1; R1b replaced the stem rule with the substring word rule and added the AddOns tree). R2a added `waypoint/guarded_fs.py` (above), R2b the no-raw-read lint, and R2c its scope cap, the bounded fixed point and the 116-line baseline (above). **One reader calls `guarded_fs` so far:** `waypoint/addon_checks.py` (C8 round 5, PR #42); its raw lines left are the three R4 lines above. No other reader imports either module, only `waypoint/guarded_fs.py` imports `waypoint.path_deny`, and neither is in the PC bundle (`scripts/build_pc_bundle.py` is unchanged). Existing reader checks such as `lua_sv.FORBIDDEN_NAMES` and `daily_snapshot` path checks stay as they are. Wiring follows in later slices: R3 (PC bundle readers), R4 (TOC reader and Addonwell export, and the three `addon_checks` lines), R6 (the PowerShell collector), and R5a/R5b (box readers). Scan readers will record denied entries with reason `CREDENTIAL_PATH_DENIED` and the rule.

## Threat model

In scope: **misdirected paths** (a wrong `--input`, `--out` or `--db`, or a default that points somewhere unexpected) and **links that already exist** (symlinks and Windows junctions) on or beside such a path (SQLite side files included) that lead into a denied location. The resolved full path catches the second kind. The limits of `guarded_fs` are listed under "Guarded file system".

Out of scope: a concurrent local attacker who changes the file system between the check and the open (check-then-open races). This is a deny list only. It does not limit readers to the three allowed folders of the PC hard rule; that allowlist is separate work.
