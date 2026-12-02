# Contract digest guard (KGD-C1)

`scripts/contract_digest.py` computes one sha256 digest over the **official vendored contract set** (coach MODULE §2.1: the four v1 exchange formats and their examples, plus the companion `latest.json` schemas) and checks it in three places:

1. this repo's tree (`contract/` and `companion/schema/`) against the digest pinned in `contract/vendor-set.json`;
2. a git revision of this repo (the pinned source SHA), read from the commit, never the working tree;
3. the App's vendored copy (`contract/waypoint-v1/` in `runeops/kitguide-app`).

It replaces hand-checking the vendored copy. KITGUIDE §6 makes a contract change a paired change with pinned SHAs and a fixture digest; this is that digest. Stdlib only, Python 3.11 or newer, no network. git is only asked read-only verbs (`rev-parse`, `ls-tree`, `cat-file`).

## The manifest: `contract/vendor-set.json`

- `format` `kitguide-vendor-set`, `version` 1. Anything else is refused.
- `files`: every vendored file as `{source, vendor, role}`. `source` is the path in this repo, `vendor` is the path under the App's vendor root, `role` is `schema` or `example`.
- `not_vendored`: `{source, reason}` for every other schema. Every `*.schema.json` under `contract/` and every `*.json` under `companion/schema/` (the companion schemas are named `vN.json`) must be in `files` or `not_vendored`.
- `digest`: the pinned digest, `sha256:<64 lowercase hex>`.
- `description`: optional text. No other keys.

Paths use `/` only. Absolute paths, `..`, `.`, empty segments, backslashes, `:`, NUL, other control characters (tab, newline, ...) and text that is not valid UTF-8 are refused. A `source` may appear once across both lists, and a `vendor` once (also case-insensitively, for Windows checkouts).

The vendored set today: the four `contract/v1/*.schema.json` files for `waypoint-suggestions`, `feature-owner-map`, `feature-plan-proposals` and `addon-checks` (vendor path: the same file name), their four `contract/v1/examples/*.json` (vendor path `examples/<name>.json`), and `companion/schema/v2.json` and `v3.json` (vendor path `companion/schema/v2.json` and `companion/schema/v3.json`). The companion vendor path is a proposal; App slice C2 confirms it.

## Algorithm

```
digest = sha256( b"kitguide-contract-digest v1\n"
                 + for each entry, sorted by vendor (UTF-8 bytes):
                     "<vendor>\t<sha256 hex of the file's raw bytes>\n" )
```

Raw bytes only: no newline or whitespace normalisation, and the files are never parsed. Any single-byte change, a CRLF vs LF change, a renamed `vendor` path, or an added or removed entry changes the digest. The order of entries in the manifest does not. The digest depends on `vendor` paths, not `source` paths, so this repo and the App's copy give the same digest.

## Usage

```
python3 scripts/contract_digest.py compute|check|update
    [--source-root DIR | --rev REV [--repo DIR]] [--vendor-root DIR [--strict]]
    [--manifest FILE] [--digest sha256:HEX] [--json]
```

- **Reference** (the expected bytes): `--source-root DIR` (default: this repo), or `--rev REV`, a commit of `--repo` (default: this repo). With `--rev`, the manifest and every `source` file come from that commit.
- **Checked side:** the reference itself, or `--vendor-root DIR`, which reads each file at its `vendor` path and compares it with the reference byte for byte.
- `--manifest FILE`: default `<source-root>/contract/vendor-set.json`. It cannot be combined with `--rev`, because the commit's own manifest is used. If the `--manifest` file sits inside `--vendor-root`, that one path is not reported as EXTRA. It is matched by path only: a hard link to it under another name is EXTRA.
- `--digest sha256:HEX` (`check` only): the expected digest, for example the App's pin. The manifest pin is still checked too.
- `--strict` (with `--vendor-root`): files under the vendor root that are not in the manifest become drift. With or without `--strict`, every EXTRA file is checked like a listed one: a symlink, a non-regular file, a file over 1 MiB or an unreadable one is refused.
- `--json`: deterministic JSON (sorted keys, no absolute paths).

Commands:

- `compute`: print each file's sha256 and the digest. No pin comparison.
- `check`: `compute`, then the computed digest must equal the manifest pin (otherwise `STALE_PIN`) and `--digest` if given (otherwise `DIGEST_MISMATCH`).
- `update`: source-root mode only. Rewrites only the manifest's `digest` value (the rest of the file stays byte-identical) with an atomic replace. It writes nothing if anything else is wrong, or if the pin is already current.

The test suite runs `check` on this repo (`tests/test_contract_digest.py`), so CI fails on an in-place edit of a vendored file or a new unclassified schema.

Output names every problem. Per file: `ok`, `MISSING` (which side) or `MISMATCH` (expected and actual sha256, plus a hint when only CRLF vs LF differs; nothing is ever normalised). Also `EXTRA` vendor files (reported, and drift only with `--strict`), `UNCLASSIFIED` schemas, `NOT_VENDORED_MISSING` entries, `STALE_PIN` and `DIGEST_MISMATCH`.

## Exit codes

| Exit | Meaning |
|---|---|
| 0 | ok |
| 1 | drift: a file missing, a byte difference, an unclassified schema, a `not_vendored` entry that does not exist, a stale pin, a `--digest` mismatch, or EXTRA with `--strict` |
| 2 | refused (fail closed): unreadable or malformed manifest (strict JSON: no duplicate keys, no NaN), unknown format or version, duplicate `source` or `vendor`, bad path, symlink (also a symlinked parent directory, also dangling), non-regular file (directory, FIFO, device), file over 1 MiB, unreadable file, a directory that cannot be listed, a file name that is not UTF-8 or has a control character, bad `--digest`, unknown rev or no manifest at that rev, conflicting flags. This applies to every file the guard touches: `files`, `not_vendored` entries, EXTRA files under a vendor root, and everything under `contract/` and `companion/schema/` (in a tree or a commit) |

An unreadable file or directory is never treated as absent or empty. Only a path where nothing exists is absent (`MISSING` or `NOT_VENDORED_MISSING`, exit 1). When a file is missing, no digest is computed.

Conflicting flags: `--rev` with `--source-root`, `--repo` without `--rev`, `--rev` with `--manifest`, `--strict` without `--vendor-root`, `--digest` with any command but `check`, and `update` with `--vendor-root` or `--rev`.

## How the App pins it

The App records two values for its vendored copy: the kitguide-data **source SHA** it copied from, and the **digest** at that SHA (the `digest` in `contract/vendor-set.json` at that commit). Its CI (App slice C2, a separate paired slice) checks out kitguide-data at the source SHA and runs:

```
python3 scripts/contract_digest.py check --rev <source SHA> \
    --vendor-root <app>/contract/waypoint-v1 --digest sha256:<pinned digest> --strict
```

That proves three things agree: the commit's manifest pin, the App's own pin, and the bytes the App ships. A Windows checkout with CRLF line endings fails as `MISMATCH` with a CRLF hint. Fix the checkout (for example `.gitattributes` `-text` on the vendored files); never normalise the files.

## How to update (a deliberate, paired contract change)

1. In a paired contract slice (KITGUIDE §6, MODULE §2): add the new contract version (never edit a merged file in place, MODULE §2.2), and add it to `files` or `not_vendored` in `contract/vendor-set.json`.
2. Run `python3 scripts/contract_digest.py update`, then `check`.
3. Commit the change and the new pin together. The App slice then copies the files from that SHA and updates its `{source SHA, digest}` pin.
