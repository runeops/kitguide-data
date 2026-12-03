"""Test helper (stdlib only): make a module's temp-file creation fail, on any OS.

refuse_creating(module, exc) patches module.os.open so that every call that creates a file
(O_CREAT in the flags) is recorded and raises exc() instead; every other os.open (the reads
the code under test makes) is the real one. It returns (patcher, attempts): attempts is the
list of paths whose creation was refused, so a test can assert how many names were tried.

FakeOs(name, ...) is a stand-in for a module's os (os.name, os.open and os.access
overridden, everything else the real os), used to run the Windows branch of a temp-file
name loop on any OS: in a Windows directory whose ACL denies creating files, os.open raises
PermissionError while os.access(dir, W_OK) (which ignores ACLs) is true."""
import os
from unittest import mock


def refuse_creating(module, exc):
    attempts, real = [], os.open

    def fake(path, flags, *a, **kw):
        if flags & os.O_CREAT:
            attempts.append(os.fspath(path))
            raise exc()
        return real(path, flags, *a, **kw)
    return mock.patch.object(module.os, "open", fake), attempts


class FakeOs:
    def __init__(self, name, exc, writable=True):
        self.name, self._exc, self._writable, self.attempts = name, exc, writable, []

    def __getattr__(self, attr):
        return getattr(os, attr)

    def open(self, path, flags, *a, **kw):
        self.attempts.append(os.fspath(path))
        raise self._exc()

    def access(self, *a, **kw):
        return self._writable
