"""Editor-craft additions to FrameCut: transition styles, audio micro-fades at hard cuts, a silence cut plan and a beat grid."""
import array
import copy
import json
import math
import random
import shutil
import sys
import tempfile
import unittest
import wave
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from fc_core import FrameCutError, apply_operations, validate  # noqa: E402
from fc_media import ffmpeg, ingest  # noqa: E402
from fc_render import render  # noqa: E402
from fc_board import preview_frame  # noqa: E402
from fc_editor import audible_end, beat_grid, plan_music_backtime, plan_silence_cuts, write_click  # noqa: E402
from fc_qa import frame_plan, qa_frames  # noqa: E402
from framecut import project_init  # noqa: E402


def synthetic():
    return {'schema_version': 1, 'id': 'test', 'revision': 1, 'assets': {'a': {'path': 'a.mp4', 'sha256': 'a' * 64, 'kind': 'video',
            'probe': {'time_base': '1/1000', 'clock': {'num': 1, 'den': 1000}, 'start_pts': 0, 'duration': 20, 'has_audio': True}}},
            'analyses': {}, 'sequences': [{'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': 300, 'clips': [
                {'id': 'take', 'asset': 'a', 'start': 0, 'duration': 300, 'source_in': 0}]}],
            'deliverables': [{'id': 'wide', 'sequence': 'main', 'width': 160, 'height': 90}], 'locks': []}


class Contracts(unittest.TestCase):
    def test_reported_beats_and_bars_use_cut_rounding_at_half_frames(self):
        from unittest.mock import patch
        song = {'tempo': {'bpm': 120}, 'beats': [0.05, 0.55, 1.05], 'pulse': 'clear',
                'bars': [{'start': 0.05}, {'start': 1.05}]}
        with patch('music_map.music_map', return_value=song):
            grid = beat_grid('song.wav', fps=10)
        self.assertEqual(grid['beat_frames'], [1, 6, 11])
        self.assertEqual(grid['bar_frames'], [1, 11])

    def two_clips(self, style):
        p = synthetic()
        p['sequences'][0]['duration'] = 105
        p['sequences'][0]['clips'] = [{'id': 'one', 'asset': 'a', 'start': 0, 'duration': 60, 'source_in': 0},
                                      {'id': 'two', 'asset': 'a', 'start': 45, 'duration': 60, 'source_in': 5000,
                                       'transition': 15, 'transition_style': style}]
        return p

    def test_transition_style_needs_a_transition_and_a_known_name(self):
        validate(self.two_clips('wipe_left'))
        with self.assertRaises(FrameCutError):
            validate(self.two_clips('star_wipe'))
        p = synthetic()
        p['sequences'][0]['clips'][0]['transition_style'] = 'dip_black'
        with self.assertRaises(FrameCutError):
            validate(p)

    def test_silence_plan_pads_speech_and_ripples_from_the_end(self):
        p = synthetic()
        # A trailing silence that runs to the clip end is cut whole: no next word needs a pre pad.
        silences = [{'start': 2.0, 'end': 4.0}, {'start': 6.0, 'end': 6.2}, {'start': 8.0, 'end': 10.0}]
        plan = plan_silence_cuts(p, 'main', silences, pre_pad=3, post_pad=6, min_cut=6)
        cuts = plan['cuts']
        self.assertEqual([(c['start'], c['end']) for c in cuts], [(246, 300), (66, 117)])
        self.assertEqual(plan['skipped'][0]['reason'], 'shorter_than_min_cut')
        result, _ = apply_operations(p, plan['operations'])
        seq = result['sequences'][0]
        self.assertEqual(seq['duration'], 195)
        self.assertEqual(sum(c['duration'] for c in seq['clips']), 195)
        self.assertEqual([c['start'] for c in seq['clips']], [0, 66])
        self.assertEqual(plan['removed_frames'], 105)
        self.assertEqual(p['sequences'][0]['duration'], 300)

    def test_silence_pads_last_the_same_time_at_every_rate(self):
        def cut(fps, **pads):
            p = synthetic()
            p['sequences'][0].update(fps={'num': fps, 'den': 1}, duration=10 * fps)
            p['sequences'][0]['clips'][0]['duration'] = 10 * fps
            plan = plan_silence_cuts(p, 'main', [{'start': 2.0, 'end': 4.0}, {'start': 6.0, 'end': 6.45}], **pads)
            return [(c['start'] / fps, c['end'] / fps) for c in plan['cuts']], plan['pads']
        self.assertEqual(cut(30)[0], cut(60)[0])
        self.assertEqual(cut(25)[1], {'pre_pad_frames': 3, 'post_pad_frames': 6, 'min_cut_frames': 6})
        self.assertEqual(cut(60)[1], {'pre_pad_frames': 6, 'post_pad_frames': 12, 'min_cut_frames': 12})
        self.assertEqual(cut(60, pre_pad=3, post_pad=0)[1], {'pre_pad_frames': 3, 'post_pad_frames': 0, 'min_cut_frames': 12})

    def test_silence_plan_never_cuts_a_timed_word(self):
        p = synthetic()
        p['analyses']['a'] = {'words': [{'text': 'tak', 'start': 3.0, 'end': 3.3}]}
        plan = plan_silence_cuts(p, 'main', [{'start': 2.0, 'end': 4.0}], pre_pad=3, post_pad=6, min_cut=6)
        self.assertEqual(plan['cuts'], [])
        self.assertEqual(plan['skipped'][0]['reason'], 'overlaps_timed_word')

    def test_repeated_notes_remove_each_frame_once_and_respect_pads(self):
        def plan(*spans, **pads):
            return plan_silence_cuts(synthetic(), 'main', [{'start': a, 'end': b} for a, b in spans], **pads)
        self.assertEqual(plan((3, 4), (2, 3.8), (2, 3.8), (2.2, 3)), plan((2, 4)))
        self.assertEqual(plan((2, 3), (3, 4), pre_pad=0, post_pad=0), plan((2, 4), pre_pad=0, post_pad=0))
        separate = plan((2, 3), (3, 4))
        self.assertEqual([c['source_seconds'] for c in separate['cuts']], [[3.2, 3.9], [2.2, 2.9]])
        self.assertEqual(separate['duration_after'], 258)

    def test_silent_take_cannot_remove_all_picture(self):
        p = synthetic()
        spans = [{'start': 0, 'end': 10}]
        plan = plan_silence_cuts(p, 'main', spans)
        self.assertEqual(plan['operations'], [])
        self.assertEqual(plan['removed_frames'], 0)
        self.assertEqual(plan['skipped'][0]['reason'], 'would_remove_all_picture')
        p['sequences'][0]['clips'].append({'id': 'next', 'asset': 'a', 'start': 300, 'duration': 100, 'source_in': 11000})
        p['sequences'][0]['duration'] = 400
        result, _ = apply_operations(p, plan_silence_cuts(p, 'main', spans)['operations'])
        self.assertEqual([c['id'] for c in result['sequences'][0]['clips']], ['next'])

    def test_split_ids_fit_long_clip_names_even_with_a_shared_prefix(self):
        p = synthetic()
        name = 'episode_' + 'a' * 56
        seq = p['sequences'][0]
        seq['clips'][0]['id'] = name
        reserved = name[:57] + '-keep-1'
        seq['texts'] = [{'id': reserved, 'start': 0, 'duration': 10, 'text': 'Opening'}]
        plan = plan_silence_cuts(p, 'main', [{'start': 2, 'end': 4}])
        result, _ = apply_operations(p, plan['operations'])
        self.assertEqual([c['id'] for c in result['sequences'][0]['clips']], [name, name[:57] + '-keep-2'])
        self.assertEqual(result['sequences'][0]['texts'][0]['id'], reserved)

    def test_long_pause_plan_is_one_revision_with_crops_captions_and_anchors(self):
        p = synthetic()
        seq = p['sequences'][0]
        p['assets']['a']['probe']['duration'] = 400
        seq['clips'][0]['duration'] = 12000
        seq.update(duration=12015, captions={'enabled': True, 'sources': ['take']},
                   texts=[{'id': 'reply', 'text': 'Afterwards', 'anchor': {'clip': 'take', 'offset': 11990}, 'duration': 10}])
        p['deliverables'].append({'id': 'phone', 'sequence': 'main', 'width': 90, 'height': 160,
                                  'framing': {'take': {'crop': [.25, 0, .5, 1]}}})
        spans = [{'start': 2 * i + .5, 'end': 2 * i + 1.5} for i in range(200)]
        plan = plan_silence_cuts(p, 'main', spans, pre_pad=0, post_pad=0)
        self.assertEqual(len(plan['cuts']), 200)
        self.assertEqual([op['op'] for op in plan['operations']], ['set_sequence', 'set_framing'])
        result, _ = apply_operations(p, plan['operations'])
        after = result['sequences'][0]
        self.assertEqual(after['duration'], 6000)
        self.assertEqual([c['source_in'] for c in after['clips']], [0] + [2000 * i + 1500 for i in range(200)])
        ids = {c['id'] for c in after['clips']}
        self.assertEqual(set(after['captions']['sources']), ids)
        self.assertEqual(result['deliverables'][1]['framing'], {k: {'crop': [.25, 0, .5, 1]} for k in ids})
        self.assertEqual(after['texts'][0]['anchor'], {'clip': after['clips'][-1]['id'], 'offset': 5})
        self.assertEqual(seq['duration'], 12015)
        self.assertEqual(seq['captions']['sources'], ['take'])
        p['locks'] = ['take']
        with self.assertRaisesRegex(FrameCutError, 'Protected clip'):
            plan_silence_cuts(p, 'main', spans)
        p['locks'] = []
        seq['clips'][0]['effects'] = [{'id': 'blur', 'version': 1, 'mask': {'shape': 'box', 'rect': [0, 0, .2, .2]}}]
        with self.assertRaisesRegex(FrameCutError, 'hiding mask'):
            plan_silence_cuts(p, 'main', [{'start': 0, 'end': .4}, *spans])

    def test_many_pauses_use_one_transcript_index_and_exact_edges(self):
        from unittest.mock import patch
        from fractions import Fraction
        p = synthetic()
        lines = [{'id': f'w{i}', 'text': 'a', 'start': i / 100, 'end': i / 100 + .01} for i in range(100)]
        lines[2]['end'] = 2.2  # An early word extends to the padded edge but does not cross it.
        p['analyses']['a'] = {'source_hash': 'a' * 64, 'words': lines}
        quiet = [{'start': n, 'end': n + .8} for n in range(1, 10)]
        with patch('fc_captions.Fraction', side_effect=Fraction) as times:
            plan = plan_silence_cuts(p, 'main', quiet)
        self.assertEqual(len(plan['cuts']), 8)
        self.assertEqual(plan['skipped'][0]['reason'], 'overlaps_timed_word')
        self.assertEqual(plan['cuts'][-1]['start'], 66)
        self.assertEqual(times.call_count, 2 * len(lines))

    def test_rechecking_many_shots_reads_each_pause_once_in_source_order(self):
        from unittest.mock import patch
        from fractions import Fraction
        p = synthetic()
        seq = p['sequences'][0]
        seq['clips'] = [{'id': f's{i}', 'asset': 'a', 'start': 30 * i, 'duration': 30, 'source_in': 1000 * (9 - i)}
                        for i in range(10)]
        spans = [{'start': i + .1, 'end': i + .9} for i in (5, 9, 4, 0)]
        spans += [{'start': 3, 'end': 4}, {'start': 7, 'end': 7.1}, {'start': 7.2, 'end': 7.3}]
        with patch('fc_captions.Fraction', side_effect=Fraction) as times:
            plan = plan_silence_cuts(p, 'main', spans)
        self.assertEqual(times.call_count, 2 * len(spans))
        self.assertEqual([c['clip'] for c in plan['cuts']], ['s9', 's6', 's5', 's4', 's0'])
        self.assertEqual([c['silence'] for c in plan['skipped']], [[7, 7.1], [7.2, 7.3]])

    def test_a_quiet_reply_is_protected_with_incomplete_speech_times(self):
        p = synthetic()
        spans = [{'start': 2, 'end': 4}, {'start': 6, 'end': 8}]
        for key, units, reason in (
            ('words', [{'id': 'a', 'text': 'My', 'start': 1.7, 'end': 2},
                       {'id': 'b', 'text': 'sister', 'start': None, 'end': None},
                       {'id': 'c', 'text': 'left.', 'start': 4, 'end': 4.5}], 'unknown_timing'),
            ('segments', [{'id': 'a', 'text': 'My sister left.', 'start': 1.7, 'end': 4.5}], 'overlaps_timed_segment'),
        ):
            p['analyses']['a'] = {'source_hash': 'a' * 64, key: units}
            plan = plan_silence_cuts(p, 'main', spans)
            self.assertEqual([row['reason'] for row in plan['skipped']], [reason])
            self.assertEqual([row['silence'] for row in plan['cuts']], [[6, 8]])


def band_track(path, bpm, seconds, later=None, rate=11025):
    """Kick on one and three, noise on two and four, a new chord on every bar; `later` is the tempo of the second half."""
    noise, samples = random.Random(2), array.array('f', [0]) * (seconds * rate)
    t, k = 0.3, 0
    while t < seconds - 0.5:
        start = int(t * rate)
        for i in range(int(0.2 * rate)):
            hit = 0.5 * math.sin(2 * math.pi * 58 * i / rate) * math.exp(-i / 900) if k % 2 == 0 else 0.3 * noise.uniform(-1, 1) * math.exp(-i / 400)
            samples[start + i] += hit
        if k % 4 == 0:
            root = (220, 196, 262, 175)[k // 4 % 4]
            for i in range(min(int(0.8 * rate), len(samples) - start)):
                samples[start + i] += 0.08 * math.exp(-i / 6000) * sum(math.sin(2 * math.pi * root * q * i / rate) for q in (1, 1.26, 1.5))
        k, t = k + 1, t + 60 / (later if later and t > seconds / 2 else bpm)
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(array.array('h', (int(26000 * max(-1, min(1, v))) for v in samples)).tobytes())


def click_track(path, bpm, seconds=12, rate=22050, offset=0.25):
    period = 60 / bpm
    samples = array.array('h', [0]) * int(seconds * rate)
    t = offset
    while t < seconds - 0.05:
        start = int(t * rate)
        for i in range(int(0.03 * rate)):
            samples[start + i] = int(20000 * math.exp(-i / (0.004 * rate)) * math.sin(2 * math.pi * 1500 * i / rate))
        t += period
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(samples.tobytes())


class Media(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared = tempfile.TemporaryDirectory()
        cls.source = Path(cls.shared.name) / 'source.mp4'
        ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=30:d=5', '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=5',
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(cls.source)])

    @classmethod
    def tearDownClass(cls):
        cls.shared.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        shutil.copy2(self.source, self.root / 'source.mp4')
        self.p = project_init(self.root / 'project.json', 'test')
        self.p['assets']['a'] = ingest(self.root, 'source.mp4', 'a')
        self.p['deliverables'] = [{'id': 'wide', 'sequence': 'main', 'width': 160, 'height': 90}]
        self.p['authorization'] = 'Synthetic local regression render'

    def tearDown(self):
        self.tmp.cleanup()

    def test_detected_pauses_belong_to_the_selected_recording_and_microphone(self):
        from fc_media import inspect_media
        ffmpeg(['-i', str(self.source), '-map', '0:v', '-map', '0:a', '-map', '0:a', '-c', 'copy', str(self.root / 'both.mp4')])
        asset = ingest(self.root, 'both.mp4', 'a', audio_index=2)
        self.p['assets']['a'] = asset
        self.p['sequences'] = [{'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': 150,
                                'clips': [{'asset': 'a', 'id': 'guest', 'source_in': 0, 'start': 0, 'duration': 150}]}]
        data = inspect_media(self.root, asset, self.root / 'analysis', thumbnails=1)
        self.assertEqual(data['audio_index'], 2)
        data['silences'] = [{'start': 1, 'end': 3}]
        manual = plan_silence_cuts(self.p, 'main', data['silences'])
        self.assertEqual(plan_silence_cuts(self.p, 'main', data), manual)
        with self.assertRaisesRegex(FrameCutError, 'recording'):
            plan_silence_cuts(self.p, 'main', {**data, 'source_hash': 'f' * 64})
        with self.assertRaisesRegex(FrameCutError, 'microphone'):
            plan_silence_cuts(self.p, 'main', {**data, 'audio_index': 1})
        del data['audio_index']
        with self.assertRaisesRegex(FrameCutError, 'microphone'):
            plan_silence_cuts(self.p, 'main', data)

    def styled(self, style):
        self.p['sequences'] = [{'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': 45, 'clips': [
            {'id': 'clip', 'asset': 'a', 'start': 0, 'duration': 30, 'source_in': 0},
            {'id': 'next', 'asset': 'a', 'start': 15, 'duration': 30, 'source_in': 61440, 'transition': 15, 'transition_style': style}]}]

    def test_wipe_and_slide_previews_match_the_render(self):
        from PIL import Image, ImageChops, ImageStat
        for style in ('wipe_left', 'slide_up'):
            self.styled(style)
            render(self.p, self.root, 'wide', style)
            preview_frame(self.p, self.root, 'wide', 21, style + '.png')
            ffmpeg(['-i', str(self.root / style / 'video.mp4'), '-vf', "select='eq(n,21)'", '-frames:v', '1', str(self.root / (style + '-decoded.png'))])
            with Image.open(self.root / (style + '.png')) as a, Image.open(self.root / (style + '-decoded.png')) as b:
                difference = ImageStat.Stat(ImageChops.difference(a.convert('L'), b.convert('L'))).mean[0]
            self.assertLess(difference, 8, style)

    def test_dip_to_black_reaches_black_mid_transition(self):
        from PIL import Image, ImageStat
        self.styled('dip_black')
        render(self.p, self.root, 'wide', 'dip')
        ffmpeg(['-i', str(self.root / 'dip/video.mp4'), '-vf', "select='eq(n,22)'", '-frames:v', '1', str(self.root / 'mid.png')])
        preview_frame(self.p, self.root, 'wide', 22, 'mid-preview.png')
        for name in ('mid.png', 'mid-preview.png'):
            with Image.open(self.root / name) as image:
                self.assertLess(ImageStat.Stat(image.convert('L')).mean[0], 40, name)

    def test_hard_cut_gets_an_audio_micro_fade(self):
        self.p['sequences'] = [{'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': 60, 'clips': [
            {'id': 'one', 'asset': 'a', 'start': 0, 'duration': 30, 'source_in': 0},
            {'id': 'two', 'asset': 'a', 'start': 30, 'duration': 30, 'source_in': 40960}]}]
        render(self.p, self.root, 'wide', 'cut')
        ffmpeg(['-i', str(self.root / 'cut/video.mp4'), '-vn', '-ac', '1', '-ar', '48000', '-f', 's16le', str(self.root / 'audio.pcm')])
        samples = array.array('h', (self.root / 'audio.pcm').read_bytes())
        rms = lambda values: math.sqrt(sum(v * v for v in values) / len(values))
        cut = 48000
        self.assertLess(rms(samples[cut - 48:cut + 48]), rms(samples[cut - 4800:cut - 2400]) * 0.6)

    def test_beat_grid_finds_tempo_and_phase(self):
        for bpm in (120, 96):
            path = self.root / f'click{bpm}.wav'
            click_track(path, bpm)
            grid = beat_grid(path, fps=30)
            self.assertAlmostEqual(grid['bpm'], bpm, delta=1.5)
            period = 60 / bpm
            for beat in grid['beats'][2:-2]:
                phase = (beat - 0.25) / period
                self.assertLess(abs(phase - round(phase)) * period, 0.03, (bpm, beat))
            self.assertEqual(grid['beat_frames'][3], round(grid['beats'][3] * 30))
            self.assertGreater(grid['confidence'], 0.6)

    def test_long_song_tempo_is_precise_and_steady(self):
        # 128.37 BPM over three minutes: a tempo rounded to whole hops would drift by a whole beat; the line fit must not.
        path = self.root / 'long.wav'
        click_track(path, 128.37, seconds=180, rate=11025, offset=0.4)
        grid = beat_grid(path, fps=25, accents=True)
        self.assertAlmostEqual(grid['bpm_precise'], 128.37, delta=0.02)
        period = 60 / 128.37
        late = [b for b in grid['beats'] if b > 170]
        for beat in late:
            phase = (beat - 0.4) / period
            self.assertLess(abs(phase - round(phase)) * period, 0.015, beat)
        self.assertLess(grid['drift']['max_ms'], 10)
        self.assertFalse([w for w in grid.get('warnings', []) if not w.startswith('downbeat_uncertain')], grid.get('warnings'))
        self.assertEqual(len(grid['accents']['ratio']), len(grid['beats']))

    def test_beats_carry_the_music_map(self):
        """Bars, sections and the tempo's kind come with the beats, so nobody has to count or measure again."""
        path = self.root / 'song.wav'
        band_track(path, 120, 40)
        grid = beat_grid(path)
        self.assertEqual((grid['tempo']['kind'], grid['meter']['beats_per_bar'], grid['meter']['confidence']), ('steady', 4, 'clear'))
        self.assertAlmostEqual(grid['bars'][1]['start'], 2.3, delta=0.03)
        self.assertTrue(grid['sections'])
        self.assertGreater(grid['confidence'], 0.6)

    def test_changing_tempo_has_no_single_grid(self):
        path = self.root / 'steps.wav'
        band_track(path, 100, 50, later=128)
        grid = beat_grid(path)
        self.assertEqual([round(s['bpm']) for s in grid['tempo']['segments']], [100, 128])
        self.assertNotIn('grid', grid)
        self.assertTrue(any(w.startswith('tempo_changes') for w in grid['warnings']))

    def test_known_bar_and_downbeat_are_used(self):
        path = self.root / 'waltz.wav'
        click_track(path, 120, seconds=20)
        grid = beat_grid(path, beats_per_bar=3, downbeat=0.75)
        self.assertEqual((grid['meter']['beats_per_bar'], grid['meter']['source']), (3, 'supplied'))
        self.assertAlmostEqual(grid['bars'][0]['start'], 0.75, delta=0.03)

    def test_supplied_tempo_click_and_accents(self):
        path = self.root / 'kick.wav'
        rate, seconds, bpm = 11025, 16, 100
        samples = array.array('h', [0]) * (rate * seconds)
        period = 60 / bpm
        for index in range(int((seconds - 0.5) / period)):
            start = int((0.3 + index * period) * rate)
            kick = index % 4 == 0  # a low thump on every bar, a high tick on the other beats
            for i in range(int(0.06 * rate)):
                f = 60 if kick else 3000
                samples[start + i] = int(18000 * math.exp(-i / (0.012 * rate)) * math.sin(2 * math.pi * f * i / rate))
        with wave.open(str(path), 'wb') as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(samples.tobytes())
        grid = beat_grid(path, bpm=100, accents=True)
        self.assertEqual(grid['bpm_precise'], 100.0)
        self.assertEqual(grid['grid']['source'], 'supplied tempo')
        self.assertAlmostEqual(grid['grid']['first_beat'], 0.3, delta=0.015)
        strong = grid['accents']['strong']
        self.assertTrue(strong and all((i - strong[0]) % 4 == 0 for i in strong), strong)
        out = self.root / 'checks' / 'click.wav'
        first, step = grid['grid']['first_beat'], grid['grid']['period']
        info = write_click(path, out, [first + k * step for k in range(10)], 16, accent_every=4)
        self.assertEqual(info['clicks'], 10)
        with wave.open(str(out)) as w:
            self.assertEqual(w.getframerate(), 22050)
            self.assertAlmostEqual(w.getnframes() / 22050, 16, delta=0.1)
        with self.assertRaises(FrameCutError):
            beat_grid(path, bpm=500)

    def test_beat_grid_flags_music_without_a_pulse(self):
        ffmpeg(['-f', 'lavfi', '-i', 'sine=frequency=440:duration=8', str(self.root / 'tone.wav')])
        grid = beat_grid(self.root / 'tone.wav')
        self.assertLess(grid['confidence'], 0.3)
        self.assertTrue(grid['warnings'][0].startswith('low_confidence'))


def with_music(seconds=20):
    p = synthetic()
    p['assets']['m'] = {'path': 'm.wav', 'sha256': 'b' * 64, 'kind': 'audio',
                        'probe': {'time_base': '1/48000', 'clock': {'num': 1, 'den': 48000}, 'start_pts': 0, 'duration': seconds, 'has_audio': True}}
    return p


class Backtime(unittest.TestCase):
    """Back-timing (owner OK 2026-12-03): the track's real ending lands on the chosen frame; the head is cut instead."""

    def test_ending_lands_on_the_last_frame(self):
        p = with_music(20)
        plan = plan_music_backtime(p, 'main', 'm', ending=18.5)
        e = plan['event']
        self.assertEqual((e['start'], e['duration']), (0, 300))
        # Track time played on the last frame boundary = head + 10 s = the ending.
        self.assertAlmostEqual(e['source_in'] / 48000 + 300 / 30, 18.5, places=4)
        self.assertAlmostEqual(plan['head_cut_seconds'], 8.5, places=4)
        self.assertNotIn('fade', e)  # the ending never fades
        self.assertEqual(e['keyframes']['gain_db'][-1], {'frame': 15, 'value': 0})  # 0.5 s ramp on an off-beat entry
        self.assertTrue(any(w.startswith('entry_not_on_beat') for w in plan['warnings']))
        validate(apply_operations(p, plan['operations'])[0])

    def test_entry_moves_to_the_next_beat_keeping_its_attack(self):
        p = with_music(20)
        beats = {'beats': [i * 0.5 + 0.25 for i in range(40)]}
        plan = plan_music_backtime(p, 'main', 'm', ending=18.5, beats=beats)
        head = plan['head_cut_seconds']
        self.assertEqual(plan['entry_beat_seconds'], 8.75)
        self.assertTrue(8.75 - 1 / 30 < head <= 8.75)  # at most one frame before the beat
        self.assertAlmostEqual(head + (300 - plan['entry_frame']) / 30, 18.5, places=4)
        self.assertEqual(plan['fade_in_frames'], 3)

    def test_backtime_preserves_the_sound_offset_inside_a_camera_tick(self):
        from fractions import Fraction
        from fc_core import span_seconds
        p = with_music()
        asset = p['assets']['m']
        asset['probe'].update(time_base='1/25', start_pts=35, clock={'num': 1, 'den': 25})
        for accent in (8.023, 8.0 + 1 / 3):
            plan = plan_music_backtime(p, 'main', 'm', ending=9.6, end_frame=240, land_at=accent)
            e = plan['event']
            offset = span_seconds(asset, e, Fraction(30))[0]
            self.assertAlmostEqual(float(offset), accent - 8, places=9)
            self.assertAlmostEqual(plan['head_cut_seconds'], float(offset), places=9)
            validate(apply_operations(p, plan['operations'])[0])

    def test_entry_moves_to_a_bar_when_the_bars_are_known(self):
        p = with_music(20)
        beats = {'beats': [i * 0.5 + 0.25 for i in range(40)], 'meter': {'confidence': 'clear'}, 'bars': [{'start': i * 2 + 0.75} for i in range(9)]}
        plan = plan_music_backtime(p, 'main', 'm', ending=18.5, beats=beats)
        self.assertEqual(plan['entry_beat_seconds'], 8.75)
        beats['bars'] = [{'start': i * 2 + 0.25} for i in range(9)]
        self.assertEqual(plan_music_backtime(p, 'main', 'm', ending=18.5, beats=beats)['entry_beat_seconds'], 10.25)
        beats['meter']['confidence'] = 'uncertain'
        self.assertEqual(plan_music_backtime(p, 'main', 'm', ending=18.5, beats=beats)['entry_beat_seconds'], 8.75)

    def test_short_track_starts_late_and_says_so(self):
        p = with_music(6)
        plan = plan_music_backtime(p, 'main', 'm', ending=6)
        self.assertEqual(plan['entry_frame'], 120)
        self.assertEqual(plan['fade_in_frames'], 0)
        self.assertTrue(any(w.startswith('music_shorter_than_slot') for w in plan['warnings']))

    def test_land_at_a_hit_lets_the_tail_ring_into_the_rest(self):
        p = with_music(20)
        plan = plan_music_backtime(p, 'main', 'm', ending=18.5, end_frame=240, land_at=17.5)
        self.assertEqual(plan['event']['start'] + plan['event']['duration'], 270)
        self.assertAlmostEqual(plan['head_cut_seconds'] + 240 / 30, 17.5, places=4)

    def test_backtime_does_not_ask_for_aac_padding_or_cut_off_the_last_note(self):
        p = with_music(3)
        padded = plan_music_backtime(p, 'main', 'm', ending=3.0032)
        self.assertEqual((padded['entry_frame'], padded['track_ending_seconds']), (210, 3))
        for end in (48, 240):  # Both a cut head and a slot longer than the song.
            plan = plan_music_backtime(p, 'main', 'm', ending=3.0032, end_frame=end, land_at=2.747)
            event = plan['event']
            hit = event['start'] + (2.747 - event['source_in'] / 48000) * 30
            self.assertEqual(math.floor(hit), end)
            self.assertAlmostEqual(event['source_in'] / 48000 + event['duration'] / 30, 3)
            self.assertTrue(any(w.startswith('tail_to_frame') for w in plan['warnings']))
            if end == 240:
                self.assertTrue(any(f'to {event["start"]};' in w for w in plan['warnings']))

    def test_short_slot_fits_the_default_fade_but_reports_an_impossible_request(self):
        p = with_music(4)
        for frames in (1, 3, 10):
            plan = plan_music_backtime(p, 'main', 'm', ending=4, start_frame=300 - frames)
            self.assertLess(plan['fade_in_frames'], frames)
            self.assertEqual(plan['event']['duration'], frames)
            with self.assertRaisesRegex(FrameCutError, 'fade-in'):
                plan_music_backtime(p, 'main', 'm', ending=4, start_frame=300 - frames, fade_in_frames=frames)

    def test_end_detection_includes_the_partial_last_block(self):
        from unittest.mock import patch
        with patch('fc_media.probe', return_value={'duration': .1}), patch('fc_editor._decode', return_value=[0] * 220 + [12000] * 54):
            self.assertAlmostEqual(audible_end('ending.wav'), 274 / 11025, places=4)

    def test_ending_is_after_the_first_decode_window_even_with_silence_at_the_tail(self):
        with tempfile.TemporaryDirectory() as temp:
            file = Path(temp) / 'encore.wav'
            with wave.open(str(file), 'wb') as stream:
                stream.setparams((1, 2, 11025, 0, 'NONE', 'not compressed'))
                sound = array.array('h', [0]) * (5 * 11025)
                sound[30000:31920] = array.array('h', [9000, -9000]) * 960
                stream.writeframes(sound.tobytes())
            self.assertAlmostEqual(audible_end(file, max_seconds=1), 31920 / 11025, delta=.011)

    def test_the_last_note_uses_the_selected_sound_on_the_picture_clock(self):
        from fc_core import file_hash
        from fc_editor import music_end
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ffmpeg(['-f', 'lavfi', '-i', 'color=s=64x64:r=25:d=16', '-f', 'lavfi', '-i', 'sine=d=4',
                    '-itsoffset', '0.75', '-f', 'lavfi', '-i', 'sine=d=10', '-map', '0:v', '-map', '1:a', '-map', '2:a',
                    '-c:v', 'libx264', '-c:a', 'pcm_s16le', str(root / 'concert.mov')])
            a = ingest(root, 'concert.mov', 'a', audio_index=1)
            b = ingest(root, 'concert.mov', 'b', audio_index=2)
            self.assertAlmostEqual(music_end(root, a, -50), 4, delta=.011)
            self.assertAlmostEqual(music_end(root, b, -50), 10.75, delta=.011)
            self.assertAlmostEqual(music_end(root, b, -50, max_seconds=3), 10.75, delta=.011)
            ffmpeg(['-f', 'lavfi', '-i', 'sine=d=8', str(root / 'voice.wav')])
            b['voice'] = {'path': 'voice.wav', 'sha256': file_hash(root / 'voice.wav')}
            self.assertAlmostEqual(music_end(root, b, -50, max_seconds=3), 8.75, delta=.011)

    def test_replaces_its_own_event_and_flags_other_music(self):
        p = with_music(20)
        p['sequences'][0]['audio'] = [{'id': 'music', 'asset': 'm', 'start': 0, 'duration': 30, 'bus': 'music'},
                                      {'id': 'bed', 'asset': 'm', 'start': 100, 'duration': 30, 'bus': 'music'}]
        plan = plan_music_backtime(p, 'main', 'm', ending=18.5)
        self.assertEqual([a['id'] for a in plan['operations'][0]['value']], ['bed', 'music'])
        self.assertTrue(any(w.startswith('music_overlap: bed') for w in plan['warnings']))

    def test_warn_when_a_shot_already_plays_music_even_with_an_empty_audio_lane(self):
        p = with_music()
        shot = p['sequences'][0]['clips'][0]
        shot['bus'] = 'music'
        def warnings():
            return [w.split()[1] for w in plan_music_backtime(p, 'main', 'm', 18)['warnings'] if w.startswith('music_overlap:')]
        self.assertEqual(warnings(), ['take'])
        shot['mute'] = True
        self.assertEqual(warnings(), [])
        shot.update(mute=False, freeze=True)
        self.assertEqual(warnings(), [])


class DenseFrames(unittest.TestCase):
    """Dense QA frames (owner OK 2026-12-03): a 0.5 s grid plus every frame within 0.5 s of each join."""

    def test_frames_surround_visible_insert_edges_and_ignore_a_hidden_join(self):
        seq = {'fps': {'num': 25, 'den': 1}, 'duration': 300, 'clips': [
            {'id': 'one', 'start': 0, 'duration': 150}, {'id': 'two', 'start': 150, 'duration': 150}],
            'overlays': [
                {'id': 'cover', 'anchor': {'clip': 'one', 'offset': 114}, 'duration': 73, 'rect': [0, 0, 1, 1]},
                {'id': 'detail', 'start': 132, 'duration': 1, 'rect': [0, 0, 1, 1]},
                {'id': 'inset', 'start': 240, 'duration': 20, 'rect': [0, 0, .5, .5]},
                {'id': 'title', 'start': 35, 'duration': 30, 'rect': [0, 0, 1, 1], 'alpha': 'straight'}]}
        plan = frame_plan(seq)
        cuts = [(m['frame'], m['clip']) for w in plan['windows'] for m in w['marks'] if m['kind'] == 'cut']
        self.assertEqual(cuts, [(114, 'cover'), (132, 'detail'), (133, 'cover'), (187, 'two')])
        for at, _ in cuts:
            self.assertTrue(set(range(at - 12, at + 13)) <= set(plan['frames']))
            self.assertIn(at, frame_plan(seq, step=8)['frames'])

    def test_a_transition_cut_short_by_an_insert_ends_at_its_last_visible_frame(self):
        seq = {'fps': {'num': 25, 'den': 1}, 'duration': 200, 'clips': [
            {'id': 'one', 'start': 0, 'duration': 110}, {'id': 'two', 'start': 90, 'duration': 110, 'transition': 20}],
            'overlays': [{'id': 'cover', 'start': 98, 'duration': 20, 'rect': [0, 0, 1, 1]}]}
        marks = [m for w in frame_plan(seq)['windows'] for m in w['marks']]
        self.assertEqual([(m['kind'], m['frame'], m['last']) for m in marks[1:-1]],
                         [('transition', 90, 97), ('cut', 98, 98), ('cut', 118, 118)])

    def test_plan_covers_grid_and_every_frame_around_joins(self):
        seq = {'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': 150, 'clips': [
            {'id': 'a', 'start': 0, 'duration': 60}, {'id': 'b', 'start': 60, 'duration': 45},
            {'id': 'c', 'start': 95, 'duration': 55, 'transition': 10}]}
        plan = frame_plan(seq)
        self.assertEqual(plan['grid'][:3], [0, 15, 30])
        self.assertEqual(plan['grid'][-1], 149)
        kinds = [[m['kind'] for m in w['marks']] for w in plan['windows']]
        self.assertEqual(kinds, [['opening'], ['cut'], ['transition'], ['ending']])
        cut = plan['windows'][1]
        self.assertEqual((cut['from'], cut['to']), (45, 75))
        self.assertEqual(cut['frames'], list(range(45, 76)))
        self.assertEqual((plan['windows'][2]['from'], plan['windows'][2]['to']), (80, 119))

    def test_frames_come_from_the_render_in_order(self):
        from PIL import Image, ImageChops, ImageStat
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=30:d=5', '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=5',
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(root / 'source.mp4')])
        p = project_init(root / 'project.json', 'test')
        p['assets']['a'] = ingest(root, 'source.mp4', 'a')
        p['deliverables'] = [{'id': 'wide', 'sequence': 'main', 'width': 160, 'height': 90}]
        p['authorization'] = 'Synthetic local regression render'
        p['sequences'] = [{'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': 60, 'clips': [
            {'id': 'one', 'asset': 'a', 'start': 0, 'duration': 30, 'source_in': 0},
            {'id': 'two', 'asset': 'a', 'start': 30, 'duration': 30, 'source_in': 61440}]}]
        render(p, root, 'wide', 'r1')
        result = qa_frames(p, root, 'r1', 'qa1')
        manifest = json.loads((root / 'qa1/qa-frames.json').read_text())
        self.assertEqual(result['frames'], 60)  # 2 s film: every frame sits in a window
        self.assertTrue(all((root / 'qa1' / s).is_file() for s in manifest['grid']['sheets']))
        def gap(n):  # mean difference between the extracted f000030 and decoded frame n
            ffmpeg(['-i', str(root / 'r1/video.mp4'), '-vf', f"select='eq(n,{n})'", '-frames:v', '1', str(root / f'n{n}.png')])
            with Image.open(root / 'qa1/frames/f000030.jpg') as a, Image.open(root / f'n{n}.png') as b:
                return ImageStat.Stat(ImageChops.difference(a.convert('L'), b.convert('L'))).mean[0]
        self.assertLess(gap(30), min(gap(29), gap(31)))  # the first frame after the cut, not a neighbour
        with self.assertRaises(FrameCutError):
            qa_frames(p, root, 'r1', 'qa1')

    def test_audible_end_skips_trailing_silence(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / 'tail.wav'
        ffmpeg(['-f', 'lavfi', '-i', 'sine=frequency=440:duration=3', '-af', 'apad=pad_dur=2', str(path)])
        self.assertAlmostEqual(audible_end(path), 3.0, delta=0.02)


if __name__ == '__main__':
    unittest.main()
