"""Tests and scripts carry no real character GUIDs, no real realm id in a GUID,
and no guildmate names (Sentinel T-003 #13). Synthetic values only: GUIDs
Player-0000-..., guildmates like "Testg Guildmate".

Names are checked by sha256 of the lowercased token so this file never spells
them. Out of scope on purpose: WAYPOINT.md / routines (Waypoint's files, they
name the guild roster) and the guild slug in scripts/blizzard_pull.py and the
guild name in scripts/write_snapshots.py (Nathan's own guild, used to pull it).
"""
import hashlib
import os
import re
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUID_REALM = re.compile(r"Player-(\d+)-")
TOKEN = re.compile(r"[A-Za-z0-9]+")
# sha256 of lowercased guildmate first names / guild surname.
BANNED_SHA256 = {
    "c8d2bd2688c9385243a7436f6909811d788bfdfd33acc6ae2e24ce673b9a7fda",
    "57da862ad2470151045a99c7e6247120b0b130722115222c31360ffa744b745d",
    "22bbd8b4d023eed7fd07ff93f60ea03325a66f1b529332b693f7857a6218ffb2",
    "4e6aa841d90a86f175c1298cc23c1ade8b644b70d088adb0ad253ac66fbcd022",
    "64f25197057b351721da772c3448b7c59cbcc774843566afd6f5a442fe189e27",
    "204b1e7cbf83054c40ea71b3ebab45be2e081f7d9e9e732e8901d5c051836bb2",
    "74012866a78f38df50695eac28920f24aea5f18164d294095b56cbd0d54ba253",
}


def tracked(prefixes):
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return sorted(f for f in out.splitlines() if f.startswith(prefixes) and os.path.isfile(os.path.join(ROOT, f))
                  and not f.endswith((".zip", ".pyc")))


def read(rel):
    with open(os.path.join(ROOT, rel), "rb") as fh:
        return fh.read().decode("utf-8", "replace")


class NoThirdPartyIds(unittest.TestCase):
    def test_guids_are_synthetic(self):
        for rel in tracked(("tests/", "scripts/", "waypoint/", "config/", "contract/")):
            realms = set(GUID_REALM.findall(read(rel))) - {"0000"}
            self.assertEqual(realms, set(), rel)  # names the file, never the value

    def test_no_guildmate_names_in_tests(self):
        for rel in tracked(("tests/",)):
            hits = {t for t in set(TOKEN.findall(read(rel)))
                    if hashlib.sha256(t.lower().encode()).hexdigest() in BANNED_SHA256}
            self.assertEqual(len(hits), 0, rel)

    def test_detector(self):
        fake = "Player-" + "12" + "34-00AB Player-0000-0001"  # assembled so this file passes its own scan
        self.assertEqual(GUID_REALM.findall(fake), ["1234", "0000"])
        self.assertEqual(len(BANNED_SHA256), 7)


if __name__ == "__main__":
    unittest.main()
