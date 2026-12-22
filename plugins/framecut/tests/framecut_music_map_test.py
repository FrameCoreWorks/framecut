"""The music map: beats, bars, tempo changes and sections of a song, and honest doubt where the song gives no evidence."""
import array
import math
import random
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(ENGINE))
from music_map import MusicMapError, music_map  # noqa: E402

RATE = 11025


def hits():
    r, tone = random.Random(1), lambda f, decay, n, gain: [gain * math.sin(2 * math.pi * f * i / RATE) * math.exp(-decay * i / RATE) for i in range(n)]
    noise = lambda decay, n, gain: [gain * r.gauss(0, 1) * math.exp(-decay * i / RATE) for i in range(n)]
    chord = lambda root: [.1 * min(1, i / 600) * math.exp(-1.2 * i / RATE) * sum(math.sin(2 * math.pi * root * q * i / RATE) for q in (1, 1.26, 1.5)) for i in range(9000)]
    return {'kick': tone(58, 16, 2200, .9), 'snare': noise(24, 1800, .4), 'hat': noise(90, 500, .15), 'chords': [chord(f) for f in (220, 196, 262, 175)]}


class MusicMap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sound = hits()

    def song(self, tempo, seconds, meter=4, quiet=(), plain=False, gain=lambda bar: 1.0, start=.4):
        """Beats at tempo(t) BPM: kick on one (and three in 4/4), snare or hat between, off-beat hats, one chord a bar."""
        track, beats, t = array.array('f', [0]) * int(seconds * RATE), [], start
        while t < seconds - .3:
            beats.append(t)
            t += 60 / tempo(t)

        def put(at, sound, level):
            first = int(at * RATE)
            for i, v in enumerate(sound[:max(0, len(track) - first)], first):
                track[i] += v * level
        for k, (at, after) in enumerate(zip(beats, beats[1:] + [t])):
            bar, place = divmod(k, meter)
            level = gain(bar)
            if plain:
                put(at, self.sound['snare'], level)
                continue
            if place == 0:
                put(at, self.sound['chords'][bar % 4], level)
            if bar in quiet:
                continue
            put(at, self.sound['kick' if place in (0, 2) and meter == 4 or place == 0 else 'snare' if meter == 4 else 'hat'], level)
            put((at + after) / 2, self.sound['hat'], level)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'song.wav'
        with wave.open(str(path), 'wb') as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
            peak = max(map(abs, track)) or 1
            w.writeframes(array.array('h', (int(26000 * v / peak) for v in track)).tobytes())
        return music_map(path), beats

    def assert_times(self, found, expected, within=.03, share=.95):
        near = sum(any(abs(f - e) <= within for f in found) for e in expected)
        self.assertGreaterEqual(near / len(expected), share, 'missed')
        self.assertGreaterEqual(sum(any(abs(f - e) <= within for e in expected) for f in found) / max(1, len(found)), share, 'extra')

    def test_steady_song_with_off_beat_hats(self):
        result, beats = self.song(lambda t: 90, 40)
        self.assertEqual(result['tempo']['kind'], 'steady')
        self.assertAlmostEqual(result['tempo']['bpm'], 90, delta=.05)
        self.assert_times(result['beats'], beats)
        self.assertEqual((result['meter']['beats_per_bar'], result['meter']['confidence']), (4, 'clear'))
        self.assert_times([b['start'] for b in result['bars']], beats[::4])

    def test_hits_at_uneven_times_are_not_called_a_clear_pulse(self):
        r = random.Random(4)
        times = [.5]
        while times[-1] < 40:
            times.append(times[-1] + r.uniform(.25, 1.4))
        result, _ = self.song(lambda t: 60 / next((b - a for a, b in zip(times, times[1:]) if b > t), .7), 38)
        self.assertNotEqual(result['pulse'], 'clear')

    def test_a_song_of_equal_triplets_names_the_other_count(self):
        """Hits every 1/6 s with every third and every fourth one louder: 120 and 90 BPM both fit."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        track = array.array('f', [0]) * (40 * RATE)
        for n in range(238):
            for i, v in enumerate(self.sound['snare']):
                track[int((.1 + n / 6) * RATE) + i] += v * (.4 + (n % 3 == 0) + (n % 4 == 0))
        path = Path(folder.name) / 'song.wav'
        with wave.open(str(path), 'wb') as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
            w.writeframes(array.array('h', (int(9000 * v) for v in (max(-3, min(3, v)) for v in track))).tobytes())
        result = music_map(path)
        self.assertTrue([w for w in result['warnings'] if 'also carry a count of' in w], result['tempo'])

    def test_a_picture_without_sound_is_named(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'silent.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=s=64x64:d=1', str(path)], check=True)
        with self.assertRaisesRegex(MusicMapError, 'no sound'):
            music_map(path)

    def test_waltz(self):
        result, beats = self.song(lambda t: 96, 40, meter=3)
        self.assertEqual(result['meter']['beats_per_bar'], 3)
        self.assert_times([b['start'] for b in result['bars']], beats[::3])

    def test_tempo_step_gives_two_segments(self):
        result, beats = self.song(lambda t: 100 if t < 25 else 128, 50)
        self.assertEqual(result['tempo']['kind'], 'steps')
        self.assertEqual([round(s['bpm']) for s in result['tempo']['segments']], [100, 128])
        self.assertAlmostEqual(result['tempo']['segments'][1]['start'], 25, delta=1.5)
        self.assert_times(result['beats'], beats)

    def test_live_tempo_is_followed_and_named(self):
        result, beats = self.song(lambda t: 118 + 6 * math.sin(t / 9), 50)
        self.assertEqual(result['tempo']['kind'], 'varying')
        self.assertNotIn('grid', result['tempo'])
        self.assert_times(result['beats'], beats)

    def test_beats_are_carried_through_a_breakdown(self):
        result, beats = self.song(lambda t: 124, 50, quiet=range(9, 15))
        self.assertEqual(result['tempo']['kind'], 'steady')
        self.assert_times(result['beats'], beats)
        self.assertTrue(any(a['start'] < beats[12 * 4] < a['end'] for a in result['carried']), result['carried'])

    def test_equal_hits_leave_the_bar_uncertain(self):
        result, _ = self.song(lambda t: 110, 30, plain=True)
        self.assertEqual(result['meter']['confidence'], 'uncertain')
        self.assertTrue(any(w.startswith('downbeat_uncertain') for w in result['warnings']))

    def test_steady_tone_has_no_pulse(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'tone.wav'
        with wave.open(str(path), 'wb') as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
            w.writeframes(array.array('h', (int(8000 * math.sin(i * .12)) for i in range(RATE * 12))).tobytes())
        result = music_map(path)
        self.assertEqual((result['pulse'], result['beats'], result['bars']), ('none', [], []))
        self.assertTrue(any(w.startswith('no_pulse') for w in result['warnings']))

    def test_sections_start_on_bars_and_name_their_energy(self):
        result, beats = self.song(lambda t: 120, 64, gain=lambda bar: 1.0 if 8 <= bar < 16 or bar >= 24 else .3)
        starts = [s['start'] for s in result['sections']]
        self.assertEqual(len(starts), 4, result['sections'])
        for found, bar in zip(starts, (0, 8, 16, 24)):
            self.assertAlmostEqual(found, beats[bar * 4], delta=.05)
        self.assertEqual([s['letter'] for s in result['sections']], ['A', 'B', 'A', 'B'])
        self.assertEqual([s['energy'] for s in result['sections']], ['low', 'high', 'low', 'high'])
        self.assertEqual([s['enters'] for s in result['sections']], ['start', 'lift', 'drop_out', 'lift'])

    def test_a_one_bar_ending_does_not_pull_the_last_part_short(self):
        result, beats = self.song(lambda t: 120, 34.6, gain=lambda bar: .3 if bar < 8 or bar >= 16 else 1.0)
        self.assertAlmostEqual(result['sections'][-1]['start'], beats[16 * 4], delta=.05, msg=str(result['sections']))


if __name__ == '__main__':
    unittest.main()
