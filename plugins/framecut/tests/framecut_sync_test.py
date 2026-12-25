"""Recordings of one moment are found on one clock by sound, strangers are refused, and a change of camera leaves the words alone."""
import array
import math
import random
import sys
import tempfile
import unittest
import wave
from fractions import Fraction
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from fc_core import FrameCutError, apply_operations, validate  # noqa: E402
from fc_media import ffmpeg, ingest  # noqa: E402
from fc_sync import alike, plan_cameras, spectrum, sync  # noqa: E402
from framecut import project_init  # noqa: E402

RATE = 16000


def talk(seconds, seed):
    """Something with the shape of speech: humming syllables and hisses of uneven length with pauses."""
    dice, out = random.Random(seed), array.array('h')
    while len(out) < seconds * RATE:
        length, pitch, hiss, loud = dice.randint(1200, 4500), dice.uniform(90, 220), dice.random() < .3, dice.uniform(3000, 9000)
        for i in range(length):
            shape = math.sin(math.pi * i / length)
            out.append(round(loud * shape * (dice.uniform(-.6, .6) if hiss else sum(math.sin(2 * math.pi * pitch * k * i / RATE) / k for k in (1, 2, 3, 5)) / 2 + dice.uniform(-.05, .05))))
        out.extend([0] * dice.randint(300, 6000))
    return out[:round(seconds * RATE)]


def save(path, samples):
    with wave.open(str(path), 'wb') as file:
        file.setnchannels(1), file.setsampwidth(2), file.setframerate(RATE)
        file.writeframes(samples.tobytes())


class Sync(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = root = Path(cls.temp.name).resolve()
        cls.project = project_init(root / 'project.json', 'sync')
        spoken = talk(24, 1)
        save(root / 'a.wav', spoken)
        # The second camera starts 3.2 s later, far away: quieter, dull, with an echo.
        save(root / 'b.wav', spoken[round(3.2 * RATE):])
        save(root / 'rec.wav', array.array('h', [0] * round(1.5 * RATE)) + spoken)
        save(root / 'else.wav', talk(20, 2))
        for name, colour, extra in (('a', 'gray', []), ('b', 'olive', ['-af', 'lowpass=2200,aecho=0.8:0.6:25:0.4,volume=0.4'])):
            ffmpeg(['-f', 'lavfi', '-i', f'color={colour}:s=320x180:r=25', '-i', str(root / f'{name}.wav'), *extra, '-shortest', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'pcm_s16le', str(root / f'{name}.mov')])
        for name, file in (('a', 'a.mov'), ('b', 'b.mov'), ('rec', 'rec.wav'), ('else', 'else.wav')):
            cls.project['assets'][name] = ingest(root, file, name)
        base = cls.project['assets']['a']['probe']
        at = lambda s: base['start_pts'] + round(s / Fraction(base['time_base']))
        cls.project['sequences'] = [{'id': 'main', 'fps': {'num': 25, 'den': 1}, 'duration': 200, 'clips': [
            {'id': 'c1', 'asset': 'a', 'source_in': at(4), 'start': 0, 'duration': 50}, {'id': 'c2', 'asset': 'a', 'source_in': at(6), 'start': 50, 'duration': 50, 'crop': [0, 0, .5, .5]},
            {'id': 'c3', 'asset': 'a', 'source_in': at(12), 'start': 100, 'duration': 100}]}]
        cls.project['deliverables'] = [{'id': 'wide', 'sequence': 'main', 'width': 320, 'height': 180}]
        validate(cls.project)
        cls.found = sync(cls.project, 'a', ['b', 'rec', 'else'], root)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_drift_warning_is_relative_to_the_picture_and_the_continuous_voice(self):
        seq = self.project['sequences'][0]
        clips = [{'id': f'c{i}', 'asset': 'a', 'source_in': round(i * 200 / Fraction(self.project['assets']['a']['probe']['time_base'])),
                  'start': i * 5000, 'duration': 5000} for i in range(3)]
        assets = {k: {**a, 'probe': {**a['probe'], 'duration': 610}} for k, a in self.project['assets'].items()}
        p = {**self.project, 'sequences': [{**seq, 'duration': 15000, 'clips': clips}], 'assets': assets}
        for drift, expected in ((.0002, '+120.0'), (-.0002, '-120.0'), (0, None)):
            rec = {'found': True, 'offset': 0, 'drift': drift}
            found = {**self.found, 'recordings': {'rec': rec, 'b': rec}}
            plan = plan_cameras(p, 'main', found, {}, 'rec')
            self.assertEqual(len(plan['voice']), 1)
            self.assertEqual(len(plan['warnings']), 2 if drift else 0)
            if drift:
                self.assertIn(expected + ' ms at the end', plan['warnings'][-1])
            # Matching picture and sound clocks have no relative drift on a single take.
            single = {**p, 'sequences': [{**seq, 'clips': [{**clips[0], 'duration': 15000}], 'duration': 15000}]}
            self.assertEqual(plan_cameras(single, 'main', found, {'c0': 'b'}, 'rec')['warnings'], [])

    def test_the_transform_comes_back_and_a_delay_is_found(self):
        dice = random.Random(3)
        values = [dice.random() for _ in range(64)]
        self.assertTrue(all(abs(a - b.real / 64) < 1e-9 for a, b in zip(values, spectrum(spectrum(values), True))))
        fit = alike(values, [0.0] * 5 + values)
        self.assertEqual(max(range(len(fit)), key=fit.__getitem__), 5)

    def test_offsets_are_found_and_a_stranger_is_refused(self):
        r = self.found['recordings']
        self.assertTrue(r['b']['found'] and r['rec']['found'], r)
        self.assertAlmostEqual(r['b']['offset'], -3.2, delta=.005)
        self.assertAlmostEqual(r['rec']['offset'], 1.5, delta=.002)
        self.assertFalse(r['else']['found'])

    def test_another_camera_shows_the_same_moment_and_the_voice_runs_through(self):
        plan = plan_cameras(self.project, 'main', self.found, {'c2': 'b'}, 'rec')
        after, _ = apply_operations(self.project, plan['operations'])
        seq = after['sequences'][0]
        self.assertEqual([c['asset'] for c in seq['clips']], ['a', 'b', 'a'])
        self.assertAlmostEqual(plan['changed'][0]['source_seconds'], 2.8, delta=.01)
        self.assertTrue(all(c['mute'] for c in seq['clips']))
        self.assertNotIn('crop', seq['clips'][1])
        self.assertEqual([(e['anchor']['clip'], e['duration'], e['asset']) for e in seq['audio']], [('c1', 100, 'rec'), ('c3', 100, 'rec')])
        self.assertIn('crop belonged', ' '.join(plan['warnings']))

    def test_a_camera_that_was_not_running_or_not_in_sync_stops(self):
        early = {**self.project, 'sequences': [{**self.project['sequences'][0], 'clips': [{**self.project['sequences'][0]['clips'][0], 'source_in': self.project['assets']['a']['probe']['start_pts']}], 'duration': 50}]}
        with self.assertRaisesRegex(FrameCutError, 'not recording'):
            plan_cameras(early, 'main', self.found, {'c1': 'b'})
        with self.assertRaisesRegex(FrameCutError, 'not in sync'):
            plan_cameras(self.project, 'main', self.found, {}, 'else')


if __name__ == '__main__':
    unittest.main()
