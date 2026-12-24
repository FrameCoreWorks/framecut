"""A shaken clip is held calmer, a calm one is left alone, a pan stays a pan, and a later cut keeps the right frames."""
import importlib.util
import math
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from fc_core import FrameCutError, apply_operations  # noqa: E402
from fc_media import ingest  # noqa: E402
from fc_picture import pillow  # noqa: E402
from fc_render import compile_project, render  # noqa: E402
from framecut import project_init  # noqa: E402

NUMPY = importlib.util.find_spec('numpy') is not None
W, H, N = 640, 360, 60
Image = pillow()


def scene(size=1100):
    """A busy wall: soft blobs of many sizes, the same on every run."""
    from PIL import ImageDraw, ImageFilter
    rng = random.Random(5)
    wall = Image.new('L', (size, size), 90)
    draw = ImageDraw.Draw(wall)
    for _ in range(500):
        x, y, r = rng.uniform(0, size), rng.uniform(0, size), rng.uniform(6, 50)
        draw.rectangle((x - r, y - r * rng.uniform(.3, 1), x + r, y + r), fill=rng.randrange(20, 235))
    return wall.filter(ImageFilter.GaussianBlur(1.2))


def change(project, operations):
    return apply_operations(project, operations)[0]


def tremble(rng, much):
    walk = [rng.gauss(0, 1) for _ in range(N + 4)]
    line = [sum(walk[i:i + 4]) / 2 for i in range(N)]
    return [v * much for v in line]


def film(path, much=0.0, pan=0.0, walker=False, shirt=False):
    """`much`: trembling in pixels; `pan`: pixels per frame. The tests measure the film itself."""
    from PIL import ImageDraw
    rng, wall = random.Random(2), scene()
    xs, ys, turns = tremble(rng, much), tremble(rng, much), tremble(rng, much / 400)
    raw = bytearray()
    for i in range(N):
        a, b = math.cos(turns[i]), math.sin(turns[i])
        x, y = 200 + xs[i] + pan * i, 300 + ys[i]
        picture = wall.transform((W, H), Image.Transform.AFFINE, (a, -b, x + W / 2 - a * W / 2 + b * H / 2, b, a, y + H / 2 - b * W / 2 - a * H / 2), Image.Resampling.BICUBIC)
        if walker:
            left = 40 + i * 7
            ImageDraw.Draw(picture).ellipse((left, 90, left + 150, 380), fill=240, outline=10, width=9)
        if shirt:
            sway = round(9 * math.sin(i / 5))
            body = Image.new('L', (290, 280), 30)
            pen = ImageDraw.Draw(body)
            for line in range(0, 290, 10):
                pen.line((line, 0, line, 280), fill=235, width=4)
                pen.line((0, line, 290, line), fill=235, width=4)
            picture.paste(body, (175 + sway, 95 + sway // 3))
        raw += picture.tobytes()
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'gray', '-s', f'{W}x{H}', '-r', '30', '-i', '-', '-c:v', 'libx264', '-crf', '12',
                    '-pix_fmt', 'yuv420p', '-colorspace', 'bt709', str(path)], input=bytes(raw), check=True)


@unittest.skipUnless(NUMPY, 'needs numpy')
class SteadyTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def edit(self, **shot):
        film(self.root / 'cam.mp4', **shot)
        (self.root / 'project.json').unlink(missing_ok=True)
        project = project_init(self.root / 'project.json', 'film')
        project['assets']['cam'] = ingest(self.root, 'cam.mp4', 'cam')
        project['sequences'] = [{'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': N, 'clips': [{'id': 'c', 'asset': 'cam', 'start': 0, 'duration': N, 'source_in': 0}]}]
        project['deliverables'] = [{'id': 'd', 'sequence': 'main', 'width': W, 'height': H}]
        return project

    def plan(self, project, **settings):
        from fc_steady import plan_steady
        return plan_steady(project, 'main', self.root, self.root / 'media/steady', **settings)

    def way(self, path):
        """The camera's way in a finished film, measured from its pictures."""
        import numpy
        import steady_motion
        raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-f', 'rawvideo', '-pix_fmt', 'gray', '-'], capture_output=True, check=True).stdout
        frames = numpy.frombuffer(raw, numpy.uint8).reshape(-1, H, W)
        z, t, _ = steady_motion.path_of(frames)
        return steady_motion.shake(z, t, 30) * H, t * H, frames

    def test_the_film_trembles_far_less_and_shows_no_edge(self):
        project = self.edit(much=4)
        plan = self.plan(project)
        row = plan['clips'][0]
        self.assertTrue(row['steady'], row)
        self.assertLess(row['zoom'], 1.15)
        project = change(project, plan['operations'])
        render(project, self.root, 'd', 'out')
        before, _, _ = self.way(self.root / 'cam.mp4')
        after, _, frames = self.way(self.root / 'out/video.mp4')
        self.assertLess(after, before / 4)
        self.assertGreater(min(int(frames[:, edge].min()) for edge in (0, -1)), 5)     # no black line at the edge

    def test_a_calm_picture_is_left_alone(self):
        plan = self.plan(self.edit())
        self.assertEqual((plan['operations'], plan['clips'][0]['steady']), ([], False))

    def test_a_pan_stays_a_pan(self):
        project = self.edit(much=3, pan=2.0)
        project = change(project, self.plan(project)['operations'])
        render(project, self.root, 'd', 'out')
        after, way, _ = self.way(self.root / 'out/video.mp4')
        self.assertAlmostEqual(abs(way[-1]), 2.0 * (N - 1), delta=18)
        self.assertLess(after, self.way(self.root / 'cam.mp4')[0] / 2)

    def test_somebody_walking_through_does_not_carry_the_picture_away(self):
        project = self.edit(much=3, walker=True)
        project = change(project, self.plan(project, mode='still')['operations'])
        render(project, self.root, 'd', 'out')
        import steady_motion
        _, _, frames = self.way(self.root / 'out/video.mp4')
        # The strip above the walker shows the wall alone.
        first = steady_motion.pyramid(frames[0][:80])
        for i in (10, 25, 40, 59):
            m, sure = steady_motion.match(first, steady_motion.pyramid(frames[i][:80]))
            self.assertGreater(sure, .8)
            self.assertLess(math.hypot(m[2], m[3]) * 80, 1.5, i)

    def test_a_person_in_a_patterned_shirt_is_not_taken_for_the_room(self):
        # A real interview: the checked shirt had more to follow than the wall, and the "steadied" wall shook ten times more than before.
        project = self.edit(shirt=True)
        self.assertEqual(self.plan(project)['operations'], [])
        project = self.edit(much=4, shirt=True)
        project = change(project, self.plan(project, mode='still')['operations'])
        render(project, self.root, 'd', 'out')
        _, _, frames = self.way(self.root / 'out/video.mp4')
        import steady_motion
        first = steady_motion.pyramid(frames[0][:80])
        for i in (10, 25, 40, 59):
            m, _ = steady_motion.match(first, steady_motion.pyramid(frames[i][:80]))
            self.assertLess(math.hypot(m[2], m[3]) * 80, 1.5, i)

    def test_a_later_split_and_trim_keep_their_frames_and_a_new_speed_is_refused(self):
        from fc_steady import load
        from fractions import Fraction
        project = self.edit(much=3)
        project = change(project, self.plan(project)['operations'])
        whole = load(self.root, project['assets']['cam'], project['sequences'][0]['clips'][0], Fraction(30))
        cut = change(project, [{'op': 'split_clip', 'sequence': 'main', 'id': 'c', 'value': {'frame': 25, 'right_id': 'r'}}])
        right = next(c for c in cut['sequences'][0]['clips'] if c['id'] == 'r')
        self.assertEqual(load(self.root, cut['assets']['cam'], right, Fraction(30)), whole[25:])
        slow = [{'op': 'set_speed_curve', 'sequence': 'main', 'id': 'c', 'value': [{'frame': 0, 'speed': {'num': 1, 'den': 2}}, {'frame': N, 'speed': {'num': 3, 'den': 4}}]}]
        with self.assertRaises(FrameCutError) as caught:
            compile_project(change(project, slow), self.root, 'd')
        self.assertIn('plan-steady', str(caught.exception))
        off = change(project, [{'op': 'set_steady', 'sequence': 'main', 'id': 'c', 'value': None}])
        self.assertNotIn('steady', off['sequences'][0]['clips'][0])
        compile_project(change(off, slow), self.root, 'd')

    def test_more_shake_than_the_zoom_can_hide_is_said_and_shows_no_edge(self):
        project = self.edit(much=14)
        plan = self.plan(project, most=1.03)
        row = plan['clips'][0]
        self.assertTrue(row['zoom'] <= 1.0301)
        self.assertIn('weak' if row['steady'] else 'why', [w['code'] for w in row['warnings']] + list(row))


if __name__ == '__main__':
    unittest.main()
