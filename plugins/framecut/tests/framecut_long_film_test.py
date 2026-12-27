"""A film of any length: long shots, many cuts, many sounds and many overlays are worked on in parts, and the film is the same."""
import json
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent / 'skills/framecut/assets/framecut'
sys.path[:0] = [str(ENGINE), str(HERE)]
import fc_picture  # noqa: E402
import fc_render  # noqa: E402
from fc_media import ffmpeg, ingest, inspect_media  # noqa: E402
from framecut import project_init  # noqa: E402

FPS = Fraction(25)
W, H = 96, 64


def greys(path):
    """The mean brightness of every picture: the source's own brightness counts its frames."""
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-vf', 'scale=1:1:flags=area,format=gray', '-fps_mode', 'passthrough', '-f', 'rawvideo', 'pipe:1'],
                         check=True, capture_output=True).stdout
    return list(raw)


def samples(path):
    from array import array
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 's32le', 'pipe:1'], check=True, capture_output=True).stdout
    return array('i', raw)


class LongFilm(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.root = Path(cls.folder.name).resolve()
        ffmpeg(['-f', 'lavfi', '-i', f"color=black:s={W}x{H}:r=25:d=24,geq=lum='16+mod(N*7\\,200)':cb=128:cr=128",
                '-f', 'lavfi', '-i', "aevalsrc='.3*sin(2*PI*(200+20*t)*t)|.2*sin(2*PI*330*t)':s=48000:d=24",
                '-c:v', 'libx264', '-g', '40', '-bf', '3', '-crf', '8', '-c:a', 'aac', '-b:a', '192k', str(cls.root / 'talk.mp4')], 120)
        ffmpeg(['-f', 'lavfi', '-i', 'color=white:s=16x16:r=25:d=2', '-c:v', 'libx264', str(cls.root / 'white.mp4')], 60)
        cls.project = project_init(cls.root / 'project.json', 'long')
        for name, file in (('talk', 'talk.mp4'), ('white', 'white.mp4')):
            cls.project['assets'][name] = ingest(cls.root, file, name)
        cls.tick = Fraction(cls.project['assets']['talk']['probe']['time_base'])

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def clip(self, name, start, duration, at, **more):
        return {'id': name, 'asset': 'talk', 'start': start, 'duration': duration, 'source_in': int(Fraction(at, 25) / self.tick), **more}

    def film(self, clips, **more):
        project = json.loads(json.dumps(self.project))
        project['sequences'] = [{'id': 'main', 'fps': {'num': 25, 'den': 1}, 'duration': max(c['start'] + c['duration'] for c in clips), 'clips': clips, **more}]
        project['deliverables'] = [{'id': 'wide', 'sequence': 'main', 'width': W, 'height': H}]
        return project

    def made(self, project, name, step):
        """(result of `step`, FFmpeg input counts) with a cache of its own."""
        seq = fc_render.compile_project(project, self.root, 'wide')['sequence']
        cache = fc_render.Cache(self.root, name, {}, 120)
        counts = []

        def spy(args, *rest, **named):
            counts.append((args.count('-i'), max(len(a) for a in args)))
            return ffmpeg(args, *rest, **named)
        with mock.patch.object(fc_render, 'ffmpeg', spy):
            return step(self.root, project, seq, project['deliverables'][0], cache), counts

    def test_a_section_of_a_shot_holds_exactly_the_same_pictures(self):
        asset = self.project['assets']['talk']
        shots = {'plain': self.clip('c', 0, 200, 150), 'fast': self.clip('c', 0, 200, 150, speed={'num': 3, 'den': 2}),
                 'ramp': self.clip('c', 0, 200, 150, speed_curve=[{'frame': 0, 'speed': {'num': 1, 'den': 1}}, {'frame': 200, 'speed': {'num': 2, 'den': 1}}])}
        size = W * H * 4
        for name, event in shots.items():
            whole = subprocess.run(fc_picture.decode_command(self.root, asset, event, FPS), capture_output=True, check=True).stdout
            self.assertEqual(len(whole), 200 * size)
            for first, count in ((0, 60), (60, 60), (150, 50)):
                with self.subTest(name, first=first):
                    part = subprocess.run(fc_picture.decode_command(self.root, asset, event, FPS, span=(first, count)), capture_output=True, check=True).stdout
                    self.assertEqual(part, whole[first * size:(first + count) * size])

    def test_a_long_shot_is_made_in_sections_and_joined_without_a_seam(self):
        project = self.film([self.clip('c', 0, 210, 100, keyframes={'opacity': [{'frame': 0, 'value': 0}, {'frame': 209, 'value': 1}]})])
        whole, _ = self.made(project, 'whole', fc_render.pictures)
        with mock.patch.object(fc_render, 'SECTION_FRAMES', 50):
            parts, _ = self.made(project, 'parts', fc_render.pictures)
        a, b = greys(whole['c']), greys(parts['c'])
        self.assertEqual((len(a), len(b)), (210, 210))
        self.assertLessEqual(max(abs(x - y) for x, y in zip(a, b)), 1)

    def assembled(self, clips):
        project = self.film(clips)

        def step(root, project, seq, d, cache):
            return fc_render.base_picture(root, project, seq, d, cache, fc_render.pictures(root, project, seq, d, cache))
        whole, _ = self.made(project, 'one', step)
        with mock.patch.object(fc_render, 'MOST_INPUTS', 4):
            parts, counts = self.made(project, 'many', step)
        self.assertLessEqual(max(n for n, _ in counts), 4)
        a, b = greys(whole), greys(parts)
        self.assertEqual((len(a), len(b)), (project['sequences'][0]['duration'],) * 2)
        self.assertLessEqual(max(abs(x - y) for x, y in zip(a, b)), 2)

    def test_many_hard_cuts_and_gaps(self):
        self.assembled([self.clip(f'c{i}', i * 12 + (5 if i > 6 else 0), 12, (i * 37) % 500) for i in range(14)])

    def test_many_dissolves_in_a_row(self):
        self.assembled([self.clip(f'c{i}', i * 14, 20, (i * 37) % 500, **({'transition': 6} if i else {})) for i in range(13)])

    def test_dissolves_moves_and_cuts_mixed(self):
        clips, start = [], 0
        for i in range(14):
            more = {} if i % 3 == 0 else {'transition': 5, **({'transition_style': 'whip_left'} if i % 3 == 1 and 'whip_left' in fc_render.TRANSITION_STYLES else {})}
            start -= more.get('transition', 0)
            clips.append(self.clip(f'c{i}', start, 18, (i * 37) % 500, **more))
            start += 18
        self.assembled(clips)

    def test_many_sounds_are_mixed_in_parts_to_the_same_sound(self):
        clips = [self.clip(f'c{i}', i * 12, 12, (i * 37) % 560, gain_db=-(i % 3)) for i in range(40)]
        audio = [{'id': 'm', 'asset': 'talk', 'start': 30, 'duration': 400, 'source_in': 0, 'bus': 'music', 'gain_db': -12}]
        project = self.film(clips, audio=audio)
        with mock.patch.object(fc_render, 'MOST_INPUTS', 1000):
            whole, _ = self.made(project, 'sound-one', fc_render.soundtrack)
        with mock.patch.object(fc_render, 'MOST_INPUTS', 6):
            parts, counts = self.made(project, 'sound-many', fc_render.soundtrack)
        self.assertLessEqual(max(n for n, _ in counts), 7)
        a, b = samples(whole), samples(parts)
        self.assertEqual(len(a), len(b))
        self.assertLess(max(abs(x - y) for x, y in zip(a, b)) / 2**31, 1e-5)

    def test_hundreds_of_sounds_fit_a_command_line(self):
        clips = [self.clip(f'c{i}', i * 2, 2, (i * 37) % 560, fade=.01) for i in range(700)]
        mix, counts = self.made(self.film(clips), 'crowd', fc_render.soundtrack)
        self.assertEqual(len(samples(mix)), 1400 * 1920 * 2)
        self.assertLess(max(length for _, length in counts), 100_000)

    def test_many_overlays_are_laid_in_parts(self):
        overlays = [{'id': f'o{i}', 'asset': 'white', 'start': 3 + i * 9, 'duration': 13, 'source_in': 0, 'rect': [.25, .25, .5, .5]} for i in range(12)]
        project = self.film([self.clip('c', 0, 130, 0)], overlays=overlays)
        bundles = []
        for name, most in (('lay-one', 1000), ('lay-many', 4)):
            project['id'] = name
            with mock.patch.object(fc_render, 'MOST_INPUTS', most):
                fc_render.render(project, self.root, 'wide', f'out/{name}')
            bundles.append(greys(self.root / 'out' / name / 'video.mp4'))
        self.assertEqual([len(b) for b in bundles], [130, 130])
        self.assertLessEqual(max(abs(x - y) for x, y in zip(*bundles)), 2)

    def test_the_words_of_a_long_talk_are_found_without_reading_them_all_for_every_cut(self):
        project = self.film([self.clip(f'c{i}', i * 4, 4, (i * 3) % 580) for i in range(400)])
        words = [{'id': f'w{i}', 'text': 'word', 'start': i * .1, 'end': i * .1 + .08} for i in range(8000)]
        words[3] = {'id': 'w3', 'text': 'word', 'start': None, 'end': None}
        words[10], words[40] = words[40], words[10]                                       # a list out of order
        words.append({'id': 'long', 'text': 'word', 'start': 1.0, 'end': 9.0})          # a word across many cuts
        project['analyses']['talk'] = {'source_hash': project['assets']['talk']['sha256'], 'timing': 'manual', 'language': 'en', 'words': words, 'segments': []}
        import fc_captions
        with mock.patch.object(fc_captions, 'Fraction', side_effect=Fraction) as made:
            found = fc_captions.project_captions(project, project['sequences'][0])
        self.assertLess(made.call_count, 60_000)
        heard = {(w['clip'], w['source_id']) for w in found['words']}
        for i, clip in enumerate(project['sequences'][0]['clips']):
            begin = (i * 3) % 580 / 25
            for w in words:
                if w['start'] is not None and min(w['end'], begin + .16) - max(w['start'], begin) > .045:
                    self.assertIn((clip['id'], w['id']), heard)
        self.assertEqual(sum(w['code'] == 'unknown_timing' for w in found['warnings']), 400)

    def test_sound_that_compression_would_push_over_the_ceiling_gets_more_bits(self):
        sound = self.root / 'mix.wav'
        ffmpeg(['-y', '-f', 'lavfi', '-i', 'sine=440:r=48000:d=1', '-ac', '2', str(sound)], 60)
        self.assertAlmostEqual(fc_render.true_peak(sound, 60), -21.1, delta=.3)
        for peak, rate in ((-1.7, '192k'), (1.4, '320k')):
            with mock.patch.object(fc_render, 'true_peak', return_value=peak):
                self.assertEqual(fc_render.sound_rate(sound, self.root, 60), rate)
        self.assertFalse(list(self.root.glob('sound-*')))

    def test_the_last_picture_does_not_cut_off_the_sound(self):
        project = self.film([self.clip('c', 0, 101, 0)])
        project['sequences'][0]['fps'] = {'num': 30000, 'den': 1001}
        project['authorization'] = 'Render the test signal'
        fc_render.render(project, self.root, 'wide', 'out/tail', mode='master')
        expected = round(Fraction(101 * 1001 * 48000, 30000))
        # MP4 may round to a millisecond or pad the final packet. PCM must be exact.
        self.assertGreaterEqual(len(samples(self.root / 'out/tail/video.mp4')) // 2, expected - 48)
        self.assertEqual(len(samples(self.root / 'out/tail/master.mov')) // 2, expected)

    def test_preview_reuses_only_the_measured_aac_that_passes(self):
        project = self.film([self.clip('c', 0, 51, 0)])
        project['id'] = 'aac'
        project['deliverables'][0]['lufs'] = -18

        def preview(name, peak):
            with mock.patch.object(fc_render, 'true_peak', return_value=peak) as measure, \
                    mock.patch.object(fc_render, 'ffmpeg', wraps=ffmpeg) as calls:
                result = fc_render.render(project, self.root, 'wide', 'out/' + name)
            mux = next(call.args[0] for call in calls.call_args_list if 'video.mp4' == call.args[0][-1])
            source = Path(mux[mux.index('-i', mux.index('-i') + 1) + 1])
            if peak <= -.6:
                self.assertEqual(source, measure.call_args.args[0])
                self.assertEqual(mux[mux.index('-c:a') + 1], 'copy')
            else:
                self.assertEqual(source.suffix, '.wav')
                self.assertEqual(mux[mux.index('-b:a') + 1], '320k')
            return json.loads((self.root / result['receipt']).read_text())

        first = preview('one', -2)
        self.assertIn('aac', first['cache_built'])
        again = preview('again', -2)
        self.assertIn('aac', again['cache_hits'])
        self.assertEqual(first['files']['video.mp4'], again['files']['video.mp4'])
        trial, = (self.root / '.framecut/aac/cache').glob('*.m4a')
        trial.write_bytes(b'damaged')
        self.assertIn('aac', preview('higher', 1)['cache_built'])

    def test_the_disk_budget_grows_with_the_film_unless_the_user_sets_one(self):
        project = self.film([self.clip('c', 0, 50, 0)])
        seq = project['sequences'][0]
        with mock.patch.object(fc_render, 'estimate_render_bytes', return_value=9000 * 1024**2), \
                mock.patch.object(fc_render.shutil, 'disk_usage', return_value=mock.Mock(free=90000 * 1024**2)):
            self.assertGreaterEqual(fc_render.disk_preflight(self.root, seq, project['deliverables'][0], None)['budget_mb'], 9000)
            self.assertEqual(fc_render.disk_preflight(self.root, seq, project['deliverables'][0], 3000)['budget_mb'], 3000)

    def test_an_hour_in_one_shot_has_steps_that_fit_their_budget(self):
        d = {'width': 1920, 'height': 1080}
        probe = {'width': 3840, 'height': 2160, 'kind': 'video'}
        seq = {'duration': 90000, 'fps': {'num': 25, 'den': 1}, 'clips': [{'id': 'c', 'asset': 'a', 'duration': 90000}]}
        plan = fc_render.estimate_render_time(seq, d, 'final', {'a': {'kind': 'video', 'probe': probe}})
        self.assertGreater(plan['step_timeout_seconds'], 2 * plan['longest_step_seconds'])

    def test_picture_times_of_a_long_recording_stay_small(self):
        result = inspect_media(self.root, self.project['assets']['talk'], self.root / 'analysis', 100, 2)
        self.assertFalse(any('--max-seconds' in line for line in result['limitations']))
        first = inspect_media(self.root, self.project['assets']['talk'], self.root / 'part', 10, 2)
        self.assertTrue(any('--max-seconds 24' in line for line in first['limitations']), first['limitations'])
        file = self.root / 'analysis' / result['decoded_pts_file']
        times = json.loads(file.read_text())
        self.assertEqual(len(times['pts']), 600)
        self.assertEqual(times['pts'], sorted(times['pts']))
        self.assertLess(file.stat().st_size / 600, 16)


if __name__ == '__main__':
    unittest.main()
