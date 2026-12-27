"""plan-assembly: an assembly list in seconds compiles to the same operations an author writes by hand."""
import json
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from fc_assembly import plan_assembly  # noqa: E402
from fc_core import FrameCutError, apply_operations, commit_revision, round_boundary  # noqa: E402
from fc_media import ffmpeg, ingest  # noqa: E402
from fc_render import render  # noqa: E402
from framecut import project_init  # noqa: E402


class Assembly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = tempfile.TemporaryDirectory()
        base = Path(cls.fixtures.name)
        ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=25:d=40', '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=40',
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(base / 'src.mp4')])
        ffmpeg(['-f', 'lavfi', '-i', 'sine=frequency=220:sample_rate=48000:duration=6', str(base / 'music.wav')])
        ffmpeg(['-f', 'lavfi', '-i', 'color=blue:s=160x90', '-frames:v', '1', str(base / 'card.png')])

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for name in ('src.mp4', 'music.wav', 'card.png'):
            (self.root / name).write_bytes((Path(self.fixtures.name) / name).read_bytes())
        self.p = project_init(self.root / 'project.json', 'asm')
        for asset, media in (('src', 'src.mp4'), ('music', 'music.wav'), ('card', 'card.png')):
            self.p['assets'][asset] = ingest(self.root, media, asset)
        self.p['authorization'] = 'Authorized synthetic test render'
        self.p = commit_revision(self.root / 'project.json', self.p, 1, 'ingest')

    def tearDown(self):
        self.tmp.cleanup()

    def test_independent_sound_can_start_between_picture_ticks_on_the_same_recording(self):
        ffmpeg(['-f', 'lavfi', '-i', 'color=blue:s=160x90:r=25:d=3', '-f', 'lavfi', '-i', 'sine=d=3',
                '-c:v', 'mpeg4', '-c:a', 'pcm_s16le', str(self.root / 'old.avi')])
        self.p['assets']['old'] = ingest(self.root, 'old.avi', 'old')
        plan = plan_assembly(self.p, {'sequence': 'tape', 'fps': 25, 'clips': [{'asset': 'old', 'in': .023, 'out': 2, 'mute': True}],
                                      'audio': [{'asset': 'old', 'in': .023, 'out': 1.1, 'bus': 'dialogue', 'at': 0}]})
        picture, = plan['shots']
        self.assertEqual(picture['actual_in'], .04)
        sound, = plan['audio']
        self.assertEqual((sound['actual_in'], sound['duration_frames']), (.023, 27))
        event, = plan['operations'][0]['value']['audio']
        self.assertEqual((event['source_in'], event['source_remainder']), (0, {'num': 23, 'den': 1000}))

    def test_seventeen_shots_match_hand_written_operations_to_the_frame(self):
        shots = [{'id': f'u{n:02d}', 'asset': 'src', 'in': round(n * 2.13, 2), 'out': round(n * 2.13 + 1.37, 2), 'gain_db': -n % 7}
                 for n in range(17)]
        plan = plan_assembly(self.p, {'sequence': 'main', 'fps': 25, 'clips': shots})
        asset = self.p['assets']['src']
        tb = Fraction(asset['probe']['time_base'])
        position, hand = 0, []
        for s in shots:
            pts = asset['probe']['start_pts'] + round_boundary(Fraction(str(s['in'])) / tb)
            frames = round_boundary((Fraction(str(s['out'])) - (pts - asset['probe']['start_pts']) * tb) * 25)
            hand.append({'id': s['id'], 'asset': 'src', 'duration': frames, 'source_in': pts, 'gain_db': s['gain_db'], 'start': position})
            position += frames
        self.assertEqual(plan['operations'], [{'op': 'add_sequence', 'value': {'id': 'main', 'fps': {'num': 25, 'den': 1},
                                                                            'duration': position, 'clips': hand,
                                                                            'captions': {'enabled': False, 'font': 'Inter'}}}])
        self.assertEqual(plan['dry_run']['status'], 'PASS')
        self.assertEqual(plan['base_revision'], self.p['revision'])
        self.assertTrue(all(abs(r['out_error_frames']) <= 0.5 for r in plan['shots']))
        apply_operations(self.p, plan['operations'])

    def test_cutaways_cover_the_picture_but_leave_the_quote_and_its_timing_whole(self):
        from fc_render import audio_events
        from fc_board import composed_frame
        from fc_captions import project_captions
        from fc_render import compile_project
        spec = {'sequence': 'main', 'fps': 25, 'clips': [{'id': 'answer', 'asset': 'src', 'in': 1, 'out': 5}],
                'deliverable': {'id': 'wide', 'width': 160, 'height': 90}}
        words = [{'id': 'w1', 'text': 'Here', 'start': 1.0, 'end': 1.44}, {'id': 'w2', 'text': 'now.', 'start': 1.48, 'end': 2.2}]
        self.p['analyses']['src'] = {'language': 'en', 'words': words, 'source_hash': self.p['assets']['src']['sha256']}
        plain = plan_assembly(self.p, spec)['operations'][0]['value']
        spec['cutaways'] = [{'id': 'before', 'asset': 'card', 'at': 0, 'seconds': .8},
                            {'asset': 'src', 'in': 8, 'seconds': .4, 'speed': 2, 'anchor': {'clip': 'answer', 'offset': 2.04}}]
        plan = plan_assembly(self.p, spec)
        p = apply_operations(self.p, plan['operations'])[0]
        seq = p['sequences'][0]
        self.assertEqual(seq['clips'], plain['clips'])
        self.assertEqual(audio_events(p, seq), audio_events(p, plain))
        self.assertEqual(project_captions(p, seq), project_captions(p, plain))
        self.assertEqual([w['text'] for w in project_captions(p, seq)['words']], ['Here', 'now.'])
        self.assertEqual([e['start_frame'] for e in plan['cutaways']], [0, 51])
        self.assertEqual(plan['cutaways'][1]['actual_out'], 8.8)
        self.assertTrue(all(e['mute'] for e in seq['overlays']))
        view = compile_project(p, self.root, 'wide')
        self.assertGreater(composed_frame(p, self.root, view, 19).getpixel((80, 45))[2], 220)
        self.assertEqual(composed_frame(p, self.root, view, 20).tobytes(),
                         composed_frame(p, self.root, {**view, 'sequence': plain}, 20).tobytes())

    def test_the_listener_example_is_synchronous_and_runs_from_the_skill(self):
        import shlex
        from fc_render import audio_events
        skill = RUNTIME.parents[1]
        craft = (skill / 'references/editor-craft.md').read_text(encoding='utf-8').split('### A question and a listener')[1]
        run = (skill / 'references/run-the-edit.md').read_text(encoding='utf-8')
        spec = json.loads(craft.split('```json')[1].split('```')[0])
        job = self.root / 'job'
        job.mkdir()
        path = job / 'project.json'
        p = project_init(path, 'visit')
        (job / 'source.mp4').write_bytes((self.root / 'src.mp4').read_bytes())
        for name in ('camera', 'detail'):
            p['assets'][name] = ingest(job, 'source.mp4', name)
        p = commit_revision(path, p, 1, 'ingest')
        (job / 'exchange.json').write_text(json.dumps(spec))
        for page, verb in ((craft, 'plan-assembly'), (run, 'apply')):
            args = next(shlex.split(s) for s in page.split('`') if s.startswith(f'python3 assets/framecut/framecut.py {verb} ') and 'assembly.json' in s)
            done = subprocess.run([sys.executable, str(skill / args[1]), *[str(p['revision']) if a == 'N' else a for a in args[2:]]],
                                  cwd=self.root, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(json.loads(done.stdout)['status'], 'dry_run')
        plan = json.loads((job / 'plans/exchange.json').read_text())
        opening, listener = plan['cutaways']
        self.assertEqual((opening['start_frame'], opening['duration_frames']), (0, 17))
        self.assertAlmostEqual(listener['actual_in'], plan['shots'][0]['actual_in'] + listener['start_seconds'])
        edited = apply_operations(p, json.loads((job / 'plans/assembly.json').read_text()))[0]
        event, = audio_events(edited, edited['sequences'][0])
        self.assertEqual((event['id'], event['duration']), ('talk', plan['duration_frames']))

    def test_cutaways_respect_source_handles_existing_graphics_and_the_ending(self):
        spec = {'sequence': 'main', 'fps': 25, 'clips': [{'asset': 'src', 'in': 1, 'out': 5}]}
        good = {'asset': 'card', 'seconds': 1, 'at': 2}
        for bad in [dict(good, asset='src', **{'in': 39.5}), dict(good, at=3.1), dict(good, at=2.5), dict(good, at=0, gain_db=1)]:
            with self.subTest(bad), self.assertRaises(FrameCutError):
                plan_assembly(self.p, {**spec, 'cutaways': [good, bad]})
        p = apply_operations(self.p, plan_assembly(self.p, spec)['operations'])[0]
        logo = {'id': 'bug', 'asset': 'card', 'start': 0, 'duration': 100, 'rect': [0, 0, .2, .2]}
        p['sequences'][0]['overlays'] = [logo]
        updated = plan_assembly(p, {**spec, 'replace': True, 'cutaways': [good]})['operations'][0]['value']
        self.assertEqual(updated['overlays'][-1], logo)
        self.assertEqual(updated['overlays'][0]['id'], 'insert01')

    def test_an_insert_can_begin_before_its_anchor_and_bridge_a_picture_join(self):
        spec = {'sequence': 'main', 'fps': 25,
                'clips': [{'asset': 'src', 'in': 1, 'out': 3}, {'id': 'return', 'asset': 'src', 'in': 6, 'out': 8}],
                'cutaways': [{'asset': 'card', 'seconds': 1, 'anchor': {'clip': 'return', 'offset': -.4}}]}
        plan = plan_assembly(self.p, spec)
        self.assertEqual(plan['cutaways'][0]['start_frame'], 40)
        seq = plan['operations'][0]['value']
        self.assertEqual(seq['overlays'][0]['anchor'], {'clip': 'return', 'offset': -10})
        self.assertEqual([c['start'] for c in seq['clips']], [0, 50])

    def test_a_plan_with_nothing_to_change_says_so(self):
        with self.assertRaises(FrameCutError) as caught:
            apply_operations(self.p, [])
        self.assertEqual(caught.exception.code, 'nothing_to_apply')

    def test_intro_outro_transition_audio_and_deliverable(self):
        spec = {'sequence': 'main', 'fps': 25,
                'intro': {'asset': 'card', 'seconds': 1, 'picture_fade_in': 0.4},
                'clips': [{'asset': 'src', 'in': 1, 'out': 3},
                          {'asset': 'src', 'in': 5, 'out': 7, 'transition': {'style': 'dip_black', 'seconds': 0.4}}],
                'outro': {'asset': 'src', 'in': 30, 'out': 31, 'picture_fade_out': 0.4},
                'audio': [{'id': 'bed', 'asset': 'music', 'at': 0, 'until_end': True, 'bus': 'music', 'gain_db': -10},
                          {'id': 'line', 'asset': 'src', 'in': 0, 'out': 0.5, 'anchor': {'clip': 'outro', 'offset': 0.2}, 'bus': 'dialogue'}],
                'deliverable': {'id': 'wide', 'width': 160, 'height': 90}}
        plan = plan_assembly(self.p, spec)
        seq = plan['operations'][0]['value']
        self.assertEqual([c['id'] for c in seq['clips']], ['intro', 'c01', 'c02', 'outro'])
        self.assertEqual(seq['duration'], 25 + 50 + 50 + 25 - 10)  # the transition overlaps 10 frames
        self.assertEqual(seq['clips'][2]['start'], 65)
        self.assertEqual(seq['clips'][2]['transition_style'], 'dip_black')
        self.assertEqual(seq['clips'][0]['keyframes']['opacity'][0], {'frame': 0, 'value': 0})
        self.assertEqual(seq['clips'][3]['keyframes']['opacity'][-1], {'frame': 24, 'value': 0})
        bed = seq['audio'][0]
        self.assertEqual(bed['duration'], 140)  # until the end of the 5.6 s sequence; the 6 s track is long enough
        self.assertEqual(seq['audio'][1]['anchor'], {'clip': 'outro', 'offset': 5})
        self.assertEqual(plan['operations'][1]['op'], 'set_deliverables')
        self.p = commit_revision(self.root / 'project.json', apply_operations(self.p, plan['operations'])[0], self.p['revision'], 'assembly')
        render(self.p, self.root, 'wide', 'r1', max_disk_mb=128)

        def mean(frame):
            raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(self.root / 'r1/video.mp4'), '-vf', f'select=eq(n\\,{frame}),scale=1:1',
                                  '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], capture_output=True, check=True).stdout
            return list(raw)
        self.assertLess(max(mean(0)), 12)  # picture fade-in starts on black
        self.assertGreater(mean(20)[2], 150)  # then the blue card
        self.assertLess(max(mean(seq['duration'] - 1)), 12)  # picture fade-out ends on black

    def test_short_music_stops_at_its_end_and_warns(self):
        plan = plan_assembly(self.p, {'sequence': 'main', 'fps': 25, 'clips': [{'asset': 'src', 'in': 0, 'out': 10}],
                                      'audio': [{'asset': 'music', 'at': 1, 'until_end': True, 'bus': 'music'}]})
        self.assertEqual(plan['operations'][0]['value']['audio'][0]['duration'], 150)
        self.assertTrue(any('source ends' in w for w in plan['warnings']))

    def test_refusals_are_typed_and_name_the_shot(self):
        cases = [({'sequence': 'main', 'fps': 25, 'clips': [{'id': 'late', 'asset': 'src', 'in': 39, 'out': 41}]}, 'insufficient_handles', 'late'),
                 ({'sequence': 'main', 'fps': 25, 'clips': [{'asset': 'card', 'in': 0, 'out': 1}]}, 'invalid_input', 'still'),
                 ({'sequence': 'main', 'fps': 'film', 'clips': [{'asset': 'src', 'in': 0, 'out': 1}]}, 'invalid_input', 'fps'),
                 ({'sequence': 'main', 'fps': 25, 'clips': [{'asset': 'src', 'in': 0, 'out': 1, 'transition': {'seconds': 0.2}}]}, 'invalid_input', 'first shot'),
                 ({'sequence': 'main', 'fps': 25, 'clips': [{'asset': 'src', 'in': 0, 'out': 1},
                                                           {'asset': 'src', 'in': 2, 'out': 3, 'transition': {'seconds': 2}}]}, 'invalid_input', 'handles')]
        for spec, code, words in cases:
            with self.subTest(words=words):
                with self.assertRaises(FrameCutError) as e:
                    plan_assembly(self.p, spec)
                self.assertEqual(e.exception.code, code)
                self.assertIn(words, str(e.exception))

    def test_existing_sequence_needs_replace_and_keeps_titles_and_captions(self):
        first = plan_assembly(self.p, {'sequence': 'main', 'fps': 25, 'clips': [{'asset': 'src', 'in': 0, 'out': 4}]})
        p = apply_operations(self.p, first['operations'])[0]
        p['sequences'][0]['texts'] = [{'id': 'title', 'start': 0, 'duration': 25, 'text': 'Hello'}]
        p['sequences'][0]['captions'] = {'enabled': True, 'size': 0.07}
        with self.assertRaises(FrameCutError) as e:
            plan_assembly(p, {'sequence': 'main', 'clips': [{'asset': 'src', 'in': 0, 'out': 2}]})
        self.assertEqual(e.exception.code, 'edit_conflict')
        again = plan_assembly(p, {'sequence': 'main', 'replace': True, 'clips': [{'asset': 'src', 'in': 5, 'out': 7}]})
        seq = again['operations'][0]['value']
        self.assertEqual(again['operations'][0]['op'], 'set_sequence')
        self.assertEqual(seq['texts'][0]['id'], 'title')
        self.assertEqual(seq['captions'], {'enabled': True, 'size': 0.07})

    def test_cli_writes_plan_and_operations_and_saves_nothing(self):
        spec = self.root / 'list.json'
        spec.write_text(json.dumps({'sequence': 'main', 'fps': '30000/1001', 'clips': [{'asset': 'src', 'in': 0.5, 'out': 2.5}]}))
        out = subprocess.run([sys.executable, str(RUNTIME / 'framecut.py'), 'plan-assembly', str(self.root / 'project.json'), '--spec', str(spec),
                              '--out', 'plans/a1.json', '--ops-out', 'plans/a1-ops.json'], capture_output=True, text=True, check=True)
        result = json.loads(out.stdout)
        self.assertEqual((result['status'], result['dry_run'], result['base_revision']), ('assembly_plan', 'PASS', 2))
        self.assertEqual(json.loads((self.root / 'project.json').read_text())['revision'], 2)
        ops = json.loads((self.root / 'plans/a1-ops.json').read_text())
        self.assertEqual(ops[0]['value']['fps'], {'num': 30000, 'den': 1001})
        applied = subprocess.run([sys.executable, str(RUNTIME / 'framecut.py'), 'apply', str(self.root / 'project.json'), '--ops',
                                  str(self.root / 'plans/a1-ops.json'), '--base-revision', '2', '--reason', 'assembly'], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(applied.stdout)['revision'], 3)


class AutomaticRate(unittest.TestCase):
    """No fps in the list: the recordings decide, the plan says why, and a film that exists keeps its rate."""

    def project(self, **rates):
        def asset(name, fps):
            return {'path': f'{name}.mp4', 'sha256': (name[0] * 64)[:64], 'kind': 'video',
                    'probe': {'time_base': '1/90000', 'clock': {'num': 1, 'den': 90000}, 'start_pts': 0, 'duration': 100, 'has_audio': False, 'fps': fps}}
        return {'schema_version': 1, 'id': 'rates', 'revision': 1, 'analyses': {}, 'sequences': [], 'deliverables': [],
                'assets': {name: asset(name, fps) for name, fps in rates.items()}}

    def plan(self, project, *clips, **spec):
        return plan_assembly(project, {'sequence': 'main', 'clips': list(clips), **spec})

    def test_the_recording_seen_longest_decides_and_the_other_one_is_named(self):
        p = self.project(a='25/1', b='30000/1001')
        plan = self.plan(p, {'asset': 'a', 'in': 0, 'out': 40}, {'asset': 'b', 'in': 0, 'out': 5})
        self.assertEqual(plan['fps'], '25/1')
        self.assertIn('25', plan['fps_choice']['sentence'])
        self.assertTrue(any('29.97' in w for w in plan['warnings']))
        self.assertEqual(self.plan(p, {'asset': 'a', 'in': 0, 'out': 5}, {'asset': 'b', 'in': 0, 'out': 40}, fps='auto')['fps'], '30000/1001')

    def test_fast_graphics_and_instagram_double_the_recording(self):
        p = self.project(a='25/1')
        for extra in ({'motion': 'fast'}, {'place': 'instagram'}):
            plan = self.plan(p, {'asset': 'a', 'in': 1, 'out': 3}, **extra)
            self.assertEqual((plan['fps'], plan['duration_frames'], plan['duration_seconds']), ('50/1', 100, 2.0))
            self.assertEqual(plan['fps_choice']['alternatives'][:1] != [], 'motion' in extra)

    def test_slowed_recordings_count_with_the_pictures_they_really_show(self):
        self.assertEqual(self.plan(self.project(a='50/1'), {'asset': 'a', 'in': 0, 'out': 5, 'speed': '1/2'})['fps'], '25/1')
        self.assertEqual(self.plan(self.project(a='25/1'), {'asset': 'a', 'in': 0, 'out': 5, 'speed': '9/10'})['fps'], '25/1')
        self.assertEqual(self.plan(self.project(a='25/1', b='60/1'), {'asset': 'a', 'in': 0, 'out': 2}, {'asset': 'b', 'in': 0, 'out': 40, 'speed': '1/2'})['fps'], '25/1')

    def test_a_phone_that_slowed_down_counts_as_what_it_was_set_to(self):
        p = self.project(a='27/1', b='90000/1')
        p['assets']['a']['probe']['nominal_fps'] = '30/1'
        self.assertEqual(self.plan(p, {'asset': 'a', 'in': 0, 'out': 5}, {'asset': 'b', 'in': 0, 'out': 50})['fps'], '30/1')

    def test_a_named_rate_is_taken_as_it_is(self):
        plan = self.plan(self.project(a='25/1'), {'asset': 'a', 'in': 0, 'out': 5}, fps=60)
        self.assertEqual(plan['fps'], '60/1')
        self.assertNotIn('fps_choice', plan)

    def test_a_film_that_exists_keeps_its_rate(self):
        p = self.project(a='25/1', b='30/1')
        p, _ = apply_operations(p, self.plan(p, {'asset': 'a', 'in': 0, 'out': 5})['operations'])
        for spec in ({}, {'fps': 'auto', 'motion': 'fast'}):
            plan = self.plan(p, {'asset': 'b', 'in': 0, 'out': 50}, replace=True, **spec)
            self.assertEqual(plan['fps'], '25/1')
            self.assertNotIn('fps_choice', plan)

    def test_a_wrong_word_is_refused_with_the_right_ones(self):
        for extra in ({'motion': 'quick'}, {'place': 'cinema'}, {'motion': ['fast']}, {'place': ['tv']}, {'place': None}):
            with self.assertRaises(FrameCutError):
                self.plan(self.project(a='25/1'), {'asset': 'a', 'in': 0, 'out': 5}, **extra)


if __name__ == '__main__':
    unittest.main()
