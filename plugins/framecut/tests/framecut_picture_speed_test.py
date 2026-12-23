"""Pictures are reduced with a proper filter, stills are drawn once, and pictures made side by side change nothing in the result."""
import random
import subprocess
import sys
import tempfile
import threading
import unittest
from fractions import Fraction
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
import fc_jobs  # noqa: E402
import fc_picture  # noqa: E402
import fc_render  # noqa: E402
from fc_core import FrameCutError, atomic_json, read_json  # noqa: E402
from fc_media import ffmpeg, ingest  # noqa: E402
from fc_picture import clip_frame, encode_clip, still_frames, transform, working_size  # noqa: E402
from fc_render import render  # noqa: E402
from framecut import project_init  # noqa: E402
from PIL import Image, ImageChops, ImageDraw, ImageStat  # noqa: E402

FPS = Fraction(25)
far = lambda a, b: ImageStat.Stat(ImageChops.difference(a.convert('RGB'), b.convert('RGB')).convert('L')).mean[0]
key = lambda *values: [{'frame': f, 'value': v} for f, v in values]


def sign():
    image = Image.new('RGBA', (400, 300))
    pen = ImageDraw.Draw(image)
    pen.ellipse((200, 60, 260, 120), fill=(255, 120, 30, 255))
    pen.text((210, 130), 'FrameCut', fill=(255, 255, 255, 180))
    return image


class Still(unittest.TestCase):
    def frames(self, event, alpha=True, size=(270, 480)):
        delivery = {'width': size[0], 'height': size[1]}
        image = sign()
        quick = list(still_frames(image.tobytes(), image.size, event, delivery, alpha))
        return quick, [transform(image, event, delivery, f, alpha).tobytes() for f in range(event['duration'])]

    def test_every_frame_is_the_one_computed_in_full(self):
        random.seed(4)
        for _ in range(25):
            tracks = {'x': random.uniform(-.7, .7), 'y': random.uniform(-.7, .7), 'scale': random.choice([1, .4, 2.3, 5]),
                      'rotation': random.choice([0, 33, -120, 90]), 'zoom': random.choice([1, 1.7]), 'pan_x': random.random()}
            event = {'id': 'e', 'duration': 1, 'crop': random.choice([[0, 0, 1, 1], [.31, .1, .6, .55]]), 'keyframes': {k: key((0, v)) for k, v in tracks.items()}}
            quick, full = self.frames(event, random.choice([True, False]))
            self.assertEqual(quick, full, event)

    def test_moves_fades_and_grain_are_not_frozen(self):
        for event in ({'id': 'e', 'duration': 6, 'keyframes': {'x': key((0, 0), (5, .3)), 'opacity': key((0, 0), (3, 1))}},
                      {'id': 'e', 'duration': 3, 'effects': [{'id': 'grain', 'version': 1, 'params': {'amount': 40}}]}):
            quick, full = self.frames(event)
            self.assertEqual(quick, full)
            self.assertGreater(len(set(quick)), 2)

    def test_a_still_that_stands_is_drawn_once(self):
        calls, real = [], fc_picture.place
        fc_picture.place = lambda *a: calls.append(1) or real(*a)
        try:
            quick, _ = list(still_frames(sign().tobytes(), (400, 300), {'id': 'e', 'duration': 50, 'keyframes': {'opacity': key((0, 0), (4, 1))}}, {'width': 270, 'height': 480}, True)), None
        finally:
            fc_picture.place = real
        self.assertEqual((len(quick), len(calls)), (50, 1))


class Edges(unittest.TestCase):
    def test_a_slow_push_moves_by_fractions_of_a_pixel(self):
        image = Image.new('RGBA', (400, 300), (0, 0, 0, 255))
        image.paste((255, 255, 255, 255), (80, 70, 180, 170))
        event = {'id': 'e', 'duration': 60, 'fit': 'cover', 'keyframes': {'zoom': key((0, 1), (59, 1.02))}}
        area = [ImageStat.Stat(transform(image, event, {'width': 400, 'height': 300}, f).convert('L')).sum[0] / 255 for f in range(60)]
        steps = [b - a for a, b in zip(area, area[1:])]
        self.assertGreater(min(steps), 0)                           # never stands still, never jumps
        self.assertLess(max(steps), 3 * min(steps))

    def test_a_soft_edge_has_no_dark_rim(self):
        image = Image.new('RGBA', (100, 100), (0, 0, 0, 0))
        image.paste((255, 255, 255, 255), (30, 30, 70, 70))
        shown = transform(image, {'id': 'e', 'duration': 1, 'keyframes': {'scale': key((0, 1.37))}}, {'width': 200, 'height': 200}, 0, True)
        rim = [p for p in zip(*[iter(shown.tobytes())] * 4) if 20 < p[3] < 235]
        self.assertTrue(rim)
        self.assertGreater(min(p[0] for p in rim), 200)

    def test_the_picture_keeps_its_place_and_size(self):
        image = Image.new('RGBA', (200, 100), (200, 40, 40, 255))
        box = lambda e, **d: transform(image, {'id': 'e', 'duration': 1, **e}, {'width': 300, 'height': 300, **d}, 0, True).getchannel('A').point(lambda v: 255 * (v > 127)).getbbox()
        self.assertEqual(box({}), (0, 75, 300, 225))
        self.assertEqual(box({'fit': 'cover'}), (0, 0, 300, 300))
        self.assertEqual(box({'crop': [0, 0, .5, 1]}), (0, 0, 300, 300))
        self.assertEqual(box({'keyframes': {'x': key((0, .5)), 'scale': key((0, .4))}}), (240, 120, 300, 180))
        self.assertEqual(box({'keyframes': {'rotation': key((0, 90))}, 'fit': 'contain'}), (75, 0, 225, 300))
        self.assertIsNone(box({'keyframes': {'x': key((0, 2))}}))


class Reduced(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name).resolve()
        # Rings that get finer outwards: past the delivery's own limit they must turn grey, not into new rings.
        ffmpeg(['-f', 'lavfi', '-i', "color=black:s=1920x1080:r=25:d=0.12,format=gray,geq=lum='128+120*cos(0.0016*((X-960-N*3)^2+(Y-540)^2))'",
                '-c:v', 'libx264', '-crf', '4', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', str(cls.root / 'rings.mp4')])
        cls.asset = ingest(cls.root, 'rings.mp4', 'rings')
        cls.event = {'id': 'r', 'asset': 'rings', 'source_in': 0, 'start': 0, 'duration': 3}

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_a_large_source_gets_no_false_pattern(self):
        small = {'width': 640, 'height': 360}
        self.assertEqual(working_size(self.asset, self.event, small), (640, 360))
        got = clip_frame(self.root, self.asset, self.event, small, FPS, 1, 30)
        ffmpeg(['-i', str(self.root / 'rings.mp4'), '-vf', r"select='eq(n\,1)',scale=640:360:flags=lanczos", '-frames:v', '1', str(self.root / 'right.png')])
        with Image.open(self.root / 'right.png') as right:
            self.assertLess(far(got, right), 5)
        corner = lambda image: ImageStat.Stat(image.convert('L').crop((0, 0, 120, 90))).stddev[0]      # finer than the delivery can show
        self.assertLess(corner(got), 3)
        turned = clip_frame(self.root, self.asset, {**self.event, 'keyframes': {'rotation': key((0, 180))}}, small, FPS, 1, 30)
        self.assertLess(corner(turned), 3)         # the rotated path reads few pixels and relies on the reduced decode

    def test_the_preview_frame_is_the_encoded_frame(self):
        small = {'width': 640, 'height': 360}
        event = {**self.event, 'keyframes': {'zoom': key((0, 1), (2, 1.3))}}
        encode_clip(self.root, self.asset, event, small, FPS, self.root / 'clip.mp4', 60)
        ffmpeg(['-i', str(self.root / 'clip.mp4'), '-vf', r"select='eq(n\,2)'", '-frames:v', '1', str(self.root / 'clip.png')])
        with Image.open(self.root / 'clip.png') as encoded:
            self.assertLess(far(encoded, clip_frame(self.root, self.asset, event, small, FPS, 2, 30)), 4)

    def test_a_zoom_or_crop_keeps_the_pixels_it_needs(self):
        size = lambda event, **d: working_size(self.asset, {**self.event, **event}, {'width': 640, 'height': 360, **d})
        self.assertEqual(size({'keyframes': {'zoom': key((0, 1), (2, 2))}}), (1280, 720))
        self.assertEqual(size({'keyframes': {'zoom': key((0, 4))}}), (1920, 1080))
        self.assertEqual(size({'crop': [0, 0, .5, .5]}), (1280, 720))
        self.assertEqual(size({}, width=1920, height=1080), (1920, 1080))
        self.assertEqual(size({'fit': 'cover'}, width=202, height=360)[1], 360)
        self.assertEqual(size({}, framing={'r': {'keyframes': {'scale': key((0, 1.5))}}}), (960, 540))


class SideBySide(unittest.TestCase):
    def project(self, root):
        p = project_init(root / 'project.json', 'side')
        p.update(deliverables=[{'id': 'd', 'sequence': 'main', 'width': 320, 'height': 180}], authorization='Synthetic local regression render')
        ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=25:d=3', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(root / 'a.mp4')])
        sign().save(root / 'sign.png')
        p['assets'] = {'a': ingest(root, 'a.mp4', 'a'), 'sign': ingest(root, 'sign.png', 'sign')}
        clips = [{'id': f'c{i}', 'asset': 'a', 'start': 10 * i, 'duration': 10, 'source_in': 6000 * i} for i in range(5)]
        p['sequences'] = [{'id': 'main', 'fps': {'num': 25, 'den': 1}, 'duration': 50, 'clips': clips, 'overlays': [
            {'id': 'o', 'asset': 'sign', 'start': 5, 'duration': 30, 'source_in': 0, 'rect': [0, 0, 1, 1], 'alpha': 'straight'}]}]
        return p

    def test_the_film_is_the_same_with_one_worker_or_more(self):
        films, workers = [], fc_render.picture_workers
        try:
            for n in (1, 4):
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp).resolve()
                    fc_render.picture_workers = lambda n=n: n
                    render(self.project(root), root, 'd', 'out')
                    films.append(subprocess.run(['ffmpeg', '-v', 'error', '-i', str(root / 'out/video.mp4'), '-an', '-f', 'framemd5', '-'], capture_output=True, text=True).stdout)
        finally:
            fc_render.picture_workers = workers
        self.assertGreater(len(films[0].splitlines()), 50)
        self.assertEqual(films[0], films[1])

    def test_a_failure_stops_the_queue_and_is_reported(self):
        started, real = [], fc_render.video_clip

        def broken(root, asset, event, *rest):
            started.append(event['id'])
            raise FrameCutError('render_failed', event['id'])
        try:
            fc_render.video_clip, workers, fc_render.picture_workers = broken, fc_render.picture_workers, lambda: 1
            with self.assertRaises(FrameCutError) as caught:
                p = {'assets': {'a': {}}}
                clips = [{'id': f'c{i}', 'asset': 'a'} for i in range(50)]
                fc_render.pictures(None, p, {'fps': {'num': 25, 'den': 1}, 'clips': clips}, {'width': 2, 'height': 2}, None)
        finally:
            fc_render.video_clip, fc_render.picture_workers = real, workers
        self.assertEqual(str(caught.exception), 'c0')
        self.assertLess(len(started), 51)

    def test_a_job_shows_one_stage_and_every_worker_hears_a_cancel(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder, stopped = Path(tmp), []
            fc_jobs._CURRENT = folder, {'id': 'j'}
            try:
                fc_jobs.checkpoint('picture:one', frame=0, total=10)

                def other():
                    fc_jobs.checkpoint(frame=7, total=9, force=True)
                    atomic_json(folder / 'cancel.json', {})
                    try:
                        fc_jobs.checkpoint()
                    except FrameCutError as error:
                        stopped.append(error.code)
                worker = threading.Thread(target=other)
                worker.start(); worker.join()
                state = read_json(folder / 'state.json')
                self.assertEqual((state['stage'], state['frame'], state['total_frames']), ('picture:one', 0, 10))
                self.assertEqual(stopped, ['cancelled'])
            finally:
                fc_jobs._CURRENT = None


if __name__ == '__main__':
    unittest.main()
