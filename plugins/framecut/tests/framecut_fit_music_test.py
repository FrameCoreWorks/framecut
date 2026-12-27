"""A song cut to a length: whole bars left out or repeated where it resembles itself, its own beginning and ending kept."""
import array
import json
import math
import subprocess
import sys
import tempfile
import unittest
import wave
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent / 'skills/framecut/assets/framecut'
sys.path[:0] = [str(ENGINE), str(HERE)]
from fc_media import ffmpeg, ingest  # noqa: E402
from framecut import export_edit, project_init  # noqa: E402
from fc_core import FrameCutError, apply_operations  # noqa: E402
from fc_editor import audible_end  # noqa: E402
from fc_fit import joins, plan_fit  # noqa: E402
from framecut_music_map_test import RATE, hits  # noqa: E402
from music_map import music_map  # noqa: E402

BEAT = .5          # 120 BPM, a bar is 2 s, the chord cycle of four bars 8 s


def write_song(path, bars=20, start=.4):
    """Drums and a four-bar chord cycle; two bars of chords alone at the front, and one last long low chord as the ending."""
    sound = hits()
    track = array.array('f', [0]) * int((start + bars * 4 * BEAT + 3) * RATE)

    def put(at, notes, level=1):
        first = int(at * RATE)
        for i, v in enumerate(notes[:len(track) - first], first):
            track[i] += v * level
    for k in range(bars * 4):
        bar, place = divmod(k, 4)
        at = start + k * BEAT
        if place == 0:
            put(at, sound['chords'][bar % 4])
        put(at, sound['kick' if place in (0, 2) else 'snare'], 1 if bar >= 2 else .3)
        put(at + BEAT / 2, sound['hat'])
    put(start + bars * 4 * BEAT, [.5 * math.exp(-2.5 * i / RATE) * math.sin(2 * math.pi * 110 * i / RATE) for i in range(int(2.5 * RATE))])
    peak = max(map(abs, track))
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
        w.writeframes(array.array('h', (int(26000 * v / peak) for v in track)).tobytes())
    return [start + k * BEAT for k in range(bars * 4 + 1)]


def cli(*args):
    done = subprocess.run([sys.executable, str(ENGINE / 'framecut.py'), *map(str, args)], text=True, capture_output=True)
    return done.returncode, json.loads(done.stdout or done.stderr)


class FitMusic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.root = Path(cls.folder.name)
        cls.beats = write_song(cls.root / 'song.wav')
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=gray:s=64x64:r=30:d=70', '-c:v', 'libx264', str(cls.root / 'grey.mp4')], check=True)
        cls.project = project_init(cls.root / 'project.json', 'fit')
        for name, file in (('grey', 'grey.mp4'), ('song', 'song.wav')):
            cls.project['assets'][name] = ingest(cls.root, file, name)
        cls.project['sequences'] = [{'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': 1800,
                                     'clips': [{'id': 'g', 'asset': 'grey', 'start': 0, 'duration': 1800, 'source_in': 0}], 'audio': []}]
        cls.project['deliverables'] = [{'id': 'wide', 'sequence': 'main', 'width': 64, 'height': 64}]
        (cls.root / 'project.json').write_text(json.dumps(cls.project))
        cls.ending = audible_end(cls.root / 'song.wav')
        cls.grid = music_map(cls.root / 'song.wav')

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def plan(self, seconds, project=None, grid=None, **more):
        return plan_fit(project or self.project, 'main', 'song', self.root / 'song.wav', self.ending, grid or self.grid, 0, round(seconds * 30), **more)

    def pieces(self, plan):
        """(timeline start, timeline end, song start, song end) in seconds."""
        rows = []
        for e in plan['operations'][0]['value']:
            tick = Fraction(self.project['assets']['song']['probe']['time_base'])
            rest = e.get('source_remainder', {'num': 0, 'den': 1})
            begin = float(e['source_in'] * tick + Fraction(rest['num'], rest['den']))
            speed = plan['speed_percent'] / 100
            rows.append((e['start'] / 30, (e['start'] + e['duration']) / 30, begin, begin + e['duration'] / 30 * speed))
        return rows

    def test_a_shorter_song_keeps_its_beginning_and_its_real_ending(self):
        plan = self.plan(26)
        rows = self.pieces(plan)
        self.assertGreaterEqual(len(plan['joins']), 1)
        self.assertEqual(rows[0][2], 0)
        self.assertAlmostEqual(rows[-1][3], self.ending, delta=.06)
        self.assertAlmostEqual(rows[-1][1], 26, delta=.75)

    def test_joins_leave_out_whole_cycles_of_the_chords(self):
        for join in self.plan(26)['joins']:
            self.assertEqual(join['bars'] % 4, 0, join)
            self.assertEqual(join['verdict'], 'clean')

    def test_tied_join_scores_keep_the_same_order_and_avoid_the_lyric_in_both_directions(self):
        beats = [k / 2 for k in range(34)]
        rows = [(None, [0.] * 6)] * len(beats)
        for longer, first in ((False, [(13, 17), (17, 21), (21, 25), (8, 12)]),
                              (True, [(17, 13), (21, 17), (25, 21), (12, 8)])):
            edges = joins(rows, beats, 4, 1, [(4.45, 4.55)], longer)
            self.assertEqual([e[2:] for e in edges[:4]], first)
            self.assertEqual([abs(j - i) for _, _, i, j in edges], [n for n in range(4, 17, 2) for _ in range(2 if n == 16 else 4)])
            self.assertTrue(all((j < i) == longer for _, _, i, j in edges))
            self.assertTrue(all(cost >= .35 for cost, _, i, j in edges if 9 in (i, j)))

    def test_a_longer_song_repeats_bars_and_still_ends_itself(self):
        plan = self.plan(58)
        self.assertTrue(plan['joins'] and all(j['bars'] < 0 for j in plan['joins']))
        self.assertAlmostEqual(self.pieces(plan)[-1][3], self.ending, delta=.06)

    def test_the_beat_goes_on_evenly_through_every_join(self):
        for seconds in (26, 58):
            plan = self.plan(seconds)
            speed, heard = plan['speed_percent'] / 100, []
            for begin, end, at, stop in self.pieces(plan):
                heard += [begin + (b - at) / speed for b in self.beats[:-1] if at <= b < stop - .01]
            heard.sort()
            for a, b in zip(heard, heard[1:]):
                self.assertAlmostEqual(b - a, BEAT / speed, delta=.012)

    def test_an_almost_right_length_only_changes_the_speed(self):
        plan = self.plan(self.ending / 1.01)
        self.assertEqual(plan['joins'], [])
        self.assertAlmostEqual(plan['speed_percent'], 101, delta=.1)

    def test_rounding_the_rate_cannot_take_the_last_frame_of_a_song(self):
        from fc_core import span_seconds
        p = json.loads(json.dumps(self.project))
        seq = p['sequences'][0]
        seq.update(fps={'num': 25, 'den': 1}, duration=1600)
        seq['clips'][0]['duration'] = 1600
        asset = p['assets']['song']
        asset['probe']['duration'] = 12.4
        # At 98.4127% the end would pass the file boundary by just 0.2 microseconds.
        # Also exercise an early ending, where 317 frames cannot fit the speed limit.
        for slot, length in [(315, 315), (400, 316)]:
            plan = plan_fit(p, 'main', 'song', self.root / 'song.wav', 12.4, self.grid, start_frame=9, end_frame=slot + 9, most=0)
            event, = plan['operations'][0]['value']
            self.assertEqual((event['start'], event['duration']), (9, length))
            self.assertEqual(sum(span_seconds(asset, event, Fraction(25))), Fraction(62, 5))
            self.assertAlmostEqual(plan['ends_early_seconds'], (slot - length) / 25)
            self.assertLessEqual(abs(plan['speed_percent'] - 100), 2)

    def test_report_when_zero_stretch_leaves_no_room_for_the_last_fraction_of_a_frame(self):
        p = json.loads(json.dumps(self.project))
        p['assets']['song']['probe']['duration'] = 12.41
        plan = plan_fit(p, 'main', 'song', self.root / 'song.wav', 12.41, self.grid, end_frame=380, most=0, stretch=0)
        self.assertEqual(plan['speed_percent'], 100)
        self.assertEqual(plan['operations'][0]['value'][0]['duration'], 372)
        self.assertTrue(any(w.startswith('tail_clipped:') and '10.0 ms' in w for w in plan['warnings']))

    def test_splice_clocks_keep_the_last_source_sample_even_on_coarse_camera_ticks(self):
        from fc_core import span_seconds
        p = json.loads(json.dumps(self.project))
        asset = p['assets']['song']
        asset['probe'].update(duration=self.ending, time_base='1/25', start_pts=14, clock={'num': 1, 'den': 25})
        for seconds in (26, 58):
            plan = self.plan(seconds, p)
            self.assertGreaterEqual(len(plan['joins']), 1)
            tail = plan['operations'][0]['value'][-1]
            self.assertAlmostEqual(float(sum(span_seconds(asset, tail, Fraction(30)))), self.ending, places=6)

    def test_a_partial_map_limits_join_search_but_the_song_keeps_its_ending(self):
        import fc_fit
        from unittest.mock import patch
        grid = {**self.grid, 'beats': [b for b in self.grid['beats'] if b < 30], 'analyzed_seconds': 30}
        with patch('fc_fit.portraits', wraps=fc_fit.portraits) as details, patch('fc_fit._floats', wraps=fc_fit._floats) as attacks:
            plan = self.plan(34, grid=grid)
        self.assertTrue(plan['joins'])
        self.assertEqual((details.call_args.args[-1], attacks.call_args.args[-1]), (31, 31))
        self.assertTrue(any(w.startswith('partial_map:') for w in plan['warnings']))
        self.assertAlmostEqual(self.pieces(plan)[-1][3], self.ending, delta=.06)

    def test_no_second_analysis_when_no_join_can_win(self):
        from unittest.mock import MagicMock, patch
        window = MagicMock()
        uncut = plan_fit(self.project, 'main', 'song', window, self.ending, self.grid, 0, round(self.ending * 30))
        self.assertEqual(uncut['joins'], [])
        window.__enter__.assert_not_called()
        with patch('fc_fit.portraits', side_effect=AssertionError('unnecessary decode')):
            for factor in (1.019, .981):
                self.assertEqual(self.plan(self.ending / factor)['joins'], [])
            self.assertEqual(self.plan(50, most=0)['joins'], [])
            with self.assertRaisesRegex(FrameCutError, 'backtime-music'):
                self.plan(20, most=0)
            with self.assertRaisesRegex(FrameCutError, 'after the last mapped beat'):
                self.plan(10, grid={**self.grid, 'beats': self.grid['beats'][:40]})

    def test_no_speed_change_when_the_editor_forbids_it(self):
        plan = self.plan(26, stretch=0)
        self.assertEqual(plan['speed_percent'], 100)
        self.assertNotIn('speed_curve', plan['operations'][0]['value'][0])

    def test_a_join_does_not_cut_a_sung_word(self):
        free = self.plan(26)['joins'][0]
        project = json.loads(json.dumps(self.project))
        words = [{'id': f'w{round(t * 100)}', 'text': 'la', 'start': t - .2, 'end': t + .2} for t in (free['leaves'], free['enters'])]
        project['analyses']['song'] = {'source_hash': project['assets']['song']['sha256'], 'words': words}
        for join in self.plan(26, project)['joins']:
            for word in words:
                self.assertFalse(word['start'] + .03 < join['leaves'] < word['end'] - .03 or word['start'] + .03 < join['enters'] < word['end'] - .03, join)

    def test_the_whole_blend_clears_the_vocal_or_calls_for_a_listen(self):
        plain = self.plan(26)
        out, incoming = self.pieces(plain)
        project = json.loads(json.dumps(self.project))
        analysis = {'source_hash': project['assets']['song']['sha256']}
        project['analyses']['song'] = analysis
        # Both beats are clear. Only the incoming side of the fade touches a syllable.
        word = {'id': 'w1', 'text': 'home', 'start': incoming[2] + .004, 'end': incoming[2] + .024}
        analysis['words'] = [word]
        moved = self.plan(26, project)
        first, second = self.pieces(moved)
        self.assertNotEqual(moved['joins'][0]['shift_frames'], 0)
        self.assertAlmostEqual(second[3], incoming[3], places=4)
        self.assertAlmostEqual(first[3] - out[3], second[2] - incoming[2], places=4)
        overlap = (first[1] - second[0]) * moved['speed_percent'] / 100
        self.assertTrue(second[2] + overlap <= word['start'] or second[2] >= word['end'])
        analysis['words'] = [{**word, 'start': 0, 'end': self.ending}]
        held = self.plan(26, project)
        self.assertEqual(held['joins'][0]['timed_words'], ['home'])
        self.assertNotEqual(held['joins'][0]['verdict'], 'clean')
        self.assertTrue(any(w.startswith('vocal_join:') for w in held['warnings']))

    def test_a_song_without_a_beat_is_refused_with_the_other_way(self):
        with self.assertRaisesRegex(FrameCutError, 'backtime-music'):
            self.plan(26, grid={**self.grid, 'beats': []})

    def test_a_length_the_song_cannot_give_is_said_with_the_nearest_it_can(self):
        plan = self.plan(39)
        self.assertIn('weak_join', plan['warnings'][0])
        self.assertTrue(any(abs(s - (self.ending - 8)) < .1 for s in plan['clean_lengths_seconds']), plan['clean_lengths_seconds'])
        self.assertNotIn('clean_lengths_seconds', self.plan(26))

    def test_a_second_run_replaces_the_first(self):
        project = apply_operations(self.project, self.plan(26)['operations'])
        project = project[0] if isinstance(project, tuple) else project
        plan = self.plan(self.ending, project)
        self.assertEqual([e['id'] for e in plan['operations'][0]['value']], ['music'])
        self.assertEqual(plan['warnings'], [])

    def test_changing_the_recording_or_the_kind_of_ending_replaces_the_whole_fit(self):
        from fc_editor import plan_music_backtime
        first = self.plan(26, event_id='song-A')
        self.assertGreater(len(first['events']), 1)
        p, _ = apply_operations(self.project, first['operations'])
        p['assets']['alternate'] = dict(p['assets']['song'])
        p['sequences'][0]['audio'].append({'id': 'song-A-88', 'asset': 'song', 'start': 1200, 'duration': 90, 'bus': 'music'})
        refit = plan_fit(p, 'main', 'alternate', self.root / 'song.wav', self.ending, self.grid, end_frame=780, event_id='song-A')
        ending = plan_music_backtime(p, 'main', 'song', self.ending, end_frame=780, event_id='song-A')
        for plan, names in [(refit, refit['events']), (ending, ['song-A'])]:
            self.assertEqual([e['id'] for e in plan['operations'][0]['value']], ['song-A-88', *names])
            self.assertEqual(plan['replaced'], first['events'])
        self.assertEqual([e['id'] for e in p['sequences'][0]['audio']], [*first['events'], 'song-A-88'])

    def test_do_not_erase_a_numbered_sound_or_guess_which_cue_to_replace(self):
        sting = {'id': 'music-2', 'asset': 'song', 'start': 900, 'duration': 90, 'bus': 'sfx'}
        p, _ = apply_operations(self.project, [{'op': 'set_audio', 'sequence': 'main', 'value': [sting]}])
        self.assertEqual(self.plan(self.ending, p)['operations'][0]['value'][0], sting)
        with self.assertRaisesRegex(FrameCutError, 'music-2.*--id'):
            self.plan(26, p)
        self.assertEqual(self.plan(26, p, event_id='overture')['operations'][0]['value'][0], sting)

    def test_a_numbered_music_cue_separate_from_the_blend_is_not_part_of_the_fit(self):
        from fc_editor import plan_music_backtime
        p, _ = apply_operations(self.project, self.plan(26)['operations'])
        events = p['sequences'][0]['audio']
        events[1]['start'] += 60
        for plan in (self.plan(self.ending, p), plan_music_backtime(p, 'main', 'song', self.ending)):
            self.assertEqual(plan['operations'][0]['value'][:-1], events[1:])

    def test_recognise_only_a_continuous_chain_of_fitted_crossfades(self):
        from fc_music import previous_music
        first = dict(id='bed', asset='song', start=0, duration=480, bus='music',
                     keyframes={'gain_db': [{'frame': 478, 'value': 0}, {'frame': 480, 'value': -40}]})
        second = dict(id='bed-2', asset='song', start=478, duration=200, bus='music', fade=1001 / 30000)
        third = {**second, 'id': 'bed-3', 'start': 676}
        seq = {'fps': {'num': 60000, 'den': 1001}, 'audio': [third, first, second]}
        self.assertEqual(previous_music(seq, 'bed'), ([], ['bed', 'bed-2', 'bed-3']))
        for change in ({'bus': 'sfx'}, {'asset': 'other'}, {'fade': .25}, {'id': 'bed-7'}):
            seq['audio'] = [first, {**second, **change}, third]
            self.assertEqual(previous_music(seq, 'bed'), (seq['audio'][1:], ['bed']))

    def test_both_plans_check_music_at_its_anchor_and_ignore_the_muted_take(self):
        from fc_editor import plan_music_backtime
        bed = {'asset': 'song', 'duration': 60, 'bus': 'music'}
        rooms = [{**bed, 'id': 'early', 'anchor': {'clip': 'g', 'offset': 60}},
                 {**bed, 'id': 'late', 'anchor': {'clip': 'g', 'offset': 1440}},
                 {**bed, 'id': 'muted', 'start': 0, 'duration': 1000, 'mute': True}]
        p, _ = apply_operations(self.project, [{'op': 'set_audio', 'sequence': 'main', 'value': rooms}])
        for plan, name in ((self.plan(26, p), 'early'),
                           (plan_music_backtime(p, 'main', 'song', self.ending, start_frame=120), 'late')):
            self.assertEqual([w.split()[1] for w in plan['warnings'] if w.startswith('music_overlap:')], [name])

    def test_music_that_ends_early_leaves_room_for_the_next_cue(self):
        next_cue = {'id': 'next', 'asset': 'song', 'bus': 'music', 'start': 1500, 'duration': 120}
        p, _ = apply_operations(self.project, [{'op': 'set_audio', 'sequence': 'main', 'value': [next_cue]}])
        plan = self.plan(58, p, most=0)
        self.assertGreater(plan['ends_early_seconds'], 10)
        self.assertFalse(any('music_overlap' in w for w in plan['warnings']))

    def test_late_join_reel_matches_the_full_mix_on_a_fractional_clock(self):
        import copy
        from unittest.mock import patch
        from fc_fit import write_joins
        from fc_render import Cache, soundtrack
        p = copy.deepcopy(self.project)
        seq = p['sequences'][0]
        seq['fps'] = {'num': 30000, 'den': 1001}
        plan = plan_fit(p, 'main', 'song', self.root / 'song.wav', self.ending, self.grid, 427, 1206)
        self.assertTrue(plan['joins'])
        saved = copy.deepcopy(plan)
        cache = Cache(self.root, 'hear', {}, 120)
        out = self.root / 'late.wav'
        with patch('fc_render.soundtrack', wraps=soundtrack) as render:
            write_joins(self.root, p, plan, cache, out)
        excerpt = render.call_args.args[2]
        self.assertLess(excerpt['audio'][0]['start'], 427)
        self.assertLess(excerpt['duration'], seq['duration'])
        self.assertEqual(plan, saved)
        full = soundtrack(self.root, p, dict(seq, clips=[], audio=plan['operations'][0]['value']), {}, cache)
        with wave.open(str(full), 'rb') as source, wave.open(str(out), 'rb') as reel:
            rate = source.getframerate()
            for join in plan['joins']:
                source.setpos(int(Fraction(join['frame'] * 1001, 30000) * rate) - 4 * rate)
                self.assertEqual(reel.readframes(8 * rate), source.readframes(8 * rate))
                self.assertFalse(any(reel.readframes(rate // 2)))

    def test_from_the_command_line_with_the_joins_to_listen_to(self):
        self.assertEqual(cli('beats', self.root / 'project.json', '--asset', 'song', '--out', 'beats.json')[0], 0)
        song = self.root / next(a['path'] for n, a in json.loads((self.root / 'project.json').read_text())['assets'].items() if n == 'song')
        original = song.read_bytes()
        song.write_bytes(original + b'changed')
        code, told = cli('beats', self.root / 'project.json', '--asset', 'song', '--out', 'changed.json')
        self.assertNotEqual(code, 0)
        self.assertIn('stale_source', json.dumps(told))
        self.assertFalse((self.root / 'changed.json').exists())
        song.write_bytes(original)
        code, told = cli('fit-music', self.root / 'project.json', '--sequence', 'main', '--asset', 'song', '--beats', 'beats.json', '--end-frame', 780,
                         '--out', 'fit.json', '--ops-out', 'fit-ops.json', '--joins-out', 'joins.wav')
        self.assertEqual(code, 0, told)
        with wave.open(str(self.root / 'joins.wav')) as w:
            sound = array.array('h' if w.getsampwidth() == 2 else 'i')
            raw = w.readframes(w.getnframes())
            seconds = w.getnframes() / w.getframerate()
        self.assertAlmostEqual(seconds, sum(8.5 for _ in told['joins']), delta=2.5)
        self.assertTrue(any(raw))
        from framecut import dry_run_command
        self.assertEqual(told['next'], dry_run_command((self.root / 'project.json').resolve(), self.project['revision'], 'fit-ops.json', 'fit music'))
        self.assertIn('joins.wav', told['review'])
        code, made = cli('apply', self.root / 'project.json', '--ops', self.root / 'fit-ops.json', '--base-revision', self.project['revision'], '--reason', 'music')
        self.assertEqual(code, 0, made)

    def test_a_fit_without_joins_offers_a_dry_run_and_no_phantom_audition(self):
        import io
        import shlex
        from contextlib import redirect_stdout
        from unittest.mock import patch
        from framecut import main
        path = self.root / "band's edit.json"
        original = json.dumps(self.project)
        path.write_text(original)
        self.assertEqual(cli('beats', path, '--asset', 'song', '--out', 'grid.json')[0], 0)
        with redirect_stdout(io.StringIO()) as out, patch('sys.platform', 'linux'):
            self.assertEqual(main(['fit-music', str(path), '--sequence', 'main', '--asset', 'song', '--beats', 'grid.json',
                                   '--end-frame', '1266', '--out', 'rate.json', '--ops-out', 'rate only.ops', '--joins-out', 'none.wav']), 0)
        told = json.loads(out.getvalue())
        self.assertEqual(told['joins'], [])
        self.assertFalse((self.root / 'none.wav').exists())
        self.assertNotIn('none.wav', told['review'])
        command = shlex.split(told['next'])
        self.assertIn('--dry-run', command)
        trial = subprocess.run(command, cwd=self.root.parent, text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(trial.stdout)['status'], 'dry_run')
        self.assertEqual(path.read_text(), original)


if __name__ == '__main__':
    unittest.main()
