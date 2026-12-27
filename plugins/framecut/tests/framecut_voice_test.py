"""A cleaned voice: less room, even lines, every sample at its place, and played under each cut of its recording."""
import importlib.util
import json
import subprocess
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
from fc_render import Cache, soundtrack  # noqa: E402
from framecut import project_init  # noqa: E402

NUMPY = importlib.util.find_spec('numpy') is not None
MODEL = NUMPY and importlib.util.find_spec('onnxruntime') is not None
RATE = 48000
if NUMPY:
    import numpy as np
    import voice_clean


def talk(seconds, loud=.2, pitch=120, seed=1):
    """Something with the build of a voice: pulses through four resonances, in syllables with short gaps."""
    n = int(seconds * RATE)
    t = np.arange(n) / RATE
    rng = np.random.default_rng(seed)
    wobble = pitch * (1 + .08 * np.sin(2 * np.pi * .7 * t) + .03 * np.sin(2 * np.pi * 2.3 * t))
    phase = np.cumsum(wobble) / RATE
    pulses = np.diff(np.floor(phase), prepend=0.0)
    spectrum, f = np.fft.rfft(pulses), np.fft.rfftfreq(n, 1 / RATE)
    shape = sum(g / (1 + ((f - c) / w) ** 2) for c, w, g in ((550, 90, 1), (1500, 130, .5), (2500, 180, .3), (3500, 250, .15)))
    sound = np.fft.irfft(spectrum * shape, n)
    syllables = np.interp(t, np.arange(0, seconds + .1, .1), rng.uniform(.25, 1, len(np.arange(0, seconds + .1, .1))))
    sound *= syllables * np.minimum(1, np.minimum(t, seconds - t) / .02).clip(0)
    return (sound / np.sqrt(np.mean(sound ** 2)) * loud).astype(np.float32)


def lines(*louds, gap=.8, pitch=120):
    quiet = np.zeros(int(gap * RATE), np.float32)
    return np.concatenate([quiet, *(x for n, l in enumerate(louds) for x in (talk(3, l, pitch, n), quiet))])


def save(path, *channels):
    data = (np.stack(channels, 1).clip(-1, 1) * 32767).astype('<i2')
    with wave.open(str(path), 'wb') as f:
        f.setnchannels(len(channels)); f.setsampwidth(2); f.setframerate(RATE)
        f.writeframes(data.tobytes())


def load(path):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-ac', '1', '-ar', str(RATE), '-f', 'f32le', '-'], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32)


def level(x):
    return 10 * np.log10(np.mean(np.asarray(x, dtype=float) ** 2) + 1e-14)


def shift(a, b):
    """How many samples `b` comes after `a`."""
    size = 1 << (len(a) + len(b)).bit_length()
    found = np.fft.irfft(np.fft.rfft(a, size).conj() * np.fft.rfft(b, size), size)
    at = int(np.argmax(np.abs(found)))
    return at if at < size // 2 else at - size


@unittest.skipUnless(NUMPY, 'needs numpy')
class VoiceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def project(self, name):
        project = project_init(self.root / f'p{len(list(self.root.iterdir()))}.json', 'voice')
        project['assets']['cam'] = ingest(self.root, name, 'cam')
        return project

    def clean(self, project, **settings):
        from fc_voice import clean_voice
        return clean_voice(project, 'cam', self.root, self.root / 'media/cam-voice.wav', **{'strength': 0, **settings})

    def test_follow_the_skill_from_ingest_to_a_voice_sample(self):
        import shlex
        skill = RUNTIME.parents[1]
        commands = (skill / 'SKILL.md').read_text(encoding='utf-8').split('`')
        commands += (skill / 'references/run-the-edit.md').read_text(encoding='utf-8').split('`')

        def run(name, revision=None):
            argv = next(shlex.split(s) for s in commands if s.startswith(f'python3 assets/framecut/framecut.py {name} '))
            if revision is not None:
                argv[argv.index('N')] = str(revision)
            done = subprocess.run([sys.executable, str(skill / argv[1]), *argv[2:]], cwd=self.root, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            return json.loads(done.stdout)

        run('init')
        job = self.root / 'job'
        save(job / 'pair.wav', lines(.15, .024, .15, .024, gap=.06))
        (job / 'inputs.json').write_text(json.dumps([{'asset': 'camera', 'media': 'pair.wav'}]))
        run('ingest', run('validate')['revision'])
        self.assertEqual(run('analyze'), run('analyze'))
        sample = run('clean-voice')
        self.assertTrue((job / 'checks/compare.wav').is_file())
        self.assertEqual(len(sample['level_changes_seconds']), 3)
        self.assertNotIn('voice', json.loads((job / 'project.json').read_text())['assets']['camera'])
        run('apply', run('validate')['revision'])
        self.assertEqual(json.loads((job / 'project.json').read_text())['assets']['camera']['voice'], sample['voice'])

    def test_a_quiet_line_comes_up_and_a_loud_one_down(self):
        source = lines(.03, .12, .12, .3)
        save(self.root / 'a.wav', source)
        result = self.clean(self.project('a.wav'), tone=False)
        self.assertEqual(result['lines'], 4)
        self.assertGreater(result['before']['lines_apart_db'], 12)
        self.assertLess(result['after']['lines_apart_db'], result['before']['lines_apart_db'] - 7)
        done = load(self.root / 'media/cam-voice.wav')
        self.assertEqual(len(done), len(source))
        self.assertEqual(shift(source, done), 0)
        self.assertAlmostEqual(result['after']['voice_db'], -20, delta=1)
        self.assertLessEqual(np.abs(done).max(), 10 ** (-1.9 / 20))

    def test_no_level_leaves_the_difference(self):
        save(self.root / 'a.wav', lines(.04, .16, .16))
        result = self.clean(self.project('a.wav'), tone=False, level=0)
        self.assertEqual(result['level_moves_db'], [0, 0])
        self.assertAlmostEqual(result['after']['lines_apart_db'], result['before']['lines_apart_db'], delta=1)

    def test_subtract_known_music_without_shifting_the_interview(self):
        speaker = lines(.06, .05, .07, .04)
        at = 3 * RATE + 817
        song = talk(6, .08, 227, 7) + np.random.default_rng(3).normal(0, .015, 6 * RATE)
        source = speaker.copy()
        source[at:at + len(song)] -= .7 * song
        save(self.root / 'a.wav', source)
        save(self.root / 'music.wav', song, song)
        project = self.project('a.wav')
        project['assets']['music'] = ingest(self.root, 'music.wav', 'music')
        result = self.clean(project, backing='music', backing_at=3.2, level=0, tone=False, sample=self.root / 'sample.wav')
        match = result['backing']
        self.assertEqual(match['offset_samples'], at)
        self.assertAlmostEqual(match['gain'], -.7, delta=.03)
        self.assertEqual(match['source_hash'], project['assets']['music']['sha256'])
        done = load(self.root / result['voice']['path'])
        self.assertEqual(len(done), len(source))
        self.assertEqual(shift(speaker, done), 0)
        self.assertTrue((self.root / 'sample.wav').is_file())
        self.assertGreater(float(done @ speaker) / np.linalg.norm(done) / np.linalg.norm(speaker), .98)
        self.assertLess(abs(float(done[at:at + len(song)] @ song)) / (song @ song), .03)

    def test_backing_already_playing_and_an_uncertain_section(self):
        speaker = talk(16, .05)
        music = np.random.default_rng(12).normal(0, .06, 16 * RATE + 13261).astype('f')
        source = speaker + music[13261:]
        source[2 * RATE:2 * RATE + RATE // 2] = 0
        out = np.empty_like(source)
        match = voice_clean.remove_backing(source, music, out, 0)
        self.assertEqual(match['offset_samples'], -13261)
        np.testing.assert_array_equal(out[2 * RATE:2 * RATE + RATE // 2], 0)
        self.assertLess(level(out[3 * RATE:-RATE] - speaker[3 * RATE:-RATE]), -60)

    def test_wrong_music_drift_and_a_copy_of_the_interview_are_refused(self):
        voice = talk(6, .05)
        song = np.random.default_rng(19).normal(0, .06, len(voice)).astype('f')
        source = voice + song
        wrong_mix = .4 * song + np.roll(song, 3403)
        for bad in (np.zeros_like(song), np.sin(np.arange(len(song)) * .1), wrong_mix, song[:RATE],
                    source * .8, np.interp(np.arange(len(song)) * 1.0001, np.arange(len(song)), song)):
            with self.assertRaises(ValueError):
                voice_clean.remove_backing(source, bad, np.empty_like(source), 0)
        save(self.root / 'a.wav', source)
        save(self.root / 'other.wav', wrong_mix)
        project = self.project('a.wav')
        project['assets']['song'] = ingest(self.root, 'other.wav', 'song')
        for key in ('cam', 'unknown', 'song'):
            with self.assertRaises(FrameCutError):
                self.clean(project, backing=key)
        self.assertFalse((self.root / 'media/cam-voice.wav').exists())
        save(self.root / 'other.wav', song)
        with self.assertRaisesRegex(FrameCutError, 'Backing changed'):
            self.clean(project, backing='song')

    def test_alternating_voices_inside_one_line(self):
        source = lines(.15, .024, .15, .024, gap=.06)
        save(self.root / 'a.wav', source)
        result = self.clean(self.project('a.wav'), tone=False)
        done = load(self.root / 'media/cam-voice.wav')
        self.assertEqual(result['lines'], 1)
        def turns(x):
            return [level(x[round((i * 3.06 + .06) * RATE):round((i + 1) * 3.06 * RATE)]) for i in range(4)]
        self.assertGreater(np.ptp(turns(source)), 15)
        self.assertLess(np.ptp(turns(done)), 5)
        self.assertEqual(len(done), len(source))
        self.assertEqual(shift(source, done), 0)
        self.assertEqual(result['level_moves_db'], [-6, 6])
        self.assertEqual(len(result['level_changes_seconds']), 3)

    def test_no_pause_is_required_and_no_gain_jump_is_instant(self):
        source = lines(.15, .024, .15, gap=0)
        energy = voice_clean.energies(source)
        speech, spans = voice_clean.lines_of(energy)
        moves, _, _ = voice_clean.ride(energy, speech, spans, 6)
        self.assertGreater(moves[450] - moves[150], 10)
        self.assertGreater(moves[450] - moves[750], 10)
        self.assertLessEqual(np.abs(np.diff(moves)).max(), 2.01)
        self.assertFalse(np.any(voice_clean.ride(energy, speech, spans, 0)[0]))

    def test_no_new_level_for_an_accent_or_steady_room(self):
        accent = lines(.1, .1, .1, gap=.06)
        accent[3 * RATE:round(3.14 * RATE)] *= 9
        room = lines(.1, .1, gap=0)
        room[3 * RATE:] = .01
        for sample in (accent, room):
            energy = voice_clean.energies(sample)
            speech, spans = voice_clean.lines_of(energy)
            self.assertEqual(voice_clean.level_sections(energy, speech, spans), spans)

    def test_boom_is_lowered_and_a_missing_bottom_is_not_invented(self):
        usual = np.array(voice_clean.USUAL)
        boomy = usual.copy()
        boomy[2:5] += 14
        fix = voice_clean.correction(boomy)
        self.assertLess(fix[3], -2)
        self.assertGreaterEqual(fix[3], -5)
        thin = usual.copy()
        thin[:3] -= 15
        self.assertTrue((voice_clean.correction(thin)[:3] <= 0).all())
        self.assertTrue((voice_clean.correction(usual) == 0).all())
        cut = usual.copy()
        cut[-4:] -= 45                                  # a telephone: nothing up there but hiss
        self.assertTrue((voice_clean.correction(cut)[-3:] == 0).all())

    def test_a_sharp_s_is_softened_and_the_words_are_not(self):
        sound = lines(.1, .1)
        rng = np.random.default_rng(3)
        hiss = np.fft.rfft(rng.normal(size=RATE // 8))
        f = np.fft.rfftfreq(RATE // 8, 1 / RATE)
        hiss[(f < 6000) | (f > 9000)] = 0
        hiss = np.fft.irfft(hiss, RATE // 8)
        at = int(2.0 * RATE)
        sound[at:at + len(hiss)] += (hiss / np.sqrt(np.mean(hiss ** 2)) * .2).astype(np.float32)
        save(self.root / 'a.wav', sound)
        result = self.clean(self.project('a.wav'), level=0)
        self.assertGreaterEqual(result['s_softened'], 1)
        done = load(self.root / 'media/cam-voice.wav')
        s, word = slice(at + 1000, at + len(hiss) - 1000), slice(int(2.5 * RATE), int(3.3 * RATE))
        self.assertLess((level(done[s]) - level(sound[s])) - (level(done[word]) - level(sound[word])), -2)

    def test_the_side_with_the_voice_is_found(self):
        voice = lines(.15, .15)
        noise = np.random.default_rng(5).normal(size=len(voice)).astype(np.float32) * .002
        save(self.root / 'a.wav', noise, voice)
        result = self.clean(self.project('a.wav'), tone=False)
        self.assertEqual(result['channel'], 'right')
        self.assertIn('one_side', [w['code'] for w in result['warnings']])

    def test_two_people_on_two_sides_both_stay(self):
        a, b = talk(4, .15, 110, 1), talk(4, .15, 190, 2)
        gap = np.zeros(len(a), np.float32)
        save(self.root / 'a.wav', np.concatenate([a, gap]), np.concatenate([gap, b]))
        self.assertEqual(self.clean(self.project('a.wav'), tone=False)['channel'], 'mix')

    def test_identical_dialogue_survives_music_on_both_channels(self):
        speaker = lines(.05, .06, .05)
        bed = np.random.default_rng(42).normal(0, .06, len(speaker))
        save(self.root / 'dub.wav', speaker + .4 * bed, speaker + bed)
        result = self.clean(self.project('dub.wav'), channel='center', tone=False, level=0)
        self.assertEqual(result['channel'], 'center')
        self.assertIn('center', [w['code'] for w in result['warnings']])
        self.assertAlmostEqual(result['center']['gain'], -1.4 / .6, delta=.03)
        done = load(self.root / result['voice']['path'])
        self.assertEqual(len(done), len(speaker))
        self.assertEqual(shift(speaker, done), 0)
        self.assertGreater(float(done @ speaker) / np.linalg.norm(done) / np.linalg.norm(speaker), .98)

    def test_center_refuses_mono_small_differences_and_separate_speakers(self):
        voice = lines(.05, .06)
        other = np.random.default_rng(12).normal(0, .05, len(voice))
        gap = np.zeros(len(voice))
        for channels in ((voice,), (voice, voice), (voice + other, voice + .9 * other),
                         (np.r_[voice, gap], np.r_[gap, voice])):
            save(self.root / 'test.wav', *channels)
            with self.assertRaises(FrameCutError):
                self.clean(self.project('test.wav'), channel='center')
        self.assertFalse((self.root / 'media/cam-voice.wav').exists())

    def test_sides_that_cancel_are_not_added(self):
        voice = lines(.15, .15)
        save(self.root / 'a.wav', voice, -voice)
        result = self.clean(self.project('a.wav'), tone=False)
        self.assertEqual(result['channel'], 'left')
        self.assertGreater(level(load(self.root / 'media/cam-voice.wav')), -30)

    def test_a_recording_without_a_voice_is_left_alone(self):
        save(self.root / 'a.wav', (np.random.default_rng(1).normal(size=RATE * 6) * .01).astype(np.float32))
        result = self.clean(self.project('a.wav'))
        self.assertIsNone(result['voice'])
        self.assertEqual(result['operations'], [])
        self.assertFalse((self.root / 'media/cam-voice.wav').exists())
        self.assertEqual(result['warnings'][0]['code'], 'no_speech')

    @unittest.skipUnless(MODEL, 'needs onnxruntime')
    def test_the_room_goes_down_and_every_sample_stays_in_place(self):
        voice = lines(.15, .15, .15)
        noise = np.random.default_rng(9).normal(size=len(voice)).astype(np.float32) * .012
        save(self.root / 'a.wav', voice + noise)
        result = self.clean(self.project('a.wav'), strength=18, sample=self.root / 'checks/voice.wav')
        under = lambda p: p['voice_db'] - p['room_db']
        self.assertGreater(under(result['after']), under(result['before']) + 10)
        self.assertLess(under(result['after']), under(result['before']) + 24)              # some of the room is left
        self.assertLess(abs(result['taken_from_speech_db']), 3)
        done = load(self.root / 'media/cam-voice.wav')
        self.assertEqual(len(done), len(voice))
        self.assertLessEqual(abs(shift(voice, done)), 24)
        self.assertAlmostEqual(len(load(self.root / 'checks/voice.wav')) / RATE, 21, delta=.6)

    @unittest.skipUnless(MODEL, 'needs onnxruntime')
    def test_a_loud_place_is_named(self):
        voice = lines(.15, .15)
        save(self.root / 'a.wav', voice + np.random.default_rng(9).normal(size=len(voice)).astype(np.float32) * .05)
        self.assertIn('loud_room', [w['code'] for w in self.clean(self.project('a.wav'), strength=18)['warnings']])

    @unittest.skipUnless(MODEL, 'needs onnxruntime')
    def test_a_long_recording_has_no_seams(self):
        sound = np.tile(lines(.15, .1), 24)[:RATE * 130]
        noisy = sound + np.random.default_rng(9).normal(size=len(sound)).astype(np.float32) * .01
        one = np.zeros_like(noisy)
        voice_clean.quieten(noisy, one, 18, 4)
        seam = (12000 - 1 - voice_clean.LATE) * voice_clean.HOP
        jumps = np.abs(np.diff(one[seam - 4800:seam + 4800]))
        self.assertLessEqual(jumps[4799], np.percentile(jumps, 99.9))

    def cut(self, project, **clip):
        project['sequences'] = [{'id': 'main', 'fps': {'num': 25, 'den': 1}, 'duration': 50, 'clips': [{'id': 'c1', 'asset': 'cam', 'start': 0, 'duration': 50, 'source_in': 0, **clip}]}]
        project['deliverables'] = [{'id': 'wide', 'sequence': 'main', 'width': 320, 'height': 180}]
        return project

    def mix(self, project):
        cache = Cache(self.root, project['id'], {}, 120)
        return load(soundtrack(self.root, project, project['sequences'][0], project['deliverables'][0], cache))

    def film(self, late):
        """A picture whose sound starts `late` seconds after it."""
        name = f'cam{late}.mov'
        save(self.root / 'v.wav', lines(.15, .15))
        ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=25:d=7', '-itsoffset', str(late), '-i', str(self.root / 'v.wav'), '-map', '0:v', '-map', '1:a', '-c:v', 'libx264', '-preset', 'ultrafast', '-c:a', 'pcm_s16le', str(self.root / name), '-y'])
        return self.project(name)

    def test_every_cut_plays_the_clean_voice_in_sync(self):
        for late in (0, .4):
            for speed in ({}, {'speed': {'num': 2, 'den': 1}}, {'speed_curve': [{'frame': 0, 'speed': {'num': 1, 'den': 1}}, {'frame': 50, 'speed': {'num': 2, 'den': 1}}]}):
                with self.subTest(late=late, speed=list(speed)):
                    project = self.film(late)
                    target = self.root / f'media/{late}{len(str(speed))}.wav'
                    from fc_voice import clean_voice
                    result = clean_voice(project, 'cam', self.root, target, strength=0, tone=False)
                    start = project['assets']['cam']['probe']['start_pts'] + round(Fraction(1) / Fraction(project['assets']['cam']['probe']['time_base']))
                    self.cut(project, source_in=start, **speed)
                    plain = self.mix(project)
                    changed, _ = apply_operations(project, result['operations'])
                    validate(changed, self.root, True)
                    heard = self.mix(changed)
                    self.assertEqual(len(plain), len(heard))
                    self.assertLessEqual(abs(shift(plain, heard)), 480 if 'speed' in speed else 24)        # a change of tempo picks its own joins
                    self.assertGreater(abs(level(plain) - level(heard)), 1)
                    back, _ = apply_operations(changed, [{'op': 'set_voice', 'id': 'cam', 'value': None}])
                    self.assertEqual(back['assets'], project['assets'])

    def test_a_changed_voice_file_and_a_wrong_name_are_refused(self):
        project = self.film(0)
        result = self.clean(project, tone=False)
        changed, _ = apply_operations(project, result['operations'])
        (self.root / 'media/cam-voice.wav').write_bytes(b'other')
        with self.assertRaises(FrameCutError):
            validate(changed, self.root, True)
        with self.assertRaises(FrameCutError):
            apply_operations(project, [{'op': 'set_voice', 'id': 'nobody', 'value': None}])

    def test_the_command_writes_the_report_and_the_operation(self):
        project = self.film(0)
        (self.root / 'project.json').write_text(json.dumps(project))
        done = subprocess.run([sys.executable, str(RUNTIME / 'framecut.py'), 'clean-voice', str(self.root / 'project.json'), '--asset', 'cam', '--voice', 'media/cam-voice.wav', '--strength', '0',
                               '--out', 'voice.json', '--ops-out', 'voice-ops.json'], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(json.loads((self.root / 'voice-ops.json').read_text())[0]['op'], 'set_voice')
        self.assertIn('after', json.loads((self.root / 'voice.json').read_text()))


if __name__ == '__main__':
    unittest.main()
