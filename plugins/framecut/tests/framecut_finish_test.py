"""Finishing: grade, moving grain, shots matched to each other, and camera-move transitions that render as their storyboard still."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from fc_board import preview_frame  # noqa: E402
from fc_colour import apart, apply_curves, distance, grain, measure, table  # noqa: E402
from fc_core import apply_operations, validate  # noqa: E402
from fc_effects import picture  # noqa: E402
from fc_media import ffmpeg, ingest  # noqa: E402
from fc_moves import MOVES, ease, move  # noqa: E402
from fc_render import render  # noqa: E402
from framecut import project_init  # noqa: E402
from PIL import Image, ImageChops, ImageStat  # noqa: E402

grade = lambda **p: [{'id': 'grade', 'version': 1, 'params': p}]
one = lambda colour, effects, frame=0: picture(Image.new('RGBA', (8, 8), (*colour, 255)), effects, frame).getpixel((4, 4))[:3]
far = lambda a, b: ImageStat.Stat(ImageChops.difference(a.convert('RGB'), b.convert('RGB')).convert('L')).mean[0]


class Grade(unittest.TestCase):
    def test_neutral_values_change_nothing(self):
        ramp = Image.merge('RGBA', [Image.linear_gradient('L')] * 3 + [Image.new('L', (256, 256), 255)])
        self.assertEqual(picture(ramp, grade()).tobytes(), ramp.tobytes())

    def test_every_control_goes_its_way(self):
        grey = (110, 110, 110)
        self.assertGreater(one(grey, grade(exposure=1))[0], 140)
        warm, cool = one(grey, grade(temperature=50)), one(grey, grade(temperature=-50))
        self.assertGreater(warm[0], warm[2] + 20)
        self.assertGreater(cool[2], cool[0] + 20)
        magenta = one(grey, grade(tint=60))
        self.assertGreater(magenta[0], magenta[1] + 10)
        self.assertEqual(one((0, 0, 0), grade(shadows=100)), (0, 0, 0))
        self.assertGreater(one((0, 0, 0), grade(fade=100))[0], 30)
        dark, light = one((60,) * 3, grade(split=100)), one((190,) * 3, grade(split=100))
        self.assertGreater(dark[2], dark[0])
        self.assertGreater(light[0], light[2])

    def test_a_warmer_light_keeps_its_brightness(self):
        r, g, b = one((110, 110, 110), grade(temperature=60))
        luma = sum(w * (v / 255) ** 2.4 for w, v in zip((.2126, .7152, .0722), (r, g, b))) ** (1 / 2.4) * 255
        self.assertAlmostEqual(luma, 110, delta=2)

    def test_curves_never_fold_back_and_white_stays_white(self):
        for name, ends in (('exposure', (-3, 3)), ('tone_contrast', (-100, 100)), ('shadows', (-100, 100)), ('highlights', (-100, 100)), ('fade', (100,)), ('split_tone', (-100, 100))):
            for value in ends:
                for channel in range(3):
                    curve = table(((name, value),))[256 * channel:256 * channel + 256]
                    self.assertEqual(curve, sorted(curve), (name, value))
        self.assertEqual(one((255, 255, 255), grade(exposure=2)), (255, 255, 255))
        self.assertLess(one((200, 200, 200), grade(exposure=1))[0], 255)

    def test_grain_moves_repeats_exactly_and_keeps_alpha(self):
        plate = Image.new('RGBA', (320, 180), (120, 110, 100, 255))
        plate.putalpha(Image.linear_gradient('L').resize((320, 180)))
        a, b, again = (grain(plate, 30, n) for n in (0, 1, 0))
        self.assertEqual(a.tobytes(), again.tobytes())
        self.assertGreater(far(a, b), 1)
        self.assertEqual(a.getchannel('A').tobytes(), plate.getchannel('A').tobytes())
        self.assertLess(abs(ImageStat.Stat(a).mean[0] - 120), 1.5)
        black = Image.new('RGBA', (320, 180), (0, 0, 0, 255))
        self.assertLess(far(grain(black, 30, 0), black), 1)


class Moves(unittest.TestCase):
    def test_a_move_starts_on_one_shot_lands_on_the_other_and_blurs_between(self):
        a = Image.new('RGB', (320, 180), '#203040')
        a.paste('#e0e0e0', (40, 40, 60, 140))
        b = Image.new('RGB', (320, 180), '#604020')
        b.paste('#10e040', (240, 60, 300, 90))
        for style in MOVES:
            frames = [move(Image, a, b, n, 10, style) for n in range(11)]
            self.assertLess(far(frames[0], a), 1.5, style)
            self.assertLess(far(frames[10], b), 1.5, style)
            self.assertGreater(min(far(frames[5], a), far(frames[5], b)), 3, style)
        self.assertEqual((ease(0), ease(.5), ease(1)), (0, .5, 1))


class Film(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name).resolve()
        cls.p = project_init(cls.root / 'project.json', 'finish')
        cls.p.update(deliverables=[{'id': 'wide', 'sequence': 'main', 'width': 320, 'height': 180}], authorization='Synthetic local regression render')
        # The same grey wall under a busy sign, twice: the second camera is a stop darker and too warm. A sine keeps the audio path in play.
        wall = "testsrc2=s=320x180:r=30:d=3,drawbox=y=70:h=110:color=0x8a8a8a:t=fill"
        ffmpeg(['-f', 'lavfi', '-i', wall, '-f', 'lavfi', '-i', 'sine=440:d=3', '-c:v', 'libx264', '-crf', '12', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(cls.root / 'a.mp4')])
        ffmpeg(['-i', str(cls.root / 'a.mp4'), '-vf', 'colorchannelmixer=rr=.93:gg=.88:bb=.8', '-c:v', 'libx264', '-crf', '12', '-pix_fmt', 'yuv420p', '-c:a', 'copy', str(cls.root / 'b.mp4')])
        for name in 'ab':
            cls.p['assets'][name] = ingest(cls.root, f'{name}.mp4', name)
        cls.p['sequences'] = [cls.sequence('whip_left')]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @staticmethod
    def sequence(style):
        return {'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': 70, 'clips': [
            {'id': 'one', 'asset': 'a', 'start': 0, 'duration': 30, 'source_in': 0},
            {'id': 'two', 'asset': 'b', 'start': 20, 'duration': 30, 'source_in': 0, 'transition': 10, 'transition_style': style},
            {'id': 'three', 'asset': 'a', 'start': 40, 'duration': 30, 'source_in': 0, 'transition': 10}]}

    def frame(self, video, number):
        out = self.root / f'f{number}.png'
        ffmpeg(['-y', '-i', str(self.root / video), '-vf', f"select='eq(n,{number})'", '-frames:v', '1', str(out)])
        with Image.open(out) as image:
            return image.convert('RGB')

    def test_the_render_is_the_storyboard_and_nothing_shifts(self):
        validate(self.p)
        render(self.p, self.root, 'wide', 'whip')
        count = subprocess.run(['ffprobe', '-v', 'error', '-count_frames', '-select_streams', 'v', '-show_entries', 'stream=nb_read_frames', '-of', 'csv=p=0', str(self.root / 'whip/video.mp4')], capture_output=True, text=True)
        self.assertEqual(count.stdout.strip().strip(','), '70')
        for number in (10, 19, 22, 25, 28, 30, 35, 45, 60):        # around the move, after it, and in the dissolve that follows
            preview_frame(self.p, self.root, 'wide', number, f'p{number}.png')
            with Image.open(self.root / f'p{number}.png') as still:
                self.assertLess(far(self.frame('whip/video.mp4', number), still), 5, number)

    def test_two_cameras_are_measured_and_matched(self):
        done = subprocess.run([sys.executable, '-B', str(RUNTIME / 'framecut.py'), 'check-colour', str(self.write()), '--sequence', 'main', '--match', 'one', '--shots', 'two',
                               '--out', 'colour.json', '--ops-out', 'ops.json', '--sheet', 'colour.jpg'], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        result = json.loads((self.root / 'colour.json').read_text())
        self.assertEqual([(j['from'], j['to']) for j in result['near_misses']], [('one', 'two'), ('two', 'three')])
        two = result['matched'][0]
        self.assertGreater(two['grade']['exposure'], .4)
        self.assertLess(two['grade']['temperature'], -5)
        self.assertLess(sum(two['still_apart'].values()), sum(two['was_apart'].values()) / 2)
        self.assertTrue((self.root / 'colour.jpg').is_file())
        after, _ = apply_operations(self.p, json.loads((self.root / 'ops.json').read_text()))
        self.assertEqual([e['id'] for e in after['sequences'][0]['clips'][1]['effects']], ['grade'])

    def write(self):
        path = self.root / 'project.json'
        path.write_text(json.dumps(self.p))
        return path

    def test_the_grade_goes_before_the_grain_and_after_own_corrections(self):
        from fc_colour import check_colour
        p = json.loads(json.dumps(self.p))
        p['sequences'][0]['clips'][1]['effects'] = [{'id': 'contrast', 'version': 1, 'params': {'amount': 1.05}}, {'id': 'grain', 'version': 1, 'params': {'amount': 20}}]
        ops = check_colour(p, 'main', self.root, 'one', ['two'])['operations']
        self.assertEqual([e['id'] for e in ops[0]['value']], ['contrast', 'grade', 'grain'])

    def test_another_place_is_left_alone(self):
        from fc_colour import check_colour
        p = json.loads(json.dumps(self.p))
        p['sequences'][0]['clips'][1]['effects'] = grade(exposure=-3)
        result = check_colour(p, 'main', self.root, 'one', ['two'])
        self.assertIn('skipped', result['matched'][0])
        self.assertEqual((result['operations'], result['near_misses']), ([], []))


if __name__ == '__main__':
    unittest.main()
