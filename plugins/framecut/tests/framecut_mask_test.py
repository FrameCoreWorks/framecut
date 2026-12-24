"""An effect in one part of the picture only: where it works, that it stays on its thing through moves, cuts and framing, and that a lost thing is said."""
import importlib.util
import math
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / 'skills/framecut/assets/framecut'), str(HERE)]
from drawn_face import draw_face  # noqa: E402
from fc_core import FrameCutError, apply_operations  # noqa: E402
from fc_mask import plan_mask  # noqa: E402
from fc_media import ingest  # noqa: E402
from fc_picture import clip_frame, pillow  # noqa: E402
from fc_render import compile_project  # noqa: E402
from framecut import project_init  # noqa: E402

Image = pillow()
NUMPY = importlib.util.find_spec('numpy') is not None
FACES = importlib.util.find_spec('onnxruntime') is not None
W, H, N = 640, 360, 60


def noise(w, h, seed, cell=6):
    rng = random.Random(seed)
    small = Image.new('RGB', (math.ceil(w / cell), math.ceil(h / cell)))
    small.putdata([(v, v, v) for v in (rng.choice((40, 200)) for _ in range(small.width * small.height))])
    return small.resize((small.width * cell, small.height * cell), 0).crop((0, 0, w, h))


def plate(i):
    """Where the number plate is in frame i: it drives through the picture and comes nearer."""
    return 80 + 5 * i, 150 + 1.2 * i, 1 + .008 * i


def film(path, thing, where=plate, hidden=(), hand=None):
    wall, raw = noise(W, H, 1, 24).point([80 + v // 4 for v in range(256)] * 3), bytearray()
    for i in range(N):
        picture = wall.copy()
        if i not in hidden:
            x, y, size = where(i)
            one = thing.resize((round(thing.width * size), round(thing.height * size)), Image.Resampling.BICUBIC)
            picture.paste(one, (round(x), round(y)), one if one.mode == 'RGBA' else None)
        if hand and 15 <= i < 45:
            # A hand comes in from the right, stays before the thing for a moment and leaves again.
            x, y, _ = where(i)
            picture.paste(hand, (round(x + 12 * abs(i - 30) - 20), round(y - 60)))
        raw += picture.tobytes()
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-r', '30', '-i', '-', '-c:v', 'libx264', '-crf', '10', '-pix_fmt', 'yuv420p',
                    '-vf', 'scale=out_color_matrix=bt709:out_range=tv,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709', str(path)], input=bytes(raw), check=True)


def detail(picture):
    """How much fine detail a part has: the plate has a lot, a blurred plate has none."""
    grey = picture.convert('L')
    values, w = grey.tobytes(), grey.width
    return sum(abs(a - b) for k, (a, b) in enumerate(zip(values, values[1:])) if (k + 1) % w) / len(values)


class MaskTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def edit(self, thing=None, **how):
        film(self.root / 'cam.mp4', thing or noise(96, 48, 7), **how)
        project = project_init(self.root / 'project.json', 'film')
        project['assets']['cam'] = ingest(self.root, 'cam.mp4', 'cam')
        project['sequences'] = [{'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': N, 'clips': [{'id': 'c', 'asset': 'cam', 'start': 0, 'duration': N, 'source_in': 0}]}]
        project['deliverables'] = [{'id': 'd', 'sequence': 'main', 'width': W, 'height': H}]
        return project

    def plan(self, project, on, effect='blur', **more):
        return plan_mask(project, 'main', 'c', self.root, self.root / 'media/masks', on, effect, **more)

    def frame(self, project, n, clip=0):
        event = project['sequences'][0]['clips'][clip]
        return clip_frame(self.root, project['assets'][event['asset']], event, project['deliverables'][0], 30, n, 60).convert('RGB')

    def still_mask(self, project, **mask):
        effect = {'id': 'grade', 'version': 1, 'params': {'exposure': 2}, 'mask': {'shape': 'box', 'rect': [.25, .25, .5, .5], **mask}}
        return apply_operations(project, [{'op': 'set_effects', 'sequence': 'main', 'id': 'c', 'value': [effect]}])[0]

    def test_the_effect_stays_inside_and_the_rest_is_untouched(self):
        project = self.edit()
        plain, lit = self.frame(project, 0), self.frame(self.still_mask(project), 0)
        self.assertEqual(plain.crop((0, 0, W, 85)).tobytes(), lit.crop((0, 0, W, 85)).tobytes())
        self.assertGreater(lit.getpixel((400, 250))[0], plain.getpixel((400, 250))[0] + 40)
        turned = self.frame(self.still_mask(project, outside=True), 0)
        self.assertEqual(turned.getpixel((400, 250)), plain.getpixel((400, 250)))
        self.assertGreater(turned.getpixel((20, 20))[0], plain.getpixel((20, 20))[0] + 40)

    def test_an_ellipse_leaves_the_corners_and_a_feather_fades(self):
        project = self.edit()
        plain = self.frame(project, 0)
        hard, soft = self.frame(self.still_mask(project, shape='ellipse'), 0), self.frame(self.still_mask(project, feather=.3), 0)
        self.assertEqual(hard.getpixel((165, 95)), plain.getpixel((165, 95)))
        self.assertGreater(hard.getpixel((320, 95))[0], plain.getpixel((320, 95))[0] + 30)
        step = [soft.getpixel((320, y))[0] - plain.getpixel((320, y))[0] for y in (20, 60, 90)]
        self.assertTrue(0 <= step[0] < step[1] < step[2], step)
        self.assertGreater(step[2], 30)

    def test_the_mask_goes_with_the_picture_through_crop_zoom_and_turn(self):
        project = self.edit()
        clip = project['sequences'][0]['clips'][0]
        clip.update(crop=[.2, .1, .6, .6], keyframes={'zoom': [{'frame': 0, 'value': 1.3}], 'rotation': [{'frame': 0, 'value': 20}]})
        dark = {'id': 'grade', 'version': 1, 'params': {'exposure': -3}, 'mask': {'shape': 'box', 'rect': [.45, .3, .1, .1]}}
        changed = apply_operations(project, [{'op': 'set_effects', 'sequence': 'main', 'id': 'c', 'value': [dark]}])[0]
        before, after = self.frame(project, 0), self.frame(changed, 0)
        spots = [(x, y) for y in range(0, H, 4) for x in range(0, W, 4) if before.getpixel((x, y))[0] - after.getpixel((x, y))[0] > 25]
        # The middle of the mask, taken through the same way as the picture: crop, zoom, turn.
        scale = 1 / (.6 / 1.3)
        x, y = (.5 - .5) * W * scale, (.35 - .4) * H * scale
        a = math.radians(20)
        middle = W / 2 + x * math.cos(a) - y * math.sin(a), H / 2 + x * math.sin(a) + y * math.cos(a)
        found = [sum(p[k] for p in spots) / len(spots) for k in (0, 1)]
        self.assertLess(math.dist(found, middle), 4, (found, middle))

    def test_wrong_masks_are_refused(self):
        project = self.edit()
        for wrong in ({'shape': 'star'}, {'rect': [0, 0, 0, .5]}, {'feather': 3}, {'path': {'path': 'x.json', 'sha256': 'a'}}, {'colour': 1}):
            with self.assertRaises(FrameCutError):
                self.still_mask(project, **wrong)

    @unittest.skipUnless(NUMPY, 'needs numpy')
    def test_a_marked_thing_is_followed_and_never_readable(self):
        project = self.edit()
        plan = self.plan(project, [80 / W, 150 / H, 96 / W, 48 / H], shape='box')
        self.assertEqual(plan['lost'], [])
        changed = apply_operations(project, plan['operations'])[0]
        for n in (0, 7, 20, 33, 47, 59):
            x, y, size = plate(n)
            box = round(x), round(y), round(x + 96 * size), round(y + 48 * size)
            plain, hidden = self.frame(project, n), self.frame(changed, n)
            self.assertLess(detail(hidden.crop(box)), .2 * detail(plain.crop(box)), n)
            self.assertEqual(plain.crop((0, 0, W, 60)).tobytes(), hidden.crop((0, 0, W, 60)).tobytes())

    @unittest.skipUnless(NUMPY, 'needs numpy')
    def test_marked_in_the_middle_it_is_followed_both_ways_and_survives_a_cut(self):
        project = self.edit()
        x, y, size = plate(30)
        plan = self.plan(project, [x / W, y / H, 96 * size / W, 48 * size / H], at=1.0, shape='box')
        changed = apply_operations(project, plan['operations'])[0]
        changed = apply_operations(changed, [{'op': 'split_clip', 'sequence': 'main', 'id': 'c', 'value': {'frame': 40, 'right_id': 'c2'}}])[0]
        for clip, n, real in ((0, 3, 3), (1, 0, 40), (1, 15, 55)):
            x, y, size = plate(real)
            box = round(x), round(y), round(x + 96 * size), round(y + 48 * size)
            self.assertLess(detail(self.frame(changed, n, clip).crop(box)), .2 * detail(self.frame(project, real).crop(box)), real)

    @unittest.skipUnless(NUMPY, 'needs numpy')
    def test_a_thing_that_disappears_is_reported(self):
        plan = self.plan(self.edit(hidden=range(30, 45)), [80 / W, 150 / H, 96 / W, 48 / H])
        self.assertTrue(plan['lost'])
        first, last = plan['lost'][0]['from'], plan['lost'][-1]['to']
        self.assertAlmostEqual(first, 1.0, delta=.1)
        self.assertGreaterEqual(last, 1.4)

    @unittest.skipUnless(NUMPY, 'needs numpy')
    def test_a_hand_in_front_does_not_take_the_mask_along(self):
        still = lambda i: (260, 150, 1)
        project = self.edit(where=still, hand=noise(140, 170, 9, 14))
        plan = self.plan(project, [260 / W, 150 / H, 96 / W, 48 / H], shape='box')
        self.assertTrue(plan['lost'])
        changed = apply_operations(project, plan['operations'])[0]
        box = (260, 150, 356, 198)
        for n in (5, 46, 59):
            self.assertLess(detail(self.frame(changed, n).crop(box)), .2 * detail(self.frame(project, n).crop(box)), n)

    @unittest.skipUnless(NUMPY, 'needs numpy')
    def test_frames_that_were_not_followed_are_refused_not_shown(self):
        project = self.edit()
        project['sequences'][0]['clips'][0].update(duration=30)
        project['sequences'][0]['duration'] = 30
        changed = apply_operations(project, self.plan(project, [80 / W, 150 / H, 96 / W, 48 / H])['operations'])[0]
        changed['sequences'][0]['clips'][0].update(duration=60)
        changed['sequences'][0]['duration'] = 60
        with self.assertRaisesRegex(FrameCutError, 'plan-mask'):
            compile_project(changed, self.root, 'd')

    @unittest.skipUnless(NUMPY, 'needs numpy')
    def test_a_second_run_replaces_the_first_and_keeps_other_effects(self):
        project = self.edit()
        project['sequences'][0]['clips'][0]['effects'] = [{'id': 'contrast', 'version': 1, 'params': {}}]
        for on in ([.1, .4, .2, .2], [.12, .4, .2, .2]):
            project = apply_operations(project, self.plan(project, on, follow=False)['operations'])[0]
        effects = project['sequences'][0]['clips'][0]['effects']
        self.assertEqual([e['id'] for e in effects], ['contrast', 'blur'])
        self.assertAlmostEqual(effects[1]['mask']['rect'][0], .11)     # a hiding mask is a tenth larger than what was marked

    @unittest.skipUnless(FACES, 'onnxruntime is not installed here')
    def test_a_face_is_found_and_hidden_wherever_it_goes(self):
        head = draw_face(90)
        project = self.edit(head, where=lambda i: (60 + 7 * i, 100, 1))
        plan = self.plan(project, 'faces', python=sys.executable)
        self.assertEqual(plan['people'], 1)
        changed = apply_operations(project, plan['operations'])[0]
        for n in (0, 15, 31, 59):
            box = 60 + 7 * n + 15, 100 + 35, 60 + 7 * n + 75, 100 + 95
            self.assertLess(detail(self.frame(changed, n).crop(box)), .5 * detail(self.frame(project, n).crop(box)), n)

    @unittest.skipUnless(FACES, 'onnxruntime is not installed here')
    def test_no_face_is_said(self):
        with self.assertRaisesRegex(FrameCutError, 'No face'):
            self.plan(self.edit(), 'faces', python=sys.executable)

    @unittest.skipUnless(NUMPY, 'needs numpy')
    def test_from_the_command_line(self):
        project = self.edit()
        import json
        (self.root / 'project.json').write_text(json.dumps(project))
        def cli(*args):
            done = subprocess.run([sys.executable, str(HERE.parent / 'skills/framecut/assets/framecut/framecut.py'), *map(str, args)], text=True, capture_output=True)
            return done.returncode, json.loads(done.stdout or done.stderr)
        code, told = cli('plan-mask', self.root / 'project.json', '--sequence', 'main', '--clip', 'c', '--on', f'{80 / W},{150 / H},{96 / W},{48 / H}', '--effect', 'grade', '--param', 'exposure=1.5',
                         '--outside', '--out', 'mask.json', '--ops-out', 'mask-ops.json', '--sheet', 'mask.jpg')
        self.assertEqual(code, 0, told)
        self.assertEqual((told['effect']['params'], told['effect']['mask']['outside']), ({'exposure': 1.5}, True))
        with Image.open(self.root / 'mask.jpg') as board:
            self.assertGreater(board.width, 900)
        code, told = cli('apply', self.root / 'project.json', '--ops', self.root / 'mask-ops.json', '--base-revision', project['revision'], '--reason', 'mask')
        self.assertEqual(code, 0, told)


if __name__ == '__main__':
    unittest.main()
