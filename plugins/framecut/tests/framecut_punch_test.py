"""A jump inside one take is found, covered by a closer size with the eyes in place, and nothing else is touched."""
import copy
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from drawn_face import draw_face  # noqa: E402
from fc_core import FrameCutError, validate  # noqa: E402
from fc_craft import check_edit  # noqa: E402
from fc_media import ingest  # noqa: E402
from fc_punch import closer, plan_punch_in, visible  # noqa: E402
from framecut import project_init  # noqa: E402
from PIL import Image  # noqa: E402

FACES = importlib.util.find_spec('onnxruntime') is not None


def face(x, y, wide=.1, tall=.24):
    return {'box': [x, y, wide, tall], 'eyes': [x + wide / 2, y + .35 * tall], 'mouth': [x + wide / 2, y + .8 * tall], 'turned': 0, 'score': .9}


class Crop(unittest.TestCase):
    def test_the_eyes_land_where_the_viewer_looks(self):
        x, y, w, h = closer([0, 0, 1, 1], [(0, face(.42, .3))], 1.25, [.45, .4])
        self.assertAlmostEqual(w, .8)
        self.assertAlmostEqual((.47 - x) / w, .45, places=3)
        self.assertAlmostEqual((.384 - y) / h, .4, places=3)

    def test_the_head_stays_whole_and_the_crop_inside_the_picture(self):
        x, y, w, h = closer([0, 0, 1, 1], [(0, face(.02, .02)), (1, face(.1, .02))], 1.25, [.9, .9])
        self.assertEqual((x, y), (0, 0))
        x, y, w, h = closer([.3, 0, .4, 1], [(0, face(.55, .3))], 1.25, [.1, .4])
        self.assertLessEqual(x + w, .70001)
        self.assertGreaterEqual(x + w, .65)

    def test_what_a_cover_frame_shows(self):
        self.assertAlmostEqual(visible(16 / 9, [0, 0, 1, 1], 9 / 16)[2], .3164, places=3)
        self.assertEqual(visible(16 / 9, [0, 0, 1, 1], 16 / 9), [0, 0, 1, 1])


@unittest.skipUnless(FACES, 'onnxruntime is not installed here')
class Joins(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = root = Path(cls.temp.name).resolve()
        path = root / 'project.json'
        project = project_init(path, 'punch')

        def shot(name, left, top, wide, elsewhere=False):
            picture = Image.new('RGB', (960, 540), (84, 98, 106))
            if elsewhere:
                for x in range(0, 960, 240):
                    picture.paste((230, 200, 90), (x, 0, x + 120, 540))
            head = draw_face(wide)
            picture.paste(head, (left, top), head)
            picture.save(root / f'{name}.png')
            project['assets'][name] = ingest(root, f'{name}.png', name)
        shot('a', 380, 120, 150)
        shot('b', 392, 126, 150)            # the same take a moment later
        shot('big', 200, 5, 400)
        shot('other', 380, 120, 150, True)
        names = ['a', 'b', 'a', 'other', 'big']
        project['sequences'] = [{'id': 'main', 'fps': {'num': 25, 'den': 1}, 'duration': 125,
                                 'clips': [{'id': f'c{i}', 'asset': n, 'start': 25 * i, 'duration': 25} for i, n in enumerate(names)]}]
        project['deliverables'] = [{'id': 'wide', 'sequence': 'main', 'width': 960, 'height': 540}]
        validate(project)
        cls.project = project

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_every_second_piece_comes_closer_and_another_place_is_left_alone(self):
        result = plan_punch_in(self.project, 'wide', self.root, sheet=self.root / 'punch.jpg')
        self.assertEqual([(j['from'], j['to']) for j in result['joins']], [('c0', 'c1'), ('c1', 'c2')])
        self.assertEqual(result['still_open'], 0)
        self.assertLess(result['joins'][0]['eyes_move'], .03)
        self.assertEqual(result['joins'][1]['change'], 'back to the wider size')
        framing = result['operations'][0]['value']['framing']
        self.assertEqual(list(framing), ['c1'])
        self.assertTrue((self.root / 'punch.jpg').exists())

    def test_named_pieces_only_and_an_unknown_name_stops(self):
        result = plan_punch_in(self.project, 'wide', self.root, tight=['c2'])
        self.assertEqual((result['still_open'], list(result['operations'][0]['value']['framing'])), (1, ['c2']))
        self.assertIn('still jumps', result['joins'][0]['look'])
        with self.assertRaises(FrameCutError):
            plan_punch_in(self.project, 'wide', self.root, tight=['c9'])

    def test_a_face_that_fills_the_frame_or_a_moving_clip_is_said_aloud(self):
        project = copy.deepcopy(self.project)
        for clip in project['sequences'][0]['clips'][:3]:
            clip['asset'] = 'big'
        project['deliverables'][0].update(width=420, height=540)
        framing = {'fit': 'cover', 'crop': [.2, 0, .42, .96]}
        project['deliverables'][0]['framing'] = {f'c{i}': framing for i in range(3)}
        result = plan_punch_in(project, 'wide', self.root)
        self.assertIn('already fills the frame', result['joins'][0]['look'])
        project = copy.deepcopy(self.project)
        project['sequences'][0]['clips'][1]['keyframes'] = {'scale': [{'frame': 0, 'value': 1}, {'frame': 24, 'value': 1.1}]}
        self.assertIn('already moves', plan_punch_in(project, 'wide', self.root)['joins'][0]['look'])

    def test_a_picture_over_the_cut_covers_it(self):
        project = copy.deepcopy(self.project)
        project['sequences'][0]['overlays'] = [{'id': 'broll', 'asset': 'other', 'start': 15, 'duration': 20, 'rect': [0, 0, 1, 1]}]
        result = plan_punch_in(project, 'wide', self.root)
        self.assertEqual(result['joins'][0]['covered_by'], 'broll')

    def test_check_edit_accepts_the_new_size(self):
        project = copy.deepcopy(self.project)
        jumps = lambda p: [f['clips'] for f in check_edit(p, 'main', root=self.root)['findings'] if f['code'] == 'jump_cut']
        self.assertIn(['c0', 'c1'], jumps(project))
        project['deliverables'][0]['framing'] = plan_punch_in(project, 'wide', self.root)['operations'][0]['value']['framing']
        self.assertNotIn(['c0', 'c1'], jumps(project))


if __name__ == '__main__':
    unittest.main()
