# Credential, token and config path deny rule (KGD-rails-deny-rule, R1)

`waypoint/path_deny.py` decides whether a path names, or resolves into, a credential, token or config location. It serves KITGUIDE §3 hard rule 3 (agents never open credential, token or config files: `auth.json`, `.sandbox-secrets`, `cap_sid`, `Config.wtf`, `config-cache.wtf`, `.codex/`, anything named like a secret) and §1 (read-only extraction). Stdlib only, Python 3.11 or newer, Windows and Linux. The expected verdicts are in `tests/fixtures/path_deny_vectors.json` (path, expected rule or `null`, note), driven by `tests/test_path_deny_rule.py` on every OS.

## Rule

**Components.** A path is split on both `/` and `\` on every OS. Drive and UNC prefixes become ordinary components (`C:`, `?`, `server`, `share`); empty parts are skipped. Every component is judged: the file and every ancestor folder. Comparison is casefolded.

1. **Listed names, anywhere (files and folders):** `.codex`, `auth.json`, `.sandbox-secrets`, `cap_sid`, `config.wtf`, `config-cache.wtf`, `credentials.json` (`DENY_NAMES`). A component matches as written and as Win32 opens it: each `:`-separated segment is compared, as written and with trailing dots and spaces stripped. So `Auth.Json`, `Config.wtf.`, `Config.wtf ` (trailing space), `auth.json:stream`, `auth.json::$DATA` and drive-relative `C:auth.json` all match. Rule text: `a path component equals <name>`.
2. **Stems `token`, `secret`, `credential` (`DENY_STEMS`):** a component is denied when one of its words, minus one trailing plural `s`, is a stem. Words are the component split on every non-alphanumeric character (`.`, `_`, `-`, `:`, spaces) and at each lower-to-upper case boundary, then casefolded. Denied: `token.json`, `my_tokens`, `TokenCache`, `myToken.dat`, `client-secret.txt`, `Secrets`, `credentials`, `aws_credential`, `credential.json`, `sandbox-secrets`. Rule text: `a path component has the stem <stem>`.
3. **WTF account tree exception:** rule 2 does not apply to the components after a `WTF` component that is directly followed by `Account` (`<WOW>\WTF\Account\<ACCOUNT>\<Realm>\<Character>\...`): the account, realm, character, `SavedVariables` and file names. Rule 1 still applies there, so `config-cache.wtf` or `auth.json` inside the tree is denied while realm and character names like `TokenRealm`, `Secretvale`, `Credentia` or `Tokenhoof` pass. Ancestors before `WTF` (a user folder named `tokens`) still get rule 2.

**Order.** `check_path(path, *, what, error=CredentialPathDenied)` judges the given path first, with no file system call. Only if that passes does it resolve the full path with `os.path.realpath` (follows symlinks and Windows junctions) and judge the result with the same rule. A resolve failure (`OSError`, `ValueError` such as an embedded NUL, `RuntimeError`) is refused with the rule `the full path could not be resolved` (`UNRESOLVED`): fail closed. That `realpath` call is the module's only I/O.

**Refusal.** `CredentialPathDenied` is a `ValueError` with `code` `CREDENTIAL_PATH_DENIED`, `what` (the refused input, for example `--input`), `rule` and `resolved` (true when the resolved path matched, or could not be resolved). The message is `refusing <what>: CREDENTIAL_PATH_DENIED: <rule>`, plus ` (in the resolved full path)` when `resolved`. It never contains the path, given or resolved. Readers may pass a subclass as `error`.

**Helpers for scan readers.** `path_rule(path)` is the given-path verdict only (pure, no I/O). `rule_for(path)` is the full verdict (given, then resolved) as the rule text or `None`; it never raises for a denial and returns `UNRESOLVED` when resolution fails. `is_denied(path)` is `rule_for(path) is not None`. `components(path)` returns the split components.

**Decisions** (each is a vector in the fixture file):
- `auth.json.md`, `config.wtf.bak`, `cap_sid2`, `codex`, `Configs` pass: rule 1 needs equality.
- `tokenizer`, `Secretariat`, `secretary`, `detokenize`, `credentialing`, `Credentia`, `t0ken`, `tok-en` pass: no word is a stem.
- The split is exactly the ruled one: digits do not split words and an all-capitals run has no lower-to-upper boundary, so `token2.json`, `TOKENCache` and `accesstoken` pass. These are recorded in the fixture as known gaps for Lead.
- The tree starts only at `WTF` then `Account`, matched exactly (casefolded). `WTF.` or `Accounts` start no tree, so rule 2 stays on (fail closed).
- A component made of dots and spaces other than `.` (such as `..`) ends the tree exemption, so `WTF/Account/<ACCOUNT>/../../tokens` is denied on the given path.
- A `:` segment is judged on its own, which also catches a stream named like a secret (`notes.txt:secret`).
- An addon folder outside the tree (`Interface\AddOns\TokenTracker`) is denied by rule 2 (decision 1 of the re-plan: a denied entry is refused, not skipped).
- This suite's own temp folders and the repo checkout on the box and on both CI runners match no rule; the fixture has vectors for them and a test checks the live paths.

## Status

R1 of the credential-deny re-plan (PR #43 closed unmerged; this module is its `path_deny.py` minus `bundled_data`, with the stem rule and the WTF account tree exception added). **No reader calls it yet.** Nothing imports `waypoint.path_deny`, and it is not in the PC bundle (`scripts/build_pc_bundle.py` is unchanged). Existing reader checks such as `lua_sv.FORBIDDEN_NAMES` and `daily_snapshot` path checks stay as they are. Wiring follows in later slices: R2 (guarded file system calls and a raw-call ratchet), then R3 (PC bundle readers), R4 (TOC reader and Addonwell export), R6 (the PowerShell collector), and R5a/R5b (box readers). Scan readers will record denied entries with reason `CREDENTIAL_PATH_DENIED` and the rule.

## Threat model

In scope: **misdirected paths** (a wrong `--input`, or a default that points somewhere unexpected) and **links that already exist** (symlinks and Windows junctions) that lead into a denied location. The resolved full path catches the second kind.

Out of scope: a concurrent local attacker who changes the file system between the check and the open (check-then-open races). This is a deny list only. It does not limit readers to the three allowed folders of the PC hard rule; that allowlist is separate work.
