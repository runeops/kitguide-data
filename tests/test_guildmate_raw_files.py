"""LED-41 S1b (KITGUIDE section 3 hard rule 5): blizzard_pull's one atomic JSON writer, link safety, and guildmate
raw-file cleanup by the closed folder rule, projected with waypoint.guildmate_fields. A1-A13 of the slice packet.
Synthetic names and temp folders only; no network, no secrets."""
import json, os, sys, unittest
from unittest import mock
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _guildmate_world as gw  # noqa: E402
import test_tracked_characters_hygiene as hyg  # noqa: E402
from _symlinks import make_fifo, require_symlinks  # noqa: E402
from waypoint import guarded_fs, guildmate_fields as gf  # noqa: E402
setUpModule, tearDownModule = hyg.pin_fixture_roster, hyg.unpin_fixture_roster  # main loads the fixture roster's owner
P = {fn: gf.project(doc, 'raw ' + fn) for fn, doc in (('profile', gw.DIRTY_PROFILE), ('professions', gw.DIRTY_PROFESSIONS),
                                                         ('attunement', gw.DIRTY_ATTUNEMENT))}
DEEP = '{"a":' * 5000 + '1' + '}' * 5000


def read(path):
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


def text(path):
    with open(path, encoding='utf-8') as fh:
        return fh.read()


class GuildmateRawFiles(unittest.TestCase):
    def setUp(self):
        self.w = gw.World(self)
        self.m = self.w.m

    def assertProjected(self, folder, names=('profile', 'professions', 'attunement')):
        self.assertEqual(sorted(os.listdir(folder)), sorted(n + '.json' for n in names))
        for n in names:
            self.assertEqual(read(os.path.join(folder, n + '.json')), P[n], n)

    def test_a1_a2_a3_a6_dirty_world_is_projected_owner_untouched_and_idempotent(self):
        w = self.w
        summary = gw.seed_dirty(w, 1)
        keep = {p: v for p, v in gw.snapshot(w.raw(1)).items() if os.path.basename(os.path.dirname(p)) in (gw.OWNER_SLUG,) + gw.RESERVED}
        self.m.cleanup(w.con)
        self.assertProjected(w.raw(1, gw.KNOWN_GM))
        self.assertProjected(w.raw(1, gw.UNKNOWN_GMS[0]), ('attunement',))  # unreadable and non-object files gone
        self.assertEqual({p: v for p, v in gw.snapshot(w.raw(1)).items() if p in keep}, keep)  # A6: OWNER, _guild, _static
        chars = read(summary)['characters']
        self.assertEqual(chars[gw.KNOWN_GM], gf.project(gw.DIRTY_ENTRY, 'report entry'))
        self.assertEqual(chars[gw.UNKNOWN_GMS[0]], {'status': 404, 'owner': 'guildmate', 'why': 'not found'})
        self.assertEqual((chars[gw.OWNER_SLUG], len(chars)), (gw.OWNER_ENTRY, 3))
        self.assertEqual(read(summary)['guild'], {'members': []})
        problems, walked = gw.scan_files(w.base, self.m.owner_slugs(w.con))
        self.assertEqual((problems, walked), ([], [f'{w.day(1)}/{gw.KNOWN_GM}', f'{w.day(1)}/{gw.UNKNOWN_GMS[0]}']))
        before = gw.snapshot(w.raw(1))
        self.m.cleanup(w.con)
        self.assertEqual(gw.snapshot(w.raw(1)), before)  # A3: the second cleanup changes nothing

    def test_a4_a11_no_db_folders_cleaned_by_db_run_and_no_stray_sinks(self):
        w = self.w
        gw.seed_dirty(w, 1)
        w.write(w.raw(2, 'Arbrook-Rosandale', 'equipment.json'), {'items': [1]})
        keep = {p: v for p, v in gw.snapshot(w.base).items() if gw.OWNER_SLUG in p.lower() or '_guild' in p or '_static' in p}
        for slug in gw.UNKNOWN_GMS:
            self.assertIsNone(w.run_main(['--no-db', '--date', w.day(0), slug]))
        w.write(w.raw(0, gw.UNKNOWN_GMS[1], 'equipment.json'), {'items': [1]})
        self.assertIsNone(w.run_main(['--date', w.day(0)]))
        for slug in gw.GM_SLUGS:
            self.assertProjected(w.raw(0, slug))
        self.assertEqual({p: v for p, v in gw.snapshot(w.base).items() if p in keep}, keep)
        self.assertEqual(gw.scan_files(w.base, self.m.owner_slugs(w.con))[0], [])
        self.assertEqual(gw.stray_files(w.base), [])
        planted = [w.raw(0, 'stray.json'), w.raw(0, gw.UNKNOWN_GMS[0], 'stray.json'), w.raw(1, '_guild', 'stray.json'),
                   os.path.join(w.base, 'journey', 'summary', 'stray.json'), os.path.join(w.base, 'companion', 'stray.json'),
                   os.path.join(w.base, 'stray.db')]
        for p in planted:
            w.write(p, {'slug': gw.KNOWN_GM})
        self.assertEqual(gw.stray_files(w.base), sorted(os.path.relpath(p, w.base).replace(os.sep, '/') for p in planted))

    def test_a5_write_site_census_and_atomic_writer(self):
        with open(gw.SCRIPT, encoding='utf-8') as fh:
            src = fh.read()
        self.assertEqual(gw.census(src), gw.CENSUS)
        self.assertEqual(src.count('json.dump('), 1)
        for extra in ("\ndef x(f):\n    json.dump({}, f)\n", "\ndef y(p):\n    guarded_fs.open(p, 'w', what='x')\n",
                      "\nopen('p', 'a')\n", "\ndef z(p, m):\n    guarded_fs.open(p, m, what='x').write('')\n"):
            self.assertNotEqual(gw.census(src + extra), gw.CENSUS, extra)
        path = self.w.write(os.path.join(self.w.base, 'out', 'a.json'), 'old')
        with self.assertRaises(TypeError):
            self.m._write_json(path, {'k': {1, 2}}, 'raw output')
        self.assertEqual((os.listdir(os.path.dirname(path)), text(path)), (['a.json'], 'old'))  # temp removed, old kept
        self.m._write_json(path, {'k': [1]}, 'raw output', indent=2, sort_keys=True, newline=True)
        self.assertEqual(text(path), json.dumps({'k': [1]}, indent=2, sort_keys=True) + '\n')
        if os.name != 'nt':
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o644)

    def test_a7_a8_cleanup_removes_links_and_never_follows_them(self):
        require_symlinks(self)
        w = self.w
        owner = w.write(w.raw(1, gw.OWNER_SLUG, 'profile.json'), gw.DIRTY_PROFILE)
        os.makedirs(w.raw(1, gw.KNOWN_GM))
        os.symlink(owner, w.raw(1, gw.KNOWN_GM, 'profile.json'))  # A7
        w.write(w.raw(2, gw.OWNER_SLUG, 'equipment.json'), {'items': [1]})
        os.symlink(w.raw(2, gw.OWNER_SLUG), w.raw(2, gw.KNOWN_GM))  # guildmate folder -> OWNER's folder
        gm = w.raw(1, gw.UNKNOWN_GMS[0])
        w.write(os.path.join(gm, 'sub', 'deep', 'x.json'), {})
        make_fifo(self, os.path.join(gm, 'professions.json'))
        outside = w.write(os.path.join(w.tmp, 'outside', 'att.json'), gw.DIRTY_ATTUNEMENT)
        os.symlink(outside, os.path.join(gm, 'attunement.json'))
        dated = os.path.join(w.tmp, 'outside', 'dated')
        w.write(os.path.join(dated, gw.KNOWN_GM, 'equipment.json'), {})
        os.makedirs(os.path.dirname(w.raw(3)), exist_ok=True)
        os.symlink(dated, w.raw(3))
        summary = w.write(os.path.join(w.tmp, 'outside', 'summary.json'), {'characters': {gw.KNOWN_GM: gw.DIRTY_ENTRY}})
        os.symlink(summary, w.raw(1, 'summary.json'))
        outside_before = gw.snapshot(os.path.join(w.tmp, 'outside'))
        owner_before = gw.snapshot(os.path.dirname(owner)) | gw.snapshot(w.raw(2, gw.OWNER_SLUG))
        with mock.patch.object(self.m, '_entries', wraps=self.m._entries) as spy:
            self.m.strip_guildmate_raw(w.con)
        self.assertEqual([c.args[0] for c in spy.call_args_list].count(w.raw(3)), 1)  # listed once, then left alone
        self.assertEqual(gw.snapshot(os.path.join(w.tmp, 'outside')), outside_before)
        self.assertEqual(gw.snapshot(os.path.dirname(owner)) | gw.snapshot(w.raw(2, gw.OWNER_SLUG)), owner_before)
        self.assertEqual(os.listdir(w.raw(1, gw.KNOWN_GM)), [])
        self.assertEqual(os.listdir(gm), [])  # sub-folder, FIFO and link removed
        self.assertFalse(os.path.lexists(w.raw(2, gw.KNOWN_GM)))
        self.assertTrue(os.path.islink(w.raw(3)) and os.path.islink(w.raw(1, 'summary.json')))

    def test_a8_hard_link_gets_a_new_file_and_owner_keeps_content(self):
        w = self.w
        owner = w.write(w.raw(1, gw.OWNER_SLUG, 'profile.json'), gw.DIRTY_PROFILE)
        os.makedirs(w.raw(1, gw.KNOWN_GM))
        try:
            os.link(owner, w.raw(1, gw.KNOWN_GM, 'profile.json'))
        except OSError:
            self.skipTest('hard links not available here')
        self.m.strip_guildmate_raw(w.con)
        self.assertEqual((read(owner), os.stat(owner).st_nlink), (gw.DIRTY_PROFILE, 1))
        self.assertEqual(read(w.raw(1, gw.KNOWN_GM, 'profile.json')), P['profile'])

    def test_a8_pull_time_links_are_replaced_by_regular_files(self):
        require_symlinks(self)
        w, out = self.w, self.w.raw(0)
        targets = [w.write(os.path.join(w.tmp, 'outside', n), 'target') for n in ('char/keep.txt', 'f.json', 's.json', 'j.json', 'i.json')]
        os.makedirs(os.path.join(out, 'x-y'))
        links = [os.path.join(out, gw.OWNER_SLUG), os.path.join(out, 'x-y', 'professions.json'), os.path.join(out, 'summary.json'),
                 os.path.join(w.base, 'journey', 'summary', gw.OWNER_SLUG + '.json'), os.path.join(w.base, 'journey', 'summary', 'index.json')]
        os.makedirs(os.path.dirname(links[3]))
        for target, link in zip([os.path.dirname(targets[0])] + targets[1:], links):
            os.symlink(target, link)
        self.m.save(out, gw.OWNER_SLUG, 'profile', {'id': 7})
        self.m.save(out, 'x-y', 'professions', {'k': [1]})
        self.assertEqual(text(links[1]), json.dumps({'k': [1]}, indent=1))
        self.assertIsNone(w.run_main(['--no-db', '--date', w.day(0), gw.OWNER_SLUG]))
        self.m.upsert_journey_summaries(w.con)
        self.m.write_journey_files(w.con)
        self.assertEqual(text(links[4]), json.dumps(read(links[4]), indent=2, sort_keys=True) + '\n')
        for link in links:
            self.assertFalse(os.path.islink(link), link)
        self.assertTrue(os.path.isfile(os.path.join(links[0], 'profile.json')))
        self.assertEqual([text(t) for t in targets], ['target'] * 5)

    def test_a9_credential_links_are_refused_and_change_nothing(self):
        require_symlinks(self)
        w = self.w
        codex = w.write(os.path.join(w.tmp, '.codex', 'x.json'), gw.DIRTY_PROFILE)
        w.write(w.raw(0, gw.UNKNOWN_GMS[0], 'equipment.json'), {})
        os.makedirs(os.path.join(w.base, 'journey', 'summary'))
        self.m.upsert_journey_summaries(w.con)
        w.con.commit()
        cases = [(w.raw(0, gw.KNOWN_GM), os.path.dirname(codex), self.m.strip_guildmate_raw),
                 (w.raw(0, gw.KNOWN_GM, 'profile.json'), codex, self.m.strip_guildmate_raw),
                 (w.raw(0, 'summary.json'), codex, self.m.strip_guildmate_raw),
                 (os.path.join(w.base, 'journey', 'summary', gw.OWNER_SLUG + '.json'), codex, self.m.write_journey_files)]
        for link, target, fn in cases:
            with self.subTest(link=os.path.relpath(link, w.base)):
                os.makedirs(os.path.dirname(link), exist_ok=True)
                os.symlink(target, link)
                before = gw.snapshot(w.tmp)
                with self.assertRaises(guarded_fs.CredentialPathDenied):
                    fn(w.con)
                self.assertEqual(gw.snapshot(w.tmp), before)
                os.remove(link)
        os.rmdir(w.raw(0, gw.KNOWN_GM))
        os.symlink(os.path.dirname(codex), w.raw(0, gw.KNOWN_GM))
        before = gw.snapshot(w.tmp)
        self.assertEqual(w.run_main(['--date', w.day(0)]), 2)
        self.assertEqual({p: v for p, v in gw.snapshot(w.tmp).items() if '.codex' in p or gw.KNOWN_GM in p},
                         {p: v for p, v in before.items() if '.codex' in p or gw.KNOWN_GM in p})

    def test_a10_unknown_slug_folder_is_cleaned_with_or_without_a_summary(self):
        w = self.w
        variants = {1: {gw.UNKNOWN_GMS[0]: gw.DIRTY_ENTRY}, 2: None, 3: {gw.UNKNOWN_GMS[1]: gw.DIRTY_ENTRY}}  # entry, none, other
        for back, chars in variants.items():
            for fn, doc in (('profile', gw.DIRTY_PROFILE), ('professions', gw.DIRTY_PROFESSIONS),
                            ('attunement', gw.DIRTY_ATTUNEMENT), ('equipment', {})):
                w.write(w.raw(back, gw.UNKNOWN_GMS[0], fn + '.json'), doc)
            if chars is not None:
                w.write(w.raw(back, 'summary.json'), {'characters': chars})
        self.m.cleanup(w.con)
        for back in variants:
            self.assertProjected(w.raw(back, gw.UNKNOWN_GMS[0]))
        self.assertEqual(gw.scan_files(w.base, self.m.owner_slugs(w.con))[0], [])

    def test_a12_odd_and_very_deep_old_files_never_abort_cleanup(self):
        w = self.w
        odd = [w.write(w.raw(1, 'summary.json'), [1, 2]), w.write(w.raw(2, 'summary.json'), {'characters': [1]})]
        w.write(w.raw(3, gw.KNOWN_GM, 'profile.json'), DEEP)
        deep3 = w.write(w.raw(3, 'summary.json'), '{"characters": {"%s": {"level": 5, "junk": %s}}, "deep": %s}' % (gw.KNOWN_GM, DEEP, DEEP))
        deep4 = w.write(w.raw(4, 'summary.json'), '{"characters": {"%s": {"level": 5, "junk": %s}}}' % (gw.KNOWN_GM, DEEP))
        bad6 = w.write(w.raw(6, 'summary.json'), '{"characters": {"%s": {"level": 5, "junk": 1' % gw.KNOWN_GM)
        deep7 = w.write(w.raw(7, 'summary.json'), '{"characters": {"%s": %s}}' % (gw.KNOWN_GM, '[' * 10 ** 6 + ']' * 10 ** 6))
        self.m.cleanup(w.con)
        self.assertEqual([text(p) for p in odd], ['[1, 2]', '{"characters": [1]}'])
        # Lead ruling (Review 1 High), fail closed: an unparseable or too-deep summary.json is unlinked on every Python
        self.assertFalse(os.path.lexists(bad6))
        self.assertFalse(os.path.lexists(deep7))  # too deep to load on 3.11, 3.12 and 3.13+
        clean = json.dumps({'characters': {gw.KNOWN_GM: {'level': 5}}}, indent=1) + '\n'
        for p in (deep3, deep4):  # 5,000 deep: 3.11 cannot load it, 3.12 cannot write it back -> unlinked; 3.13+ projects it
            self.assertTrue(not os.path.lexists(p) or 'junk' not in text(p))
        self.assertTrue(not os.path.lexists(deep4) or text(deep4) == clean)
        self.assertNotIn('.tmp', ' '.join(os.listdir(w.raw(3))))
        forced = w.write(w.raw(5, 'summary.json'), {'characters': {gw.KNOWN_GM: gw.DIRTY_ENTRY, gw.OWNER_SLUG: gw.OWNER_ENTRY}})
        with mock.patch.object(self.m, '_write_json', side_effect=RecursionError):
            self.m.strip_guildmate_raw(w.con)
        self.assertFalse(os.path.lexists(forced))  # the rewrite failed: no dirty guildmate entry stays on disk
        forced = w.write(w.raw(5, 'summary.json'), {'characters': {gw.KNOWN_GM: gw.DIRTY_ENTRY, gw.OWNER_SLUG: gw.OWNER_ENTRY}})
        with mock.patch.object(self.m.json, 'load', side_effect=RecursionError):  # 3.11 on a 5,000-deep file, on any Python
            self.m.strip_guildmate_raw(w.con)
        self.assertFalse(os.path.lexists(forced))  # the load failed: unlinked, not left dirty
        profile = w.raw(3, gw.KNOWN_GM, 'profile.json')
        self.assertTrue(not os.path.exists(profile) or read(profile) == {})  # 3.11: unparsable, gone; 3.12+: projected
        self.assertEqual(gw.scan_files(w.base, self.m.owner_slugs(w.con))[0], [])


if __name__ == '__main__':
    unittest.main()
