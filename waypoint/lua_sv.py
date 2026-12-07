"""Data-only reader for WoW SavedVariables files.

SavedVariables are Lua files of the form ``Name = { ... }`` that the game
writes on logout. This module reads them as *data*: it tokenizes table
literals and never evaluates Lua. Anything outside the literal grammar the
game writes (function calls, operators, unterminated strings or tables) is a
``SavedVariablesError`` with the line number, so a truncated or corrupt file
fails loudly instead of yielding partial data.

Tables become ``list`` when their keys are exactly 1..n (Lua arrays) and
``dict`` otherwise (integer keys stay ``int``; a ``[true]`` / ``[false]`` key is a ``BoolKey``).

No Lua parser existed in this repo before T-002 (scripts/write_snapshots.py
was a hand-written one-shot import), so this is the shared one; reuse it
rather than writing another.
"""
from __future__ import annotations

import os
import re

from . import guarded_fs as gfs

MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_DEPTH = 64
WHAT = "SavedVariables file"  # names a refused input; a refusal never carries the path

# Files this pipeline must never open, even if a caller passes them.
FORBIDDEN_NAMES = frozenset({
    "config.wtf", "config-cache.wtf", "auth.json", "cap_sid", ".sandbox-secrets",
})


class SavedVariablesError(ValueError):
    """Malformed or unreadable SavedVariables input."""


class SavedVariablesDenied(SavedVariablesError, gfs.CredentialPathDenied):
    """A SavedVariables path that names or resolves into a credential/token/config location."""


_TOKEN = re.compile(r"""
    (?P<ws>[ \t\r\n\f\v]+)
  | (?P<lcomment>--\[(?P<leq>=*)\[.*?\](?P=leq)\])
  | (?P<comment>--[^\n]*)
  | (?P<lstring>\[(?P<seq>=*)\[.*?\](?P=seq)\])
  | (?P<string>"(?:[^"\\\n]|\\.|\\\n)*"|'(?:[^'\\\n]|\\.|\\\n)*')
  | (?P<number>-?(?:0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?))
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<punct>[{}\[\]=,;])
""", re.VERBOSE | re.DOTALL)

_ESCAPES = {"a": "\a", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t",
            "v": "\v", "\\": "\\", '"': '"', "'": "'", "\n": "\n"}
_ESC_RE = re.compile(r"\\(\d{1,3}|x[0-9a-fA-F]{2}|.)", re.DOTALL)


def _unescape(body: str, line: int) -> str:
    if "\\" not in body:
        return body

    def sub(m):
        e = m.group(1)
        if e.isdigit():
            n = int(e)
            if n > 255:
                raise SavedVariablesError(f"line {line}: bad escape \\{e}")
            return chr(n)
        if e[0] == "x" and len(e) == 3:
            return chr(int(e[1:], 16))
        if e in _ESCAPES:
            return _ESCAPES[e]
        raise SavedVariablesError(f"line {line}: bad escape \\{e}")

    return _ESC_RE.sub(sub, body)


def _tokens(text: str):
    pos, line, n = 0, 1, len(text)
    while pos < n:
        m = _TOKEN.match(text, pos)
        if not m:
            raise SavedVariablesError(f"line {line}: unexpected character {text[pos]!r}")
        kind = m.lastgroup
        raw = m.group(0)
        if kind in ("leq", "seq"):  # inner group names are never lastgroup at top level
            kind = "lcomment" if raw.startswith("--") else "lstring"
        if kind == "string":
            yield ("str", _unescape(raw[1:-1], line), line)
        elif kind == "lstring":
            body = raw[raw.index("[", 1) + 1: raw.rindex("]", 0, -1)]
            yield ("str", body[1:] if body.startswith("\n") else body, line)
        elif kind == "number":
            yield ("num", raw, line)
        elif kind == "name":
            yield ("name", raw, line)
        elif kind == "punct":
            yield ("p", raw, line)
        line += raw.count("\n")
        pos = m.end()
    yield ("eof", None, line)


def _number(raw: str, line: int):
    try:
        if raw.lstrip("-")[:2].lower() == "0x":
            return int(raw, 16)
        if re.fullmatch(r"-?\d+", raw):
            return int(raw)
        return float(raw)
    except ValueError as exc:  # pragma: no cover - regex already constrains it
        raise SavedVariablesError(f"line {line}: bad number {raw}") from exc


def _describe(tok):
    """Name a token by its kind only: a string or name token can hold a character
    GUID or other saved text, which never goes into an error message."""
    kind, val = tok[0], tok[1]
    if kind == "eof":
        return "end of file"
    if kind == "p":
        return repr(val)
    return {"str": "a string", "num": "a number", "name": "a name"}.get(kind, "a token")


class BoolKey:
    """A [true] / [false] table key. Python's True == 1 == 1.0 would fold it onto [1]; this key equals only the
    same bool (or a BoolKey of it), never an int, float or string key, so its table is never a list."""
    __slots__ = ("value",)

    def __init__(self, value: bool):
        self.value = value

    def __eq__(self, other):
        return type(other) in (BoolKey, bool) and getattr(other, "value", other) is self.value

    def __hash__(self):
        return hash(self.value)

    def __repr__(self):
        return "<lua_sv.BoolKey>"


class _Parser:
    def __init__(self, text: str):
        self.toks = _tokens(text)
        self.cur = next(self.toks)

    def advance(self):
        tok = self.cur
        if tok[0] != "eof":
            self.cur = next(self.toks)
        return tok

    def expect(self, kind, value=None):
        tok = self.advance()
        if tok[0] != kind or (value is not None and tok[1] != value):
            want = value or kind
            got = _describe(tok)
            raise SavedVariablesError(f"line {tok[2]}: expected {want!r}, got {got}")
        return tok

    def value(self, depth):
        if depth > MAX_DEPTH:
            raise SavedVariablesError(f"line {self.cur[2]}: tables nested deeper than {MAX_DEPTH}")
        kind, val, line = self.cur
        if kind == "str":
            self.advance()
            return val
        if kind == "num":
            self.advance()
            return _number(val, line)
        if kind == "name":
            if val in ("true", "false", "nil"):
                self.advance()
                return {"true": True, "false": False, "nil": None}[val]
            if val in ("inf", "nan"):  # never written by the game; refuse rather than guess
                raise SavedVariablesError(f"line {line}: non-finite number {val}")
            raise SavedVariablesError(f"line {line}: unexpected bare name (not data)")
        if kind == "p" and val == "{":
            return self.table(depth + 1)
        got = _describe(self.cur)
        raise SavedVariablesError(f"line {line}: expected a value, got {got}")

    def table(self, depth):
        self.expect("p", "{")
        keyed, seq = {}, []
        while not (self.cur[0] == "p" and self.cur[1] == "}"):
            if self.cur[0] == "eof":
                raise SavedVariablesError(f"line {self.cur[2]}: unterminated table")
            if self.cur[0] == "p" and self.cur[1] == "[":
                self.advance()
                key = self.value(depth)
                if key is None or isinstance(key, (dict, list)):
                    raise SavedVariablesError(f"line {self.cur[2]}: bad table key")
                self.expect("p", "]")
                self.expect("p", "=")
                keyed[BoolKey(key) if isinstance(key, bool) else key] = self.value(depth)
            elif self.cur[0] == "name" and self.cur[1] not in ("true", "false", "nil"):
                key = self.advance()[1]
                self.expect("p", "=")
                keyed[key] = self.value(depth)
            else:
                seq.append(self.value(depth))
            if self.cur[0] == "p" and self.cur[1] in (",", ";"):
                self.advance()
            elif not (self.cur[0] == "p" and self.cur[1] == "}"):
                got = _describe(self.cur)
                raise SavedVariablesError(f"line {self.cur[2]}: expected ',' or '}}', got {got}")
        self.expect("p", "}")
        for i, v in enumerate(seq, 1):
            keyed[i] = v
        # Lua stores no nil values: `nil, -- [1]` holds a position (empty gear
        # slot) but makes no entry, and neither does `[k] = nil`.
        keyed = {k: v for k, v in keyed.items() if v is not None}
        n = len(keyed)
        if n and all(isinstance(k, int) and not isinstance(k, bool) for k in keyed) \
                and set(keyed) == set(range(1, n + 1)):
            return [keyed[i] for i in range(1, n + 1)]
        return keyed if keyed else {}

    def document(self):
        out = {}
        while self.cur[0] != "eof":
            name = self.expect("name")[1]
            self.expect("p", "=")
            out[name] = self.value(0)
            if self.cur[0] == "p" and self.cur[1] == ";":
                self.advance()
        return out


def parse_text(text: str) -> dict:
    """Parse SavedVariables text into {global_name: value}."""
    return _Parser(text.lstrip("\ufeff")).document()


def read_capped(path: str) -> bytes:
    """Read one SavedVariables file once (credential-name refusal and byte cap enforced on the
    open file), so a caller can hash and parse the same bytes. Raises SavedVariablesError."""
    if os.path.basename(path).lower() in FORBIDDEN_NAMES:
        raise SavedVariablesError(f"refusing to open {os.path.basename(path)} (credential/config file)")
    try:
        with gfs.open(path, "rb", what=WHAT, error=SavedVariablesDenied) as fh:
            size = os.fstat(fh.fileno()).st_size
            if size > MAX_FILE_BYTES:
                raise SavedVariablesError(f"{os.path.basename(path)}: {size} bytes is over the {MAX_FILE_BYTES} byte cap")
            raw = fh.read(MAX_FILE_BYTES + 1)
    except OSError as exc:
        raise SavedVariablesError(f"{os.path.basename(path)}: cannot read ({exc.strerror})") from exc
    if len(raw) > MAX_FILE_BYTES:
        raise SavedVariablesError(f"{os.path.basename(path)}: over the {MAX_FILE_BYTES} byte cap")
    return raw


def parse_bytes(raw: bytes, name: str) -> dict:
    """Parse bytes from read_capped(); `name` (a file name, never a path) labels errors."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SavedVariablesError(f"{name}: not UTF-8 ({exc})") from exc
    try:
        return parse_text(text)
    except SavedVariablesError as exc:
        raise SavedVariablesError(f"{name}: {exc}") from None


def parse_file(path: str) -> dict:
    """Read and parse one SavedVariables file. Raises SavedVariablesError."""
    if os.path.basename(path).lower() in FORBIDDEN_NAMES:
        raise SavedVariablesError(f"refusing to open {os.path.basename(path)} (credential/config file)")
    try:
        size = gfs.getsize(path, what=WHAT, error=SavedVariablesDenied)
        if size > MAX_FILE_BYTES:
            raise SavedVariablesError(f"{os.path.basename(path)}: {size} bytes is over the {MAX_FILE_BYTES} byte cap")
        with gfs.open(path, "rb", what=WHAT, error=SavedVariablesDenied) as fh:
            raw = fh.read()
    except OSError as exc:
        raise SavedVariablesError(f"{os.path.basename(path)}: cannot read ({exc.strerror})") from exc
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SavedVariablesError(f"{os.path.basename(path)}: not UTF-8 ({exc})") from exc
    try:
        return parse_text(text)
    except SavedVariablesError as exc:
        raise SavedVariablesError(f"{os.path.basename(path)}: {exc}") from None
