"""The frame rate of a new film: the same cases run in FrameCut and FrameMotion, on the same script."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = next(p for p in (ROOT / 'skills/framecut/assets/framecut/frame_rate.py',
                          ROOT / 'plugins/framemotion/skills/framemotion/assets/motion-sync/frame_rate.py') if p.is_file())
sys.path.insert(0, str(SCRIPT.parent))
from frame_rate import choose, probe, rate, recorded_rate, shown  # noqa: E402

CASES = [   # what is made, the rate, what the sentence must name
    ({}, '30', 'stand'),
    ({'motion': 'fast'}, '60', 'fast'),
    ({'motion': 'poses'}, '24', 'drawn'),
    ({'motion': 'poses', 'place': 'instagram'}, '30', 'Instagram'),
    ({'family': 25}, '25', '25'),
    ({'family': 25, 'motion': 'poses'}, '25', '25'),
    ({'family': 25, 'motion': 'fast'}, '50', 'fast'),
    ({'family': 25, 'place': 'instagram'}, '50', 'Instagram'),
    ({'footage': [(24, 9)]}, '24', 'own rate'),
    ({'footage': [('24000/1001', 9)]}, '24000/1001', 'own rate'),
    ({'footage': [(25, 9)]}, '25', 'own rate'),
    ({'footage': [(25, 9)], 'motion': 'fast'}, '50', 'exactly twice'),
    ({'footage': [(30, 9)], 'motion': 'fast'}, '60', 'exactly twice'),
    ({'footage': [('30000/1001', 9)], 'motion': 'fast'}, '60000/1001', 'exactly twice'),
    ({'footage': [(24, 9)], 'motion': 'fast'}, '48', 'exactly twice'),
    ({'footage': [(25, 9)], 'place': 'instagram'}, '50', 'Instagram'),
    ({'footage': [('30000/1001', 9)], 'place': 'instagram'}, '30000/1001', 'own rate'),
    ({'footage': [(25, 9)], 'place': 'tiktok'}, '25', 'own rate'),
    ({'footage': [(50, 9)], 'motion': 'fast'}, '50', 'own rate'),
    ({'footage': [(60, 9)]}, '60', 'own rate'),
    ({'footage': [(120, 9)]}, '30', 'one picture in 4'),
    ({'footage': [(120, 9)], 'motion': 'fast'}, '60', 'one picture in 2'),
    ({'footage': [(15, 9)]}, '30', 'exactly twice'),
    ({'footage': [('29.87', 9)]}, '30', 'own rate'),
    ({'footage': [(25, 40), (24, 6), (30, 3)]}, '25', 'own rate'),
    ({'footage': [(24, 3), (30, 2), (24, 3), (30, 5)]}, '30', 'own rate'),
    ({'delivery': 25, 'motion': 'fast'}, '25', 'specification'),
    ({'keep': 25, 'motion': 'fast', 'place': 'instagram'}, '25', 'accepted film'),
    ({'wanted': 60, 'footage': [(25, 9)]}, '60', 'you chose'),
    ({'wanted': '29.97'}, '30000/1001', 'you chose'),
]


class FrameRate(unittest.TestCase):
    def test_a_recording_that_slowed_down_keeps_the_rate_it_was_set_to(self):
        for average, nominal, wanted in ((27, 30, 30), (25, 25, 25), (24, 30, 24), (30, 120, 30), (Fraction(2987, 100), 30, 30)):
            self.assertEqual(recorded_rate(Fraction(average), Fraction(nominal)), wanted, (average, nominal))

    def test_a_60_fps_recording_may_run_at_30(self):
        self.assertEqual([a['fps'] for a in choose(footage=[(60, 10)])['alternatives']], ['30'])
        self.assertEqual(choose(footage=[(50, 10)], place='instagram')['alternatives'], [])

    def test_every_kind_of_film_gets_its_rate_and_a_reason(self):
        for given, fps, word in CASES:
            with self.subTest(given):
                result = choose(**given)
                self.assertEqual(result['fps'], fps)
                self.assertEqual(Fraction(result['num'], result['den']), Fraction(fps))
                self.assertIn(word, result['sentence'])
                self.assertEqual(result['sentence'].count('. ') + 1, 1)
                self.assertNotIn(fps, [a['fps'] for a in result['alternatives']])

    def test_the_automatic_choice_keeps_the_main_recording_even(self):
        for source in (15, 24, '24000/1001', 25, '30000/1001', 30, 48, 50, '60000/1001', 60, 100, 120, 240):
            for motion in ('calm', 'fast'):
                for place in ('web', 'instagram', 'facebook', 'tiktok', 'youtube'):
                    result = choose(motion, [(source, 5)], place)
                    self.assertTrue(result['footage'][0]['even'], (source, motion, place, result['fps']))
                    self.assertEqual(result['warnings'], [], (source, motion, place))
                    self.assertLessEqual(Fraction(result['fps']), 60)

    def test_the_users_choice_wins_and_says_what_it_costs(self):
        result = choose(wanted=60, footage=[(25, 9)])
        self.assertIn('2 or 3 times', result['warnings'][0])
        self.assertIn('50 would be even', result['warnings'][0])
        self.assertIn('at least 30', choose(wanted=25, place='instagram')['warnings'][0])
        self.assertIn('at most 60', choose(wanted=120, place='tiktok')['warnings'][0])
        self.assertIn('separate version', choose(wanted=30, delivery=25)['warnings'][0])
        self.assertIn('station', choose(place='tv')['warnings'][0])

    def test_an_accepted_film_is_never_changed_silently(self):
        with self.assertRaisesRegex(ValueError, 'new version'):
            choose(keep=25, wanted=30)
        self.assertEqual(choose(keep=25, wanted=25)['fps'], '25')
        self.assertEqual(choose(keep=25)['alternatives'], [])

    def test_the_pattern_named_is_the_pattern_on_the_frames(self):
        for source, fps in ((25, 50), (25, 60), (24, 60), (24, 30), (30, 60), (24, 25), (50, 25), (30, 25), (60, 50)):
            pictures = [int(Fraction(k * source, fps)) for k in range(fps * 2)]
            holds = [pictures.count(p) for p in range(source * 2)]
            even = len(set(holds)) == 1 or (0 in holds and len({b - a for a, b in zip(pictures, pictures[1:])}) == 1)
            said = shown(Fraction(source), Fraction(fps))
            self.assertEqual(said['even'], even, (source, fps, said))
        self.assertIn('1 picture a second repeated', shown(Fraction(24), Fraction(25))['text'])
        self.assertTrue(shown(Fraction(30000, 1001), Fraction(60))['even'])

    def test_bad_rates_are_refused(self):
        for bad in (0, -25, 'nan', '30/0', '', True, None, {'num': 30}, 5000, '25;rm'):
            with self.assertRaises(ValueError, msg=repr(bad)):
                rate(bad)
        for text, exact in (('23.976', '24000/1001'), ('23.98', '24000/1001'), (29.97, '30000/1001'), ('59.94', '60000/1001')):
            self.assertEqual(rate(text), Fraction(exact))

    def test_command_line_reads_files_and_flags(self):
        run = lambda *a: subprocess.run([sys.executable, str(SCRIPT), *a], capture_output=True, text=True)
        self.assertEqual(json.loads(run('--footage', '25:40', '--footage', '24:6', '--json').stdout)['fps'], '25')
        self.assertTrue(run().stdout.startswith('30 frames a second: '))
        self.assertEqual(run('--keep', '25', '--wanted', '30').returncode, 2)
        self.assertEqual(run('/no/such/file.mp4').returncode, 2)
        if not shutil.which('ffmpeg'):
            self.skipTest('ffmpeg is not installed')
        with tempfile.TemporaryDirectory() as folder:
            clip, uneven = Path(folder) / 'clip.mp4', Path(folder) / 'uneven.mp4'
            make = ['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=64x64:r=30000/1001:d=2']
            subprocess.run([*make, '-pix_fmt', 'yuv420p', str(clip)], check=True)
            subprocess.run([*make, '-vf', "select='not(between(n,20,26))'", '-fps_mode', 'vfr', '-pix_fmt', 'yuv420p', str(uneven)], check=True)
            self.assertEqual(json.loads(run(str(clip), '--motion', 'fast', '--json').stdout)['fps'], '60000/1001')
            self.assertFalse(probe(clip)[2])
            self.assertTrue(probe(uneven)[2])
            self.assertIn('constant rate', run(str(uneven)).stdout)


if __name__ == '__main__':
    unittest.main()
