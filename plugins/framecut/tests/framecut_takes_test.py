"""Takes are compared by what the camera saw: soft, turned away, dark, restless or missing faces are named, a good take is not."""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from drawn_face import draw_face  # noqa: E402
from fc_core import FrameCutError  # noqa: E402
from fc_media import ffmpeg, ingest  # noqa: E402
from fc_takes import _span, compare_takes  # noqa: E402
from framecut import project_init  # noqa: E402
from PIL import Image, ImageEnhance, ImageFilter  # noqa: E402

FACES = importlib.util.find_spec('onnxruntime') is not None
LINE = [('We', 1.0, 1.2), ('launch', 1.3, 1.6), ('at', 1.7, 1.8), ('nine.', 1.9, 2.4)]


class Takes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = root = Path(cls.temp.name).resolve()
        cls.project = project_init(root / 'project.json', 'takes')

        def scene(turn=0.0, left=380, face=True):
            picture = Image.new('RGB', (960, 540), (84, 98, 106))
            if face:
                head = draw_face(200, turn=turn)
                picture.paste(head, (left, 120), head)
            return picture
        # Two seconds each: good, out of focus, turned away, nobody, dark, restless.
        good = [scene()] * 8
        parts = [good, [p.filter(ImageFilter.GaussianBlur(4)) for p in good], [scene(turn=1.3)] * 8, [scene(face=False)] * 8,
                 [ImageEnhance.Brightness(p).enhance(.6) for p in good], [scene(left=380 + 60 * (i % 2)) for i in range(8)]]
        for n, picture in enumerate(p for part in parts for p in part):
            picture.save(root / f'p{n:03d}.png')
        ffmpeg(['-framerate', '4', '-i', str(root / 'p%03d.png'), '-r', '24', '-c:v', 'libx264', '-crf', '12', '-pix_fmt', 'yuv420p', str(root / 'cam.mp4')])
        cls.project['assets']['cam'] = ingest(root, 'cam.mp4', 'cam')
        words = [{'id': f'w{i}', 'text': t, 'start': a + 4 * k, 'end': b + 4 * k} for i, (k, (t, a, b)) in enumerate((k, w) for k in (0, 1) for w in LINE)]
        cls.project['analyses']['cam'] = {'language': 'en', 'words': words, 'segments': []}

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_pieces_are_named_by_seconds_and_nonsense_stops(self):
        self.assertEqual(_span('cam:1.5-3', self.project, 'other'), {'take': 'cam:1.5-3', 'asset': 'cam', 'in': 1.5, 'out': 3.0})
        for wrong in ('3-1', 'abc', 'nobody:1-2', '4'):
            with self.assertRaises(FrameCutError):
                _span(wrong, self.project, 'cam')

    @unittest.skipUnless(FACES, 'onnxruntime is not installed here')
    def test_each_flaw_is_named_and_the_good_take_is_clean(self):
        sheet = self.root / 'takes.jpg'
        rows = compare_takes(self.project, 'cam', self.root, ['0-2', '2-4', '4-6', '6-8', '8-10', '10-12'], sheet)['groups'][0]
        self.assertEqual(rows[0]['notes'], [])
        for row, words in zip(rows[1:], ('softer', 'looks elsewhere', 'no face', 'darker', 'moves much more')):
            self.assertIn(words, ' '.join(row['notes']), row)
        said_twice = compare_takes(self.project, 'cam', self.root)['groups']
        self.assertEqual([(r['take'], r['in'], r['out']) for r in said_twice[0]], [('s001', 1.0, 2.4), ('s002', 5.0, 6.4)])
        with Image.open(sheet) as page:
            self.assertGreater(page.height, 6 * 168)


if __name__ == '__main__':
    unittest.main()
