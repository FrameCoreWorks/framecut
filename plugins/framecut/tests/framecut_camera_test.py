"""HDR and log footage becomes an ordinary picture: published curves, the right brightness, and the same in every view."""
import json
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
import fc_camera  # noqa: E402
from fc_core import FrameCutError, apply_operations, file_hash, validate  # noqa: E402
from fc_faces import source_pictures  # noqa: E402
from fc_media import ffmpeg, ingest, inspect_media  # noqa: E402
from fc_picture import clip_frame  # noqa: E402
from framecut import project_init  # noqa: E402
from PIL import Image  # noqa: E402

# Where each maker puts a grey card (18 %) and white (90 %) in 10-bit code values, computed on 2026-12-24 with
# colour-science 0.4.7 (an independent library); its curves and ours agree to five digits over their whole length.
CARDS = {'slog3': (420, 598), 'vlog': (433, 602), 'clog3': (351, 578), 'flog': (470, 705), 'flog2': (400, 570), 'nlog': (372, 603), 'dlog': (408, 586), 'logc3': (400, 572), 'logc4': (285, 428)}


class CameraTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # The folder of a real project may hold any of these.
        self.root = Path(temp.name) / "Kamil's film, [A&B]; 50% a:b"
        self.root.mkdir()

    def code(self, name, value, tags='bt709:color_primaries=bt709', matrix='bt709'):
        """A clip of one grey: `value` is the 10-bit code that stands in the file."""
        ffmpeg(['-f', 'lavfi', '-i', f'color=black:s=64x64:r=25:d=0.4,format=yuv420p10le,geq=lum={value}:cb=512:cr=512,setparams=range=tv:colorspace={matrix}:color_trc={tags}', '-c:v', 'ffv1', '-color_range', 'tv',
                '-colorspace', matrix, str(self.root / name)])
        return ingest(self.root, name, 'cam')

    def grey(self, asset):
        return source_pictures(self.root, asset, 0, .1, 10, 64)[0][1].getpixel((20, 20))

    def test_the_curves_put_a_grey_card_where_the_maker_says(self):
        for name, (grey, white) in CARDS.items():
            curve, _, _, _ = fc_camera.PROFILES[name]
            with self.subTest(name):
                self.assertAlmostEqual(curve(grey / 1023), .18, delta=.0025)
                self.assertAlmostEqual(curve(white / 1023), .9, delta=.02)
        self.assertAlmostEqual(fc_camera.applelog(.48827), .18, places=3)
        self.assertAlmostEqual(fc_camera.pq_light(.5806888810416109), 203, places=3)
        self.assertAlmostEqual(12 * fc_camera.hlg(.75), 3.179, places=2)

    def test_every_profile_shows_a_grey_card_and_white_alike(self):
        for name in fc_camera.PROFILES:
            with self.subTest(name):
                curve, convert = fc_camera.PROFILES[name][0], fc_camera.converter(name)
                want = {'hlg': (.0476, .265), 'pq': (26, 203)}.get(name, (.18, .9))
                found = [min(range(1024), key=lambda c: abs(curve(c / 1023) - w)) / 1023 for w in want]
                card, white = (convert((v, v, v)) for v in found)
                self.assertAlmostEqual(card[0], .44, delta=.03)
                self.assertTrue(.83 < white[0] < .93, white)
                self.assertLess(max(card) - min(card), .002)
                ramp = [convert((v / 50,) * 3)[1] for v in range(51)]
                self.assertEqual(ramp, sorted(ramp))
                self.assertGreater(ramp[-1], white[1])

    def test_code_values_reach_the_curve_as_the_maker_counts_them(self):
        for name, code in (('slog3', 420), ('logc3', 64 + round(.391 * 876))):
            with self.subTest(name):
                asset = {**self.code(name + '.mkv', code), 'camera': {'profile': name}}
                for channel in self.grey(asset):
                    self.assertAlmostEqual(channel / 255, .447, delta=.012)

    def test_hdr_is_known_by_its_tags(self):
        asset = self.code('hlg.mkv', 64 + round(.75 * 876), 'arib-std-b67:color_primaries=bt2020', 'bt2020nc')
        self.assertEqual(asset['probe']['color_transfer'], 'arib-std-b67')
        self.assertAlmostEqual(self.grey(asset)[1] / 255, .903, delta=.012)
        self.assertAlmostEqual(self.grey({**asset, 'camera': {'profile': 'none'}})[1] / 255, .75, delta=.012)

    def test_exposure_works_on_the_light(self):
        asset = self.code('a.mkv', 420)
        dark, normal, bright = (self.grey({**asset, 'camera': {'profile': 'slog3', 'exposure': e}})[1] for e in (-1, 0, 1))
        self.assertLess(dark, normal - 25)
        self.assertGreater(bright, normal + 25)

    def test_a_strong_colour_keeps_its_tone(self):
        red = fc_camera.converter('hlg')((.75, .1, .1))
        self.assertGreater(red[0], .6)
        self.assertGreater(red[0], 2 * max(red[1:]))
        self.assertTrue(all(0 <= v <= 1 for v in red))

    def cube(self, name='look.cube'):
        steps = [n / 4 for n in range(5)]
        (self.root / name).write_text('LUT_3D_SIZE 5\n' + ''.join(f'{1 - r} {g} {b}\n' for b in steps for g in steps for r in steps))
        return {'lut': {'path': name, 'sha256': file_hash(self.root / name)}}

    def project(self, asset):
        project = project_init(self.root / f'p{len(list(self.root.iterdir()))}.json', 'cam')
        project['assets']['cam'] = asset
        return project

    def test_a_cube_file_of_the_user_is_used_and_watched(self):
        asset = self.code('a.mkv', 64)
        value = self.cube("My look's [1], v:2.cube")
        project, _ = apply_operations(self.project(asset), [{'op': 'set_camera', 'id': 'cam', 'value': value}])
        self.assertGreater(self.grey(project['assets']['cam'])[0], 250)
        validate(project, self.root, True)
        (self.root / value['lut']['path']).write_text('other')
        with self.assertRaises(FrameCutError):
            validate(project, self.root, True)

    def test_wrong_settings_are_refused(self):
        project = self.project(self.code('a.mkv', 420))
        for value in ({}, {'profile': 'kodak'}, {'profile': 'slog3', 'exposure': 9}, {'profile': 'slog3', 'lut': {}}, {'lut': {'path': 'x.txt', 'sha256': '0' * 64}}, {'profile': 'slog3', 'range': 'full'}):
            with self.subTest(value), self.assertRaises(FrameCutError):
                apply_operations(project, [{'op': 'set_camera', 'id': 'cam', 'value': value}])
        back, _ = apply_operations(project, [{'op': 'set_camera', 'id': 'cam', 'value': {'profile': 'slog3'}}, {'op': 'set_camera', 'id': 'cam', 'value': None}])
        self.assertEqual(back['assets'], project['assets'])

    def test_sheets_and_the_edit_show_the_same_picture(self):
        asset = {**self.code('a.mkv', 420), 'camera': {'profile': 'slog3'}}
        result = inspect_media(self.root, asset, self.root / 'analysis')
        self.assertEqual(result['camera'], {'profile': 'slog3'})
        with Image.open(self.root / 'analysis' / result['thumbnails'][0]['file']) as image:
            thumb = image.convert('RGB').getpixel((100, 100))
        event = {'id': 'c', 'asset': 'cam', 'start': 0, 'duration': 5, 'source_in': asset['probe']['start_pts']}
        cut = clip_frame(self.root, asset, event, {'id': 'd', 'width': 64, 'height': 64}, Fraction(25), 2, 60).convert('RGB').getpixel((20, 20))
        for a, b in zip(thumb, cut):
            self.assertLessEqual(abs(a - b), 3)
            self.assertAlmostEqual(b / 255, .447, delta=.012)

    def test_the_command_shows_both_and_writes_the_operations(self):
        project = self.project(self.code('a.mkv', 420))
        (self.root / 'project.json').write_text(json.dumps(project))
        done = subprocess.run([sys.executable, str(RUNTIME / 'framecut.py'), 'camera-colour', str(self.root / 'project.json'), '--assets', 'cam', '--profile', 'slog3', '--exposure', '0.5',
                               '--sheet', 'checks/colour.jpg', '--out', 'colour.json', '--ops-out', 'ops.json'], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(json.loads((self.root / 'ops.json').read_text()), [{'op': 'set_camera', 'id': 'cam', 'value': {'profile': 'slog3', 'exposure': .5}}])
        with Image.open(self.root / 'checks/colour.jpg') as image:
            self.assertGreater(image.width, 900)


if __name__ == '__main__':
    unittest.main()
