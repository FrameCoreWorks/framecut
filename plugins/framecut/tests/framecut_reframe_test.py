"""One edit in another shape: the proposed crop holds the subject, follows it only when it travels, and never hides its doubt."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from fc_board import preview_frame  # noqa: E402
from fc_core import FrameCutError, apply_operations, validate  # noqa: E402
from fc_media import ffmpeg, ingest  # noqa: E402
from fc_reframe import black_edges, choose, plan_reframe, windows  # noqa: E402
from framecut import project_init  # noqa: E402
from PIL import Image  # noqa: E402

SECONDS = 2


def film(path, size, box_x, box_y='h/2-30', noise=False):
    """A grey picture with an orange box; `box_x` may use t."""
    w, h = size
    source = f'color=0x55585c:s={w}x{h}:r=25:d={SECONDS}'
    graph = f"[0:v][1:v]overlay=x='{box_x}':y='{box_y}'"
    box = f'color=0xff7a20:s=60x60:r=25:d={SECONDS}'
    if noise:
        source, graph = f'testsrc2=s={w}x{h}:r=25:d={SECONDS}', '[0:v]noise=alls=80:allf=t[a];[a][1:v]overlay=x=-200'
    ffmpeg(['-f', 'lavfi', '-i', source, '-f', 'lavfi', '-i', box, '-filter_complex', graph, '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(path)])


def orange(image):
    """Centre of the box as shares of the picture, and how many pixels it has."""
    image = image.convert('RGB')
    data = image.load()
    found = [(x, y) for x in range(image.width) for y in range(image.height) if data[x, y][0] > 190 and data[x, y][2] < 100]
    n = len(found)
    return (sum(x for x, _ in found) / n / image.width, sum(y for _, y in found) / n / image.height, n) if n else (None, None, 0)


class Reframe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = root = Path(cls.temp.name).resolve()
        film(root / 'right.mp4', (640, 360), '500')
        film(root / 'runs.mp4', (640, 360), '40+260*t')
        film(root / 'low.mp4', (360, 640), 'w/2-30', '520')
        cls.names = ('right', 'runs', 'low')
        path = root / 'project.json'
        project = project_init(path, 'reframe')
        for name in cls.names:
            project['assets'][name] = ingest(root, f'{name}.mp4', name)
        clips = [{'id': f'c-{n}', 'asset': n, 'source_in': 0, 'start': 50 * i, 'duration': 50} for i, n in enumerate(cls.names)]
        project['sequences'] = [{'id': 'main', 'fps': {'num': 25, 'den': 1}, 'duration': 150, 'clips': clips}]
        project['deliverables'] = [{'id': 'tall', 'sequence': 'main', 'width': 180, 'height': 320},
                                   {'id': 'wide', 'sequence': 'main', 'width': 320, 'height': 180}]
        cls.project = validate(project)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def shot(self, result, clip):
        return next(s for s in result['shots'] if s['id'] == clip)

    def applied(self, result, project=None):
        return validate(apply_operations(project or self.project, result['operations'])[0])

    def seen(self, project, deliverable, frame):
        name = f'still-{deliverable}-{frame}.png'
        preview_frame(project, self.root, deliverable, frame, name)
        with Image.open(self.root / name) as image:
            return orange(image)

    def test_the_tall_version_holds_a_subject_at_the_side_and_follows_one_that_travels(self):
        result = plan_reframe(self.project, 'tall', self.root)
        still, runs = self.shot(result, 'c-right'), self.shot(result, 'c-runs')
        self.assertNotIn('centre_at_end', still)
        self.assertGreater(still['centre'], .75)
        self.assertGreater(runs['centre_at_end'] - runs['centre'], .4)
        self.assertIn('kept', self.shot(result, 'c-low'))
        project = self.applied(result)
        x, _, n = self.seen(project, 'tall', 25)
        self.assertGreater(n, 2000)                 # the whole box, enlarged by the crop
        self.assertTrue(.2 < x < .8)
        for frame in (52, 75, 97):
            x, _, n = self.seen(project, 'tall', frame)
            self.assertGreater(n, 2000, frame)
            self.assertTrue(.15 < x < .85, (frame, x))

    def test_a_tall_picture_in_a_wide_version_moves_up_and_down(self):
        result = plan_reframe(self.project, 'wide', self.root)
        self.assertGreater(self.shot(result, 'c-low')['centre'], .7)
        _, y, n = self.seen(self.applied(result), 'wide', 125)
        self.assertGreater(n, 1500)
        self.assertTrue(.1 < y < .9)

    def test_a_correction_wins_and_framing_done_by_hand_is_left_alone(self):
        fixed = plan_reframe(self.project, 'tall', self.root, {'c-right': [.2], 'c-runs': [.9, .1]})
        self.assertAlmostEqual(self.shot(fixed, 'c-right')['centre'], .2, delta=.02)
        self.assertLess(self.shot(fixed, 'c-runs')['centre_at_end'], .2)
        again = plan_reframe(self.applied(fixed), 'tall', self.root)
        self.assertTrue(all('kept' in s for s in again['shots']))
        self.assertEqual(again['operations'], [])
        with self.assertRaises(FrameCutError):
            plan_reframe(self.project, 'tall', self.root, {'nobody': [.5]})
        with self.assertRaises(FrameCutError):
            plan_reframe(self.project, 'tall', self.root, {'c-right': [1.5]})

    def test_the_other_shape_of_the_same_edit_is_not_touched(self):
        project = self.applied(plan_reframe(self.project, 'tall', self.root))
        self.assertEqual(project['sequences'], self.project['sequences'])
        self.assertNotIn('framing', next(d for d in project['deliverables'] if d['id'] == 'wide'))

    def test_a_thin_black_line_in_the_recording_stays_out_of_the_crop(self):
        project = json.loads(json.dumps(self.project))
        ffmpeg(['-i', str(self.root / 'right.mp4'), '-vf', 'drawbox=0:0:640:4:black:fill,drawbox=0:0:4:360:black:fill', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(self.root / 'lined.mp4')])
        project['assets']['right'] = ingest(self.root, 'lined.mp4', 'right')
        result = plan_reframe(project, 'tall', self.root)
        self.assertEqual(self.shot(result, 'c-right')['black_edge_cut'], ['left', 'top'])
        crop = result['operations'][0]['value']['framing']['c-right']['crop']
        self.assertGreater(crop[1], 4 / 360)
        self.assertLessEqual(crop[1] + crop[3], 1.00001)
        self.assertAlmostEqual(crop[2] * 640 / (crop[3] * 360), 180 / 320, delta=.01)
        self.assertNotIn('black_edge_cut', self.shot(plan_reframe(self.project, 'tall', self.root), 'c-right'))

    def test_a_dark_scene_and_a_bar_are_not_a_thin_line(self):
        fading = Image.linear_gradient('L').resize((320, 400)).convert('RGB')
        barred = Image.new('RGB', (320, 400), '#808080'); barred.paste('#000000', (0, 0, 320, 60))
        black = Image.new('RGB', (320, 400), '#000000')
        for picture in (fading, barred, black):
            self.assertEqual(black_edges(Image, [picture]), [0, 0, 0, 0])
        lined = Image.new('RGB', (320, 400), '#808080'); lined.paste('#000000', (316, 0, 320, 400))
        self.assertEqual([bool(v) for v in black_edges(Image, [lined])], [False, False, True, False])
        night = Image.new('RGB', (320, 400), '#141414'); night.paste('#000000', (0, 0, 320, 4))
        self.assertEqual([bool(v) for v in black_edges(Image, [night])], [False, True, False, False])

    def test_the_sheet_shows_every_proposed_shot(self):
        sheet = self.root / 'sheet.jpg'
        plan_reframe(self.project, 'tall', self.root, sheet=sheet)
        with Image.open(sheet) as image:
            self.assertGreater(image.width, 800)

    def test_a_picture_with_interest_everywhere_says_so(self):
        project = json.loads(json.dumps(self.project))
        film(self.root / 'busy.mp4', (640, 360), '', noise=True)
        project['assets']['busy'] = ingest(self.root, 'busy.mp4', 'busy')
        project['sequences'][0]['clips'] = [{'id': 'c-busy', 'asset': 'busy', 'source_in': 0, 'start': 0, 'duration': 50}]
        project['sequences'][0]['duration'] = 50
        self.assertIn('look', self.shot(plan_reframe(validate(project), 'tall', self.root), 'c-busy'))


class Choice(unittest.TestCase):
    def test_a_subject_that_goes_and_returns_does_not_drag_the_crop(self):
        def row(at):
            return [1.0 if at <= i < at + 10 else 0.0 for i in range(100)]
        there_and_back = [[v / 10 for v in row(a)] for a in (10, 40, 70, 40, 10)]
        first, last, _ = choose(there_and_back, 30)
        self.assertEqual(first, last)
        first, last, _ = choose([[v / 10 for v in row(a)] for a in (5, 20, 40, 60, 80)], 30)
        self.assertLess(first, 10)
        self.assertGreater(last, 55)

    def test_windows_count_what_is_inside(self):
        self.assertEqual(windows([0, 1, 2, 3], 2), [1, 3, 5])


if __name__ == '__main__':
    unittest.main()
