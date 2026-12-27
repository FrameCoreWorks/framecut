"""Shot list, noise-aware pauses and the contact sheet that `analyze` gives a person who has to look at footage."""
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

ENGINE = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(ENGINE))
from fc_media import ingest, inspect_media  # noqa: E402

W, H, FPS = 320, 180, 25


def world(seed, base, spread):
    r = random.Random(seed)
    image = Image.new('RGB', (W * 3, H * 2), base)
    draw = ImageDraw.Draw(image)
    for _ in range(80):
        x, y = r.randrange(W * 3), r.randrange(H * 2)
        colour = tuple(max(0, min(255, int(c + r.gauss(0, spread)))) for c in base)
        draw.rectangle((x, y, x + r.randrange(15, 130), y + r.randrange(15, 90)), fill=colour)
    return image


def shot(seed, base, frames, spread=55, pan=.5, x0=100, shake=0):
    image, r = world(seed, base, spread), random.Random(seed + 1)
    result = []
    for i in range(frames):
        x, y = int(x0 + pan * i + r.gauss(0, shake)), int(70 + r.gauss(0, shake))
        result.append(image.crop((x, y, x + W, y + H)))
    return result


def dissolve(a, b, n):
    return a[:-n] + [Image.blend(a[len(a) - n + i], b[i], (i + 1) / (n + 1)) for i in range(n)] + b[n:]


def fade(a, b, n):
    black = Image.new('RGB', (W, H))
    out = [Image.blend(f, black, (i + 1) / n) for i, f in enumerate(a[-n:])]
    return a[:-n] + out + [Image.blend(black, f, (i + 1) / n) for i, f in enumerate(b[:n])] + b[n:]


RED, BLUE, GREEN, DARK = (150, 90, 70), (70, 120, 160), (90, 140, 90), (17, 17, 23)


class Analysis(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()

    def analyze(self, frames=None, audio=None, **options):
        path = self.root / ('clip.mp4' if frames else 'clip.wav')
        command = ['ffmpeg', '-y', '-v', 'error']
        if frames:
            command += ['-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', str(FPS), '-i', '-']
        if audio:
            command += ['-f', 'lavfi', '-i', audio]
        command += (['-c:v', 'libx264', '-crf', '20', '-pix_fmt', 'yuv420p'] if frames else []) + ['-shortest', str(path)]
        subprocess.run(command, input=b''.join(f.tobytes() for f in frames or []), check=True)
        return inspect_media(self.root, ingest(self.root, path.name, 'clip'), self.root / 'analysis', **options)

    def changes(self, frames):
        return [(c['kind'], c['start'], c['end']) for c in self.analyze(frames)['changes']]

    def assert_cuts(self, frames, *expected):
        found = self.changes(frames)
        self.assertEqual([k for k, *_ in found], ['cut'] * len(expected), found)
        for (_, start, _), frame in zip(found, expected):
            self.assertAlmostEqual(start, frame / FPS, delta=.001)

    def test_cuts_between_dark_shots(self):
        self.assert_cuts(shot(5, DARK, 40, 9) + shot(6, DARK, 40, 9) + shot(7, DARK, 40, 9), 40, 80)

    def test_cuts_between_shots_of_one_palette(self):
        self.assert_cuts(shot(21, RED, 40, 22) + shot(22, RED, 40, 22) + shot(23, RED, 40, 22), 40, 80)

    def test_fast_cuts(self):
        colours = (RED, BLUE, GREEN)
        self.assert_cuts([f for i in range(8) for f in shot(30 + i, colours[i % 3], 8)], *range(8, 64, 8))

    def test_jump_cut_in_one_framing(self):
        self.assert_cuts(shot(31, BLUE, 40, pan=0, x0=100) + shot(31, BLUE, 40, pan=0, x0=130), 40)

    def test_dissolve_has_its_kind_and_extent(self):
        kind, start, end = self.changes(dissolve(shot(1, RED, 70), shot(2, BLUE, 70), 20))[0]
        self.assertEqual(kind, 'dissolve')
        self.assertAlmostEqual(start, 2.0, delta=.2)
        self.assertAlmostEqual(end, 2.8, delta=.2)

    def test_fade_through_black(self):
        found = self.changes(fade(shot(1, RED, 60), shot(2, BLUE, 60), 10))
        self.assertEqual([k for k, *_ in found], ['fade'])
        self.assertAlmostEqual(found[0][1], 2.0, delta=.2)
        self.assertAlmostEqual(found[0][2], 2.8, delta=.2)

    def test_flash_shake_and_whip_pan_are_one_shot(self):
        white = Image.new('RGB', (W, H), (250, 250, 250))
        flash = shot(43, GREEN, 60)
        flash[20] = flash[21] = flash[45] = white
        for name, frames in (('flash', flash), ('shake', shot(42, GREEN, 90, shake=4)),
                             ('whip', shot(41, RED, 25, pan=0, x0=50) + shot(41, RED, 14, pan=18, x0=50) + shot(41, RED, 40, pan=0, x0=302))):
            with self.subTest(name):
                self.setUp()
                self.assertEqual(self.changes(frames), [])

    def test_shot_cards_and_sheet(self):
        steady, shaky = shot(1, RED, 50, pan=0), shot(2, DARK, 50, 9, pan=0, shake=4)
        result = self.analyze(steady + shaky, "sine=440:duration=2,apad=whole_dur=4")
        first, second = result['shots']
        self.assertEqual((first['start'], first['end'], second['start']), (0, 2, 2))
        self.assertAlmostEqual(second['end'], 4, delta=.05)
        self.assertGreater(first['brightness'], second['brightness'] + 20)
        self.assertGreater(second['shake'], 4 * first['shake'] + .1)
        self.assertGreater(first['level_db'], second['level_db'] + 20)
        self.assertIn('sharpness', first)
        self.assertEqual(len(result['sheets']), 1)
        with Image.open(self.root / 'analysis' / result['sheets'][0]['file']) as sheet:
            self.assertLessEqual(max(sheet.size), 1600)
        cells = result['sheets'][0]['cells']
        self.assertEqual({c['shot'] for c in cells}, {1, 2})
        for cell in cells:
            card = result['shots'][cell['shot'] - 1]
            self.assertTrue(card['start'] <= cell['source_seconds'] < card['end'], cell)
        self.assertEqual(result['scenes'], [2.0])
        saved = json.loads((self.root / 'analysis/analysis.json').read_text())
        self.assertEqual(saved['shots'], result['shots'])

    def test_all_clips_get_one_overview_and_finished_ones_are_reused(self):
        self.analyze(shot(1, RED, 30) + shot(2, BLUE, 30))
        (self.root / 'clip.mp4').rename(self.root / 'one.mp4')
        subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc=s=180x320:r=25:d=2', '-pix_fmt', 'yuv420p', str(self.root / 'two.mp4')], check=True)
        cli = lambda *a: json.loads(subprocess.run([sys.executable, '-B', str(ENGINE / 'framecut.py'), a[0], str(self.root / 'project.json'), *a[1:]],
                                                   capture_output=True, text=True).stdout)
        cli('init', '--id', 'p')
        for n, name in enumerate(('one', 'two')):
            cli('ingest', '--media', f'{name}.mp4', '--asset', name, '--base-revision', str(n + 1))
        report = cli('analyze', '--asset', 'all', '--out', 'look')
        self.assertEqual({a: r['shots'] for a, r in report['assets'].items()}, {'one': 2, 'two': 1})
        self.assertEqual({c['asset'] for c in report['overview'][0]['cells']}, {'one', 'two'})
        self.assertTrue((self.root / 'look' / report['overview'][0]['file']).is_file())
        before = (self.root / 'look/one/analysis.json').stat().st_mtime_ns
        self.assertEqual(cli('analyze', '--asset', 'all', '--out', 'look')['assets'], report['assets'])
        self.assertEqual((self.root / 'look/one/analysis.json').stat().st_mtime_ns, before)

    def test_partial_inspection_stops_the_timestamp_pass_too(self):
        from fc_shots import Frames
        from fc_media import run
        source = self.root / 'long.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=25:d=5', str(source)], check=True)
        counts = []
        def measured(command, timeout):
            out = run(command, timeout)
            counts.append(sum(1 for line in Path(command[-1]).read_text().splitlines() if not line.startswith('#')))
            return out
        frames = Frames(source, 0, .6, 25, self.root, measured)
        self.addCleanup(frames.close)
        self.assertEqual(frames.times, [f / 25 for f in range(15)])
        self.assertEqual(counts, [15])

    def test_nearby_thumbnails_and_sheet_cells_match_individual_seeks(self):
        from unittest.mock import patch
        import fc_shots
        import fc_media
        for ext, flags in [('avi', ['-c:v', 'mpeg4', '-bf', '0']),
                           ('mp4', ['-vf', "select='not(eq(mod(n,7),3))'", '-fps_mode', 'vfr', '-c:v', 'libx264'])]:
            source = self.root / f'clip.{ext}'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=30000/1001:d=3.2',
                            *flags, str(source)], check=True)
            asset = ingest(self.root, source.name, 'one')
            with patch.object(fc_shots, 'batch_stills', return_value=False):
                separate = inspect_media(self.root, asset, self.root / f'old-{ext}')
            with patch.object(fc_media, 'ffmpeg', wraps=fc_media.ffmpeg) as commands:
                together = inspect_media(self.root, asset, self.root / f'new-{ext}')
            self.assertEqual(together, separate)
            self.assertEqual(commands.call_count, 2)
            self.assertTrue(all('-filter_complex' in call.args[0] for call in commands.call_args_list))
            far = [(t, 'scale=300:168', self.root / f'{t}.png') for t in (1, 80, 300)]
            self.assertFalse(fc_shots.batch_stills(source, asset['probe'], far, self.fail))

    def test_only_complete_unchanged_analyses_and_overviews_are_reused(self):
        from unittest.mock import patch
        from framecut import analyze_all
        from fc_core import FrameCutError
        path = self.root / 'clip.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=25:d=1',
                        '-f', 'lavfi', '-i', 'sine=d=1', '-map', '0', '-map', '1', '-map', '1', str(path)], check=True)
        clip = ingest(self.root, path.name, 'one')
        project = {'assets': {'one': clip}}
        inspect = lambda count=1: analyze_all(self.root, project, 'look', 8, count)
        out = self.root / 'look'
        first = inspect()
        page = out / first['overview'][0]['file']
        original = page.read_bytes()
        with patch('fc_media.ffmpeg', side_effect=AssertionError('decoded again')):
            self.assertEqual(inspect(), first)
        with self.assertRaisesRegex(FrameCutError, '--out'):
            inspect(2)
        clip['probe']['audio_index'] = 2
        with self.assertRaisesRegex(FrameCutError, '--out'):
            inspect()
        clip['probe']['audio_index'] = 1
        with patch('fc_media.analysis_tools', return_value='different'):
            with self.assertRaisesRegex(FrameCutError, '--out'):
                inspect()
        for saved in [page, *(out / 'one' / name for name in ('sheet-01.jpg', 'source-pts.json', 'frame-000.jpg', 'analysis.json'))]:
            data = saved.read_bytes()
            saved.write_bytes(data + b' ')
            with self.assertRaises(FrameCutError):
                inspect()
            saved.unlink()
            with self.assertRaises(FrameCutError):
                inspect()
            saved.write_bytes(data)
        project['assets']['another'] = clip
        second = inspect()
        self.assertEqual({c['asset'] for c in second['overview'][0]['cells']}, {'one', 'another'})
        self.assertNotEqual(first['overview'][0]['file'], second['overview'][0]['file'])
        self.assertEqual(page.read_bytes(), original)
        self.assertEqual(inspect(), second)
        dest = out / 'one' / 'frame-000.jpg'
        dest.rename(dest.with_name('safe.jpg'))
        dest.symlink_to(dest.with_name('safe.jpg'))
        with self.assertRaisesRegex(FrameCutError, 'Symlink'):
            inspect()

    def test_command_prints_a_short_shot_table(self):
        self.analyze(shot(1, RED, 30) + shot(2, BLUE, 30))
        from framecut import analysis_summary
        summary = analysis_summary(json.loads((self.root / 'analysis/analysis.json').read_text()), 'analysis')
        self.assertEqual((summary['shots'], summary['changes']), (2, {'cut': 1}))
        self.assertEqual(summary['sheets'], ['analysis/sheet-01.jpg'])
        self.assertTrue(summary['table'][0].startswith('S01 00:00.00-00:01.20'), summary['table'])

    def test_pause_is_found_in_room_noise(self):
        # Speech-like bursts at about -14 dB over a -31 dB room: an absolute -35 dB gate never opens.
        voice = "aevalsrc='0.3*sin(2*PI*180*t)*(lt(t,2)+gt(t,3.2))+0.055*(2*random(0)-1)':s=48000:d=5"
        result = self.analyze(None, voice)
        self.assertEqual(len(result['silences']), 1, result['silences'])
        self.assertAlmostEqual(result['silences'][0]['start'], 2, delta=.06)
        self.assertAlmostEqual(result['silences'][0]['end'], 3.2, delta=.06)
        self.assertGreater(result['silence_gate']['threshold_db'], -31)

    def test_continuous_sound_has_no_pause(self):
        self.assertEqual(self.analyze(None, "anoisesrc=a=0.05:d=5:s=1")['silences'], [])

    def test_an_avi_decoder_error_can_spoil_the_picture_up_to_the_next_keyframe(self):
        from fractions import Fraction
        from fc_picture import decode_command
        from framecut import analysis_summary
        from fc_shotlog import write_notes, to_describe, find_shots
        path = self.root / 'tape.avi'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=25:d=3',
                        '-c:v', 'mpeg4', '-q:v', '4', '-threads', '1', '-g', '25', '-bf', '0', str(path)], check=True)
        before = ingest(self.root, path.name, 'tape')
        self.assertFalse(inspect_media(self.root, before, self.root / 'good', thumbnails=1).get('picture_errors'))

        def pictures(asset):
            command = decode_command(self.root, asset, {'id': 'shot', 'duration': 75}, Fraction(25), size=(80, 46))
            self.assertEqual(command[command.index('-threads:v') + 1], '1')
            self.assertIn('favor_inter', command[command.index('-ec:v') + 1])
            return subprocess.check_output(command, stderr=subprocess.PIPE)

        clean = pictures(before)
        packets = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_packets', '-of', 'json', str(path)]))['packets']
        packet = packets[32]
        size = int(packet['size'])
        with path.open('r+b') as stream:
            stream.seek(int(packet['pos']) + size // 6)
            stream.write(bytes(size - size // 6))
        tape = ingest(self.root, path.name, 'tape')
        recovered = pictures(tape)
        stride = 80 * 46 * 4
        self.assertEqual(len(recovered), 75 * stride)
        self.assertTrue(pictures(tape) == recovered)
        self.assertTrue(recovered[:32 * stride] == clean[:32 * stride])
        self.assertTrue(recovered[50 * stride:] == clean[50 * stride:])
        project = {'assets': {'tape': tape}, 'analyses': {}, 'sequences': []}
        data = inspect_media(self.root, tape, self.root / 'bad', thumbnails=1)
        window = [{'start': 1.28, 'end': 2.0, 'until': 'keyframe'}]
        self.assertEqual(analysis_summary(data, 'bad')['picture_errors'], window)
        log = write_notes(project, {'tape': data}, {'tape': {'1.3-1.8': 'flower *', '2.1-2.5': 'flower'}}, None)
        self.assertTrue(any(r.get('picture_errors') for r in to_describe(project, {'tape': data}, None)))
        found = find_shots(project, log, ['flower'])['shots']
        self.assertEqual(found[0]['start'], 2.1)
        self.assertFalse(found[0].get('picture_errors'))
        self.assertEqual(found[1]['picture_errors'], window)
        partial = inspect_media(self.root, tape, self.root / 'part', max_seconds=1.7, thumbnails=1)
        self.assertEqual(partial['picture_errors'], [{'start': 1.28, 'end': 1.7, 'until': 'analysis_end'}])

    def test_only_the_selected_mpeg4_video_in_avi_gets_the_recovery_options(self):
        from fc_shots import picture_input
        probe = {'video_index': 1, 'streams': [{'index': 0, 'codec_name': 'mpeg4'}, {'index': 1, 'codec_name': 'ffv1'}]}
        self.assertEqual(picture_input('a.avi', probe), ['-i', 'a.avi'])
        probe['video_index'] = 0
        self.assertEqual(picture_input('a.mp4', probe), ['-i', 'a.mp4'])
        self.assertIn('-ec:v', picture_input('a.AVI', probe))

    def test_keyframes_with_errors_do_not_close_the_warning_and_cancellation_survives(self):
        from fc_shots import picture_errors
        from fc_core import FrameCutError
        probe = {'video_index': 1, 'time_base': '1/25', 'start_pts': 50}
        def check(rows):
            return picture_errors('old', probe, 5, lambda *args: (rows, ''))
        self.assertEqual(check(''), [{'start': 0, 'end': 5, 'until': 'unlocated'}])
        self.assertEqual(check('frame|key_frame=0|best_effort_timestamp=75|log|level=16\n'
                               'frame|key_frame=1|best_effort_timestamp=100|log|level=16\n'
                               'frame|key_frame=1|best_effort_timestamp=125\n'
                               'frame|key_frame=0|best_effort_timestamp=150|log|level=16\n'),
                         [{'start': 1, 'end': 3, 'until': 'keyframe'}, {'start': 4, 'end': 5, 'until': 'analysis_end'}])
        def cancel(*args):
            raise FrameCutError('cancelled', 'stopped')
        with self.assertRaisesRegex(FrameCutError, 'stopped'):
            picture_errors('old', probe, 5, cancel)

    def test_quiet_recording_is_not_all_silence(self):
        result = self.analyze(None, "aevalsrc='0.012*sin(2*PI*180*t)*(lt(t,2)+gt(t,3))':s=48000:d=5")
        self.assertEqual(len(result['silences']), 1)
        self.assertAlmostEqual(result['silences'][0]['start'], 2, delta=.06)


if __name__ == '__main__':
    unittest.main()
