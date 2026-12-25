"""The bare-invocation welcome in SKILL.md is a byte-exact copy of the English asset."""
import re
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / 'skills' / 'framecut'


class EditingGuidance(unittest.TestCase):
    def test_conform_and_edit_advice_agree_with_the_camera_and_trim_tools(self):
        skill = (SKILL / 'SKILL.md').read_text(encoding='utf-8')
        manual = (SKILL / 'assets/framecut/README.md').read_text(encoding='utf-8')
        craft = (SKILL / 'references/editor-craft.md').read_text(encoding='utf-8')
        self.assertNotIn('refuses HLG and PQ', skill)
        self.assertNotIn('HDR is explicitly rejected', manual)
        self.assertIn('tagged HLG and PQ', skill)
        self.assertNotIn('does not pick the speaker', craft)
        self.assertIn('--by-speaker', craft)
        roll = next(line for line in craft.splitlines() if line.startswith('| Roll, slip, slide'))
        self.assertIn('replace_clip', roll)
        self.assertNotIn('two `trim_clip`', roll)


class WelcomeTest(unittest.TestCase):
    def test_embedded_welcome_matches_asset(self):
        text = (SKILL / 'SKILL.md').read_text(encoding='utf-8')
        found = re.findall(r'<!-- welcome:start -->\n(.*?)\n<!-- welcome:end -->', text, re.S)
        self.assertEqual(len(found), 1)
        asset = (SKILL / 'assets' / 'startup-welcome.en.md').read_text(encoding='utf-8')
        self.assertEqual(found[0] + '\n', asset)

    def test_welcome_shape(self):
        asset = (SKILL / 'assets' / 'startup-welcome.en.md').read_text(encoding='utf-8')
        self.assertTrue(asset.startswith('I am '))
        self.assertGreaterEqual(len(re.findall(r'^- ', asset, re.M)), 3)
        self.assertGreaterEqual(len(re.findall(r'^\d\. "', asset, re.M)), 3)
        self.assertNotIn('Creative Studio', asset)

    def test_rule_points_to_welcome(self):
        text = (SKILL / 'SKILL.md').read_text(encoding='utf-8')
        for phrase in ('## Welcome', 'A bare invocation is', 'copy it exactly', 'numbered example', 'translate all of it',
                       '](assets/startup-welcome.en.md)'):
            self.assertIn(phrase, text)


if __name__ == '__main__':
    unittest.main()
