"""What is written on the picture is measured against what is beside it: weak places are named, readable ones are not."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from fc_core import FrameCutError, validate  # noqa: E402
from fc_legibility import check_legibility, weak_places  # noqa: E402
from fc_media import ffmpeg, has_filter, ingest  # noqa: E402
from fc_picture import clip_frame  # noqa: E402
from framecut import project_init  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

SIZE = (540, 960)


def card(text='00:20 NIGHT', fill=(255, 255, 255, 255), outline=0, shade=0, size=48):
    """A transparent card with a line of text, optionally outlined or on a soft dark field."""
    image = Image.new('RGBA', SIZE)
    draw = ImageDraw.Draw(image)
    if shade:
        draw.rectangle((30, 80, 510, 200), fill=(0, 0, 0, shade))
    font = ImageFont.load_default(size)
    draw.text((60, 110), text, fill=fill, font=font, stroke_width=outline, stroke_fill=(10, 10, 10, 255))
    return image


def on(ground, layer):
    base = Image.new('RGBA', SIZE, ground)
    base.alpha_composite(layer)
    return weak_places(base, layer.getchannel('A'))


class Measure(unittest.TestCase):
    def test_sidecars_and_opaque_inserts_do_not_use_up_the_text_samples(self):
        from fc_legibility import moments
        seq = {'duration': 120, 'clips': [], 'overlays': [{'start': 0, 'duration': 30, 'alpha': 'opaque'}],
               'captions': {'enabled': False}}
        plan = {'captions': {'groups': [[{'start': 50, 'end': 80}]]}, 'deliverable': {}}
        self.assertEqual(moments(seq, plan), ([], 0))
        seq['captions']['enabled'] = True
        self.assertTrue(moments(seq, plan)[0])
        plan['deliverable']['captions'] = False
        self.assertEqual(moments(seq, plan), ([], 0))
        seq['texts'] = [{'start': 20, 'duration': 20}]
        frames, _ = moments(seq, plan)
        self.assertTrue(all(20 <= frame < 40 for frame in frames))
        self.assertTrue(min(frames) < 30 <= max(frames))

    def test_white_on_a_pale_sky_is_lost_and_on_night_is_not(self):
        places, cells = on('#d9e2ea', card())
        self.assertEqual(len(places), 1)
        self.assertLess(places[0]['contrast'], 1.8)
        self.assertGreater(places[0]['lost'], .8)
        left, top, right, bottom = places[0]['box']
        self.assertTrue(50 < left < 80 and 100 < top < 140 and right < 480 and bottom < 180, places)
        self.assertGreater(cells, 5)
        self.assertEqual(on('#101820', card())[0], [])

    def test_an_outline_or_a_dark_field_makes_the_same_words_readable(self):
        self.assertEqual(on('#d9e2ea', card(outline=4))[0], [])
        self.assertEqual(on('#d9e2ea', card(shade=170))[0], [])

    def test_outline_cut_by_the_grid_and_a_separate_faint_rule(self):
        layer = Image.new('RGBA', (360, 640))
        pen = ImageDraw.Draw(layer)
        pen.rectangle((80, 80, 240, 101), fill='#101010')
        pen.rectangle((82, 82, 238, 99), fill='white')

        def measure():
            base = Image.new('RGBA', layer.size, '#273038')
            base.alpha_composite(layer)
            return weak_places(base, layer.getchannel('A'))

        # Only the bottom two pixels fall below a cell boundary at y=100.
        places, cells = measure()
        self.assertGreater(cells, 8)
        self.assertEqual(places, [])
        pen.line((80, 99, 240, 99), fill=(0, 0, 0, 0))
        places, count = measure()
        self.assertEqual(count, cells)
        self.assertEqual([p['box'] for p in places], [(80, 100, 241, 102)])

    def test_slightly_transparent_thin_letters_are_measured_too(self):
        self.assertTrue(on('#d9e2ea', card(fill=(255, 255, 255, 215), size=30))[0])

    def test_only_the_half_over_the_bright_side_is_named(self):
        base = Image.new('RGBA', SIZE, '#101820')
        base.paste('#e8edf0', (220, 0, 540, 960))
        layer = card()
        base.alpha_composite(layer)
        places, _ = weak_places(base, layer.getchannel('A'))
        self.assertEqual(len(places), 1)
        self.assertGreater(places[0]['box'][0], 180)

    def test_what_a_later_layer_covers_is_not_this_layers_fault(self):
        base, layer = Image.new('RGBA', SIZE, '#101820'), card()
        base.alpha_composite(layer)
        base.paste('#ffffff', (40, 90, 520, 190))
        cover = Image.new('L', SIZE)
        cover.paste(255, (40, 90, 520, 190))
        self.assertTrue(weak_places(base, layer.getchannel('A'))[0])
        self.assertEqual(weak_places(base, layer.getchannel('A'), cover)[0], [])


@unittest.skipUnless(has_filter('ass'), 'FFmpeg without libass')
class WritingClock(unittest.TestCase):
    def test_one_frame_titles_alternate_at_the_actual_film_rate(self):
        from fc_captions import ass_document, writing_filter
        seq = {'duration': 40, 'texts': [{'id': f't{i}', 'text': 'Now', 'size': .2, 'animation': 'none',
                                         'start': i, 'duration': 1} for i in range(0, 40, 2)]}
        delivery = {'width': 160, 'height': 90}
        captions = {'groups': []}
        with tempfile.TemporaryDirectory() as tmp:
            for num, den in ((25, 1), (30, 1), (30000, 1001), (120, 1)):
                seq['fps'] = {'num': num, 'den': den}
                document, _ = ass_document({}, seq, delivery, captions)
                plan = {'sequence': seq, 'captions': captions, 'deliverable': delivery, 'ass': document}
                raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'color=black:s=160x90:r={num}/{den}',
                                               '-vf', writing_filter(Path(tmp), plan), '-frames:v', '40', '-fps_mode', 'passthrough',
                                               '-threads', '1', '-f', 'rawvideo', '-pix_fmt', 'gray', '-'], cwd=tmp)
                size = 160 * 90
                visible = [max(raw[i:i + size]) > 120 for i in range(0, len(raw), size)]
                self.assertEqual(visible, [True, False] * 20, (num, den))

    def test_the_preview_and_both_controls_obey_the_exclusive_end_frame(self):
        from fc_board import add_writing
        from fc_captions import ass_document
        seq = {'fps': {'num': 25, 'den': 1}, 'texts': [{'id': 't', 'text': 'Now', 'animation': 'none', 'start': 7, 'duration': 26}]}
        plan = {'sequence': seq, 'ass': ass_document({}, seq, {'width': 160, 'height': 90}, {'groups': []})[0]}
        with tempfile.TemporaryDirectory() as tmp:
            for at in (7, 32, 33):
                pictures = add_writing(Path(tmp), plan, at, 30, [Image.new('RGB', (160, 90))] * 3)
                self.assertEqual([bool(p.getbbox()) for p in pictures], [at < 33] * 3)


class Film(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = root = Path(cls.temp.name).resolve()
        for name, colour in (('night', '0x101820'), ('sky', '0xd9e2ea')):
            ffmpeg(['-f', 'lavfi', '-i', f'color={colour}:s=540x960:r=25:d=2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(root / f'{name}.mp4')])
        card().save(root / 'label.png')
        project = project_init(root / 'project.json', 'written')
        for name, file in (('night', 'night.mp4'), ('sky', 'sky.mp4'), ('label', 'label.png')):
            project['assets'][name] = ingest(root, file, name)
        project['sequences'] = [{'id': 'main', 'fps': {'num': 25, 'den': 1}, 'duration': 100,
                                 'clips': [{'id': 'c1', 'asset': 'night', 'source_in': 0, 'start': 0, 'duration': 50},
                                           {'id': 'c2', 'asset': 'sky', 'source_in': 0, 'start': 50, 'duration': 50}],
                                 'overlays': [{'id': 'label', 'asset': 'label', 'source_in': 0, 'start': 0, 'duration': 100, 'rect': [0, 0, 1, 1], 'alpha': 'straight'}]}]
        project['deliverables'] = [{'id': 'tall', 'sequence': 'main', 'width': 540, 'height': 960}]
        cls.project = validate(project)
        (root / 'project.json').write_text(json.dumps(cls.project))

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_a_label_that_runs_over_a_cut_is_weak_only_in_the_bright_shot(self):
        result = check_legibility(self.project, self.root, 'tall', self.root / 'weak.jpg')
        self.assertEqual([f['layer'] for f in result['findings']], ['label'])
        self.assertTrue(all(at >= 2 for at in result['findings'][0]['at_seconds']))
        with Image.open(self.root / 'weak.jpg') as sheet:
            self.assertGreater(sheet.width, 600)

    def test_face_batches_keep_every_reading_and_the_same_review_sheet(self):
        from unittest.mock import patch
        from PIL import Image
        batches = []

        def faces(pictures, *args):
            batches.append(len(pictures))
            return [[{'box': [.1, .1, .5, .5], 'eyes': [.3, .2], 'mouth': [.3, .5]}] for _ in pictures]

        def frame(project, root, plan, number, timeout):
            picture = Image.new('RGB', (540, 960), (number, 80, 40))
            return picture, {'label': Image.new('L', picture.size, 255)}, picture

        with patch('fc_legibility.look', frame), patch('fc_faces.find_faces', faces), patch('fc_legibility.weak_places', return_value=([], 7)):
            whole = check_legibility(self.project, self.root, 'tall', self.root / 'all.jpg')
            self.assertEqual(batches, [whole['frames_measured']])
            batches.clear()
            with patch('fc_legibility.PICTURE_BYTES', 1):
                split = check_legibility(self.project, self.root, 'tall', self.root / 'split.jpg')
            self.assertEqual(batches, [1] * whole['frames_measured'])
        self.assertEqual(split, whole)
        self.assertEqual(len(split['findings'][0]['at_seconds']), split['frames_measured'])
        self.assertEqual((self.root / 'all.jpg').read_bytes(), (self.root / 'split.jpg').read_bytes())

    def test_a_still_is_the_same_picture_at_every_frame(self):
        event = self.project['sequences'][0]['overlays'][0]
        first, late = (clip_frame(self.root, self.project['assets']['label'], event, {'width': 540, 'height': 960}, 25, f, 60, True) for f in (0, 90))
        self.assertEqual(first.tobytes(), late.tobytes())

    @unittest.skipUnless(has_filter('ass'), 'FFmpeg without libass')
    def test_title_and_masks_share_the_frame_and_keep_the_same_time(self):
        from unittest.mock import patch
        from PIL import ImageChops
        from fc_board import composed_frame
        from fc_legibility import look, WRITTEN
        from fc_render import compile_project
        p = json.loads(json.dumps(self.project))
        seq = p['sequences'][0]
        insert = {'id': 'cutaway', 'asset': 'sky', 'alpha': 'opaque', 'rect': [.1, .2, .3, .4], 'start': 8, 'duration': 25}
        seq['overlays'].append(insert)
        seq['texts'] = [{'id': 'title', 'text': 'Now', 'start': 8, 'duration': 32, 'animation': 'pop'}]
        plan = compile_project(p, self.root, 'tall')
        with patch('fc_board.clip_frame', wraps=clip_frame) as decoded, patch('fc_media.ffmpeg', wraps=ffmpeg) as writing:
            picture, layers, bare = look(p, self.root, plan, 10, 60)
        self.assertEqual((decoded.call_count, writing.call_count), (3, 1))
        self.assertEqual(list(layers), ['label', WRITTEN])
        self.assertEqual(picture.tobytes(), composed_frame(p, self.root, plan, 10).tobytes())
        clean = {**plan, 'sequence': {**seq, 'overlays': [insert]}, 'ass': ''}
        self.assertEqual(bare.tobytes(), composed_frame(p, self.root, clean, 10).tobytes())
        controls = [composed_frame(p, self.root, {**plan, 'sequence': {**seq, 'clips': [], 'overlays': [], 'background': c}}, 10)
                    for c in ('#000000', '#FFFFFF')]
        alpha = ImageChops.invert(ImageChops.subtract(controls[1].getchannel('G'), controls[0].getchannel('G')))
        self.assertIsNotNone(alpha.getbbox())
        self.assertEqual(layers[WRITTEN].tobytes(), alpha.tobytes())

    @unittest.skipUnless(has_filter('ass'), 'FFmpeg without libass')
    def test_native_titles_are_measured_with_their_own_outline(self):
        project = json.loads(json.dumps(self.project))
        project['sequences'][0]['overlays'] = []
        project['sequences'][0]['texts'] = [{'id': 't', 'text': 'Hello there', 'start': 50, 'duration': 50, 'animation': 'none', 'size': .06}]
        result = check_legibility(validate(project), self.root, 'tall')
        self.assertGreater(result['places_measured'], 5)
        self.assertEqual(result['findings'], [])

    def test_nothing_written_is_said_and_the_command_keeps_its_file(self):
        project = json.loads(json.dumps(self.project))
        project['sequences'][0]['overlays'] = []
        with self.assertRaises(FrameCutError):
            check_legibility(project, self.root, 'tall')
        done = subprocess.run([sys.executable, str(RUNTIME / 'framecut.py'), 'check-legibility', 'project.json', '--deliverable', 'tall', '--out', 'leg.json', '--sheet', 'leg.jpg'],
                              cwd=self.root, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(len(json.loads((self.root / 'leg.json').read_text())['findings']), 1)
        self.assertTrue((self.root / 'leg.jpg').is_file())


if __name__ == '__main__':
    unittest.main()
