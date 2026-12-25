"""The project passport and the optional team mode: shared tools copied byte for byte, FrameCut's own roles, and the rules in SKILL.md."""
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / 'skills' / 'framecut'
PASSPORT, TEAM = SKILL / 'assets/passport/passport.py', SKILL / 'assets/team/team.py'
# Owned by Creative Studio. A new copy changes the file and this hash in the same release.
OWNED = {PASSPORT: 'ae74baa7b967e3efd95bf1393e9a2e31be1519f09c05133b0321b0210ca5c211',
         TEAM: '7aefd2c84576fdbeaa0b4b0cbcbf62643cd353d6dd67fcb99cb0b1753fa3099a'}


def call(tool, *args, cwd=None):
    done = subprocess.run([sys.executable, str(tool), *args], cwd=cwd, capture_output=True, text=True, timeout=30)
    return done.returncode, done.stdout + done.stderr


class SharedTools(unittest.TestCase):
    def test_copies_are_the_owners_files(self):
        for path, expected in OWNED.items():
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), expected, path.name)

    def test_one_locked_line_survives_whole_list_replacement(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(call(PASSPORT, 'init', '--title', 'Film', cwd=folder)[0], 0)
            self.assertEqual(call(PASSPORT, 'add', 'copy', '{"text":"Approved","locked":true}', cwd=folder)[0], 0)
            path = Path(folder) / 'framecore-passport.json'
            before = path.read_bytes()
            self.assertNotEqual(call(PASSPORT, 'set', 'copy', '[]', cwd=folder)[0], 0)
            self.assertEqual(path.read_bytes(), before)

    def test_example_has_every_field_the_look_card_reads(self):
        doc = json.loads((SKILL / 'assets/passport/example.json').read_text(encoding='utf-8'))
        page = (SKILL / 'references/passport-and-team.md').read_text(encoding='utf-8')
        card = page.split('## From the passport to the look card')[1].split('\n## ')[0]
        for where in re.findall(r'`((?:look|sound)\.[a-z_.]+)`', card):
            node = doc
            for key in where.split('.'):
                self.assertIn(key, node, where)
                node = node[key]

    def test_a_locked_colour_is_found_from_a_subfolder_and_needs_the_users_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            inner = Path(tmp) / 'edit' / 'main'
            inner.mkdir(parents=True)
            self.assertEqual(call(PASSPORT, 'init', '--title', 'T', cwd=tmp)[0], 0)
            for args in (('set', 'look.colors.accent', '#e8a13a'), ('decide', 'orange', '--about', 'look', '--lock', 'look.colors')):
                self.assertEqual(call(PASSPORT, *args, cwd=inner)[0], 0)
            self.assertNotEqual(call(PASSPORT, 'set', 'look.colors.accent', '#ff0000', cwd=inner)[0], 0)
            self.assertEqual(call(PASSPORT, 'set', 'look.colors.accent', '#ff0000', '--user-said', 'make it red', cwd=inner)[0], 0)
            self.assertIn('#ff0000', call(PASSPORT, 'show', cwd=inner)[1])


class Team(unittest.TestCase):
    team = json.loads((SKILL / 'assets/team/roles.json').read_text(encoding='utf-8'))

    def test_every_role_has_a_guide_that_exists(self):
        self.assertEqual(self.team['schema'], 'framecore-team/1')
        ids = [role['id'] for role in self.team['roles']]
        self.assertEqual(len(ids), len(set(ids)))
        for role in self.team['roles']:
            for key in ('id', 'title', 'title_pl', 'department', 'does', 'owner', 'hands_in'):
                self.assertTrue(role.get(key), (role['id'], key))
            if not role['owner'].startswith('plugin:'):
                self.assertTrue((SKILL.parent / role['owner'] / 'SKILL.md').is_file())
            for path in role.get('read', []):
                self.assertTrue((SKILL.parent / path).is_file(), path)

    def test_rooms_name_known_roles_and_stay_small(self):
        ids = {role['id'] for role in self.team['roles']}
        for name, room in self.team['rooms'].items():
            for wave in room['waves']:
                self.assertTrue(set(wave) <= ids, name)
                self.assertLessEqual(len(wave), 5)
            self.assertEqual(call(TEAM, 'plan', name)[0], 0)

    def test_a_brief_carries_real_paths_and_the_cold_viewer_learns_nothing(self):
        code, text = call(TEAM, 'brief', 'colourist', '--task', 'match scene 2', '--out', 'colour.json')
        self.assertEqual(code, 0)
        for line in re.findall(r'^(?:Read first|Then): (.+)$', text, re.M):
            self.assertTrue(Path(line).is_file(), line)
        code, text = call(TEAM, 'brief', 'cold-viewer', '--task', 'watch', '--out', 'v.md', '--passport', 'framecore-passport.json')
        self.assertEqual(code, 0)
        self.assertNotIn('passport', text)


class Rules(unittest.TestCase):
    def test_the_short_rules_stand_in_the_skill_page_itself(self):
        text = (SKILL / 'SKILL.md').read_text(encoding='utf-8')
        for phrase in ('framecore-passport.json', 'up to four folders above', 'One agent is the default', 'only when the user asks for it',
                       'crew card', '](references/passport-and-team.md'):
            self.assertIn(phrase, text)


if __name__ == '__main__':
    unittest.main()
