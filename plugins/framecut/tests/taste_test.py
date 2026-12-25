"""Taste memory: Studio's tool unchanged, and the skill text that makes it run before the first direction."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / 'skills/framecut'
TOOL = SKILL / 'assets/taste/taste.py'
# Creative Studio owns taste.py. Change it there first, then copy it here and update this hash.
SHARED = '480df7f01d6cb66d03c30f10786fbf7fc0a778faedb24b16919c74db778c82a8'


class Taste(unittest.TestCase):
    def test_the_tool_is_studios_byte_for_byte(self):
        self.assertEqual(hashlib.sha256(TOOL.read_bytes()).hexdigest(), SHARED)

    def test_nothing_is_kept_before_a_yes_and_a_rejection_comes_back(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'taste.json'
            def run(*args):
                return subprocess.run([sys.executable, '-B', str(TOOL), *args], capture_output=True, text=True, env={**os.environ, 'FRAMECORE_TASTE': str(file)})
            self.assertIn('has not been asked', run('card', '--medium', 'film').stdout)
            run('add', 'rejected', 'zoom on every beat', '--medium', 'film')
            self.assertFalse(file.exists())
            self.assertEqual(run('on', '--user-said', 'yes, remember it').returncode, 0)
            self.assertEqual(run('add', 'rejected', 'zoom on every beat', '--why', 'tiring', '--medium', 'film').returncode, 0)
            self.assertIn('zoom on every beat', run('card', '--medium', 'film').stdout)

    def test_the_skill_gives_the_command_before_the_first_idea(self):
        text = (SKILL / 'SKILL.md').read_text(encoding='utf-8')
        self.assertIn('assets/taste/taste.py card --medium film', text)
        self.assertLess(text.index('First command, before any direction'), text.index('**No idea yet'))

    def test_two_profiles_can_keep_the_same_picture_and_forget_one(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first, second = root / 'one.json', root / 'two.json'
            env = {**os.environ, 'HOME': folder, 'USERPROFILE': folder, 'FRAMECORE_TASTE': str(first)}

            def run(*args, code=0):
                result = subprocess.run([sys.executable, '-B', str(TOOL), *args], capture_output=True,
                                        text=True, cwd=folder, env=env)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                return result.stdout

            source = root / 'still.png'
            source.write_bytes(b'original')
            bar = root / 'bar'
            bar.mkdir()
            neighbour = bar / 't1.png'
            neighbour.write_bytes(b'neighbour')
            copies = []
            for profile in (first, second):
                run('--file', profile, 'on', '--user-said', 'yes')
                run('--file', profile, 'add', 'liked', 'scene', '--bar', '--picture', source)
                note = json.loads(profile.read_text(encoding='utf-8'))['notes'][0]
                copies.append(bar / note['picture'])
            self.assertNotEqual(*copies)
            exported = root / 'out.json'
            run('export', exported)
            text = exported.read_text(encoding='utf-8')
            self.assertNotIn(copies[0].name, text)
            self.assertNotIn('_pictures', json.loads(text))
            self.assertNotIn('picture', json.loads(text)['notes'][0])
            run('forget', code=2)
            run('forget', '--y', code=2)
            self.assertTrue(first.exists() and copies[0].exists())
            run('forget', '--yes')
            self.assertFalse(first.exists())
            self.assertFalse(copies[0].exists())
            self.assertEqual(copies[1].read_bytes(), b'original')
            self.assertIn(str(copies[1]), run('--file', second, 'card'))
            run('--file', second, 'remove', 't1')
            self.assertFalse(copies[1].exists())
            self.assertEqual(neighbour.read_bytes(), b'neighbour')
            self.assertEqual(source.read_bytes(), b'original')


if __name__ == '__main__':
    unittest.main(verbosity=2)
