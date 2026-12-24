"""Taste memory: Studio's tool unchanged, and the skill text that makes it run before the first direction."""
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / 'skills/framecut'
TOOL = SKILL / 'assets/taste/taste.py'
# Creative Studio owns taste.py (its 1.196.0). Change it there first, then copy it here and update this hash.
SHARED = '3d3bcf7667adeffef23042cabcec17781ce384d567ce39a4fe98f349d8e66e4f'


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


if __name__ == '__main__':
    unittest.main(verbosity=2)
