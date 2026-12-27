"""Eyes, smile and lips are read from a face; a cut on closed eyes is named; the person who talks leads the crop and the camera."""
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from drawn_face import draw_face  # noqa: E402
from fc_core import FrameCutError, validate  # noqa: E402
from fc_craft import check_edit  # noqa: E402
from fc_expression import look_closer, speaker  # noqa: E402
from fc_faces import find_faces  # noqa: E402
from fc_media import ffmpeg, ingest  # noqa: E402
from fc_reframe import plan_reframe  # noqa: E402
from fc_sync import by_speaker  # noqa: E402
from fc_takes import compare_takes  # noqa: E402
from framecut import project_init  # noqa: E402
from PIL import Image  # noqa: E402

FACES = importlib.util.find_spec('onnxruntime') is not None
TALK = (0, .6, .2, .9, .1, .5, 0, .8, .3, .7)         # how far the lips are open, ten pictures a second


def scene(*heads):
    """A plain room with drawn heads: (left, width, what the face does)."""
    picture = Image.new('RGB', (960, 540), (84, 98, 106))
    for left, wide, does in heads:
        head = draw_face(wide, **does)
        picture.paste(head, (left, 100), head)
    return picture


def film(root, name, pictures, rate):
    for n, picture in enumerate(pictures):
        picture.save(root / f'{name}{n:03d}.png')
    ffmpeg(['-framerate', str(rate), '-i', str(root / f'{name}%03d.png'), '-r', '20', '-c:v', 'libx264', '-crf', '12', '-pix_fmt', 'yuv420p', str(root / f'{name}.mp4')])
    return ingest(root, f'{name}.mp4', name)


class Lips(unittest.TestCase):
    def test_the_one_whose_lips_move_talks_and_a_doubt_stays_a_doubt(self):
        self.assertEqual(speaker([.001, .015]), 1)
        self.assertIsNone(speaker([.001, .002]))              # nobody
        self.assertIsNone(speaker([.012, .015]))              # both
        self.assertEqual(speaker([None, .015]), 1)            # one of them cannot be seen
        self.assertIsNone(speaker([]))


@unittest.skipUnless(FACES, 'onnxruntime is not installed here')
class Expression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = root = Path(cls.temp.name).resolve()
        cls.project = project_init(root / 'project.json', 'faces')
        one = lambda **does: scene((380, 200, does))
        # Half a second blocks at 10 pictures a second: open, shut, open, smiling.
        cls.project['assets']['cam'] = film(root, 'cam', [one()] * 20 + [one(shut=True)] * 3 + [one()] * 17 + [one(smile=1)] * 20, 10)
        cls.project['assets']['pair'] = film(root, 'pair', [scene((60, 230, {}), (700, 180, {'mouth': TALK[n % 10]})) for n in range(30)], 10)
        cls.project['assets']['still'] = film(root, 'still', [one()] * 30, 10)
        cls.project['assets']['talks'] = film(root, 'talks', [one(mouth=TALK[n % 10]) for n in range(30)], 10)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def edit(self, *clips):
        """Clips as (asset, first frame, frames) at 20 frames a second."""
        at, placed = 0, []
        for n, (name, start, length) in enumerate(clips):
            tick = self.project['assets'][name]['probe']['time_base']
            num, den = (int(v) for v in tick.split('/'))
            placed.append({'id': f'c{n + 1}', 'asset': name, 'source_in': round(start / 20 * den / num), 'start': at, 'duration': length})
            at += length
        p = {**self.project, 'sequences': [{'id': 'main', 'fps': {'num': 20, 'den': 1}, 'duration': at, 'clips': placed}],
             'deliverables': [{'id': 'tall', 'sequence': 'main', 'width': 360, 'height': 640}]}
        validate(p)
        return p

    def test_a_face_says_whether_its_eyes_are_shut_and_how_much_it_smiles(self):
        pictures = [scene((380, 200, does)) for does in ({}, {'shut': True}, {'smile': 1}, {'turn': 2.2})] + [scene((380, 44, {'shut': True})), scene()]
        found = find_faces(pictures)
        read = look_closer(pictures, found)
        self.assertEqual([len(r) for r in read], [len(f) for f in found])
        self.assertEqual([read[n][0]['shut'] for n in range(3)], [False, True, False])
        self.assertLess(read[0][0]['smile'], .2)
        self.assertGreater(read[2][0]['smile'], .6)
        for row in read[3] + read[4]:                         # from the side, or a few pixels wide: no guess
            self.assertIsNone(row['shut'])
        self.assertEqual(read[5], [])

    def test_a_series_of_cuts_uses_one_thread_per_model_and_keeps_each_result(self):
        from unittest.mock import patch
        import fc_expression
        import fc_faces
        import onnxruntime
        workers = {'fc_faces.py': fc_faces.worker, 'fc_expression.py': fc_expression.worker}

        def here(argv, timeout):
            workers[Path(argv[1]).name](*argv[2:])
            return '', ''

        first = scene((380, 200, {}))
        views = [first, scene((380, 200, {'shut': True})), first]
        with patch('fc_media.run', here), patch.object(onnxruntime, 'InferenceSession', wraps=onnxruntime.InferenceSession) as sessions:
            faces = find_faces(views)
            looks = look_closer(views, faces)
        self.assertEqual([row[0]['shut'] for row in looks], [False, True, False])
        self.assertEqual((faces[0], looks[0]), (faces[2], looks[2]))
        self.assertEqual(sessions.call_count, 3)
        self.assertEqual([call.args[1].intra_op_num_threads for call in sessions.call_args_list], [1, 1, 1])

    def test_takes_name_closed_eyes_at_their_ends_and_measure_the_smile(self):
        rows = compare_takes(self.project, 'cam', self.root, ['0-1.9', '2-3', '1-2.25', '4.1-5.9'])['groups'][0]
        self.assertEqual(rows[0]['notes'], [])
        self.assertIn('the eyes are closed on the first picture', rows[1]['notes'])
        self.assertIn('the eyes are closed on the last picture', rows[2]['notes'])
        self.assertLess(rows[0]['smile'], .2)
        self.assertGreater(rows[3]['smile'], .6)

    def test_a_cut_on_closed_eyes_is_named_with_the_way_out(self):
        result = check_edit(self.edit(('cam', 0, 30), ('cam', 40, 30), ('cam', 70, 8)), 'main', root=self.root)
        found = [f for f in result['findings'] if f['code'] == 'eyes_closed_at_cut']
        self.assertEqual([(f['clips'], f['edge'], f['open_after_frames']) for f in found], [(['c2'], 'first', 6)])
        self.assertIn('6 frames later', found[0]['message'])
        result = check_edit(self.edit(('cam', 10, 32)), 'main', root=self.root)
        found = [f for f in result['findings'] if f['code'] == 'eyes_closed_at_cut']
        self.assertEqual([(f['edge'], f['open_after_frames']) for f in found], [('last', 2)])

    def test_without_the_runtime_the_edit_is_checked_and_the_gap_is_said(self):
        bare = self.root / 'python'
        bare.write_text("#!/bin/sh\necho \"ModuleNotFoundError: No module named 'onnxruntime'\" >&2\nexit 1\n")
        os.chmod(bare, 0o755)
        result = check_edit(self.edit(('cam', 40, 30)), 'main', root=self.root, python=bare)
        self.assertNotIn('eyes_closed_at_cut', [f['code'] for f in result['findings']])
        self.assertIn('onnxruntime', ' '.join(result['limitations']))

    def test_the_crop_holds_the_one_who_talks_not_the_larger_face(self):
        shot = plan_reframe(self.edit(('pair', 0, 60)), 'tall', self.root)['shots'][0]
        self.assertGreater(shot['centre'], .7)
        self.assertIn('talks', shot['look'])

    def test_the_camera_follows_the_one_who_talks(self):
        synced = {'schema': 'framecut-sync/1', 'reference': 'still', 'recordings': {'talks': {'found': True, 'offset': 0, 'drift': 0}},
                  'sources': {n: self.project['assets'][n]['sha256'] for n in ('still', 'talks')}}
        show, report = by_speaker(self.edit(('still', 0, 40)), 'main', synced, self.root)
        self.assertEqual(show, {'c1': 'talks'})
        self.assertEqual(report[0]['talks'], 'talks')
        synced['recordings']['talks']['offset'] = 50          # that camera was not running
        show, report = by_speaker(self.edit(('still', 0, 40)), 'main', synced, self.root)
        self.assertEqual((show, report[0]['talks']), ({}, None))


if __name__ == '__main__':
    unittest.main()
