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
                                                                            'duration': position, 'clips': hand}}])
        self.assertEqual(plan['dry_run']['status'], 'PASS')
        self.assertEqual(plan['base_revision'], self.p['revision'])
        self.assertTrue(all(abs(r['out_error_frames']) <= 0.5 for r in plan['shots']))
        apply_operations(self.p, plan['operations'])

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
                 ({'sequence': 'main', 'clips': [{'asset': 'src', 'in': 0, 'out': 1}]}, 'invalid_input', 'fps'),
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


if __name__ == '__main__':
    unittest.main()
