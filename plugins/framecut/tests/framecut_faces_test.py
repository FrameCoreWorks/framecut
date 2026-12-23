"""Faces lead the picture: they are found, framed whole, followed, never covered by writing, and doubt is said aloud."""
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
from fc_faces import find_faces, people, source_pictures  # noqa: E402
from fc_legibility import check_legibility  # noqa: E402
from fc_media import ffmpeg, has_filter, ingest  # noqa: E402
from fc_reframe import around_faces, plan_reframe  # noqa: E402
from framecut import project_init  # noqa: E402
from PIL import Image  # noqa: E402

FACES = importlib.util.find_spec('onnxruntime') is not None
GROUND = (84, 98, 106)
TALL = 9 / 16 / (16 / 9)        # the share of a wide picture a 9:16 crop keeps


def scene(*faces, size=(960, 540)):
    """A plain room with drawn heads at (left, top, width)."""
    picture = Image.new('RGB', size, GROUND)
    for left, top, wide in faces:
        head = draw_face(wide)
        picture.paste(head, (left, top), head)
    return picture


def person(*places, wide=.1, turned=0.0):
    """A made-up track: a face with its left edge at each place."""
    return {'tall': .3, 'share': 1, 'at': [(i, {'box': [x, .2, wide, .3], 'eyes': [x + wide / 2, .3], 'mouth': [x + wide / 2, .42], 'turned': turned, 'score': .9}) for i, x in enumerate(places)]}


class Crop(unittest.TestCase):
    def test_a_face_is_held_with_room_and_a_turned_one_gets_space_where_it_looks(self):
        first, last, notes, held = around_faces([person(.1, .1, .1)], TALL, True)
        self.assertEqual((first, notes, held), (last, [], 1))
        self.assertAlmostEqual(first + TALL / 2, .15, places=3)
        right = around_faces([person(.4, .4, .4, turned=.4)], TALL, True)[0]
        self.assertGreater(right + TALL / 2, .46)
        self.assertLess(right, .4 - .3 * .1)                    # and still never cuts the head

    def test_someone_who_crosses_is_followed_and_someone_who_wanders_is_said_aloud(self):
        first, last, notes, _ = around_faces([person(*(.1 + .06 * i for i in range(11)))], TALL, True)
        self.assertGreater(last - first, .4)
        self.assertEqual(notes, [])
        first, last, notes, _ = around_faces([person(.1, .7, .1, .7, .1, .7, .1)], TALL, True)
        self.assertEqual(first, last)
        self.assertIn('split the shot', notes[0])

    def test_two_people_are_held_together_only_when_they_fit(self):
        self.assertEqual(around_faces([person(.4, .4), person(.52, .52)], TALL, True)[3], 2)
        *_, notes, held = around_faces([person(.1, .1), person(.8, .8)], TALL, True)
        self.assertEqual(held, 1)
        self.assertIn('2 people do not fit', notes[0])

    def test_a_crop_that_cuts_the_height_keeps_the_head(self):
        first, *_ = around_faces([person(.4, .4)], TALL, False)
        self.assertLess(first, .2)
        self.assertGreater(first + TALL, .5)

    def test_one_person_stays_one_person_and_a_passing_face_is_left_out(self):
        faces = lambda x: person(x)['at'][0][1]
        crowd = people([(i, [faces(.2 + .02 * i)] + ([faces(.8)] if i == 3 else [])) for i in range(10)])
        self.assertEqual([len(t['at']) for t in crowd], [10])


@unittest.skipUnless(FACES, 'onnxruntime is not installed here')
class Pictures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = root = Path(cls.temp.name).resolve()
        scene((60, 120, 170)).save(root / 'left.png')
        scene((100, 150, 130), (720, 150, 130)).save(root / 'pair.png')
        path = root / 'project.json'
        cls.project = project_init(path, 'faces')
        # A bright moving pattern on the right pulls a crop that looks only at detail away from the person.
        ffmpeg(['-loop', '1', '-i', str(root / 'left.png'), '-f', 'lavfi', '-i', 'testsrc2=s=300x540:r=25', '-filter_complex', '[0:v][1:v]overlay=x=660', '-t', '2', '-r', '25',
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(root / 'talk.mp4')])
        for name, file in (('talk', 'talk.mp4'), ('pair', 'pair.png')):
            cls.project['assets'][name] = ingest(root, file, name)
        cls.project['sequences'] = [{'id': 'main', 'fps': {'num': 25, 'den': 1}, 'duration': 100, 'clips': [
            {'id': 'c-talk', 'asset': 'talk', 'source_in': 0, 'start': 0, 'duration': 50}, {'id': 'c-pair', 'asset': 'pair', 'start': 50, 'duration': 50}]}]
        cls.project['deliverables'] = [{'id': 'tall', 'sequence': 'main', 'width': 360, 'height': 640}, {'id': 'wide', 'sequence': 'main', 'width': 960, 'height': 540}]
        validate(cls.project)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_faces_are_found_at_every_size_and_not_where_there_are_none(self):
        found = find_faces([scene((400, 60, w)) for w in (50, 150, 360)] + [scene(), scene((80, 100, 150), (600, 100, 150))])
        self.assertEqual([len(f) for f in found], [1, 1, 1, 0, 2])
        x, y, w, h = found[1][0]['box']
        self.assertTrue(400 / 960 < x + w / 2 < 550 / 960)
        self.assertLess(found[1][0]['eyes'][1], found[1][0]['mouth'][1])

    def test_the_crop_goes_to_the_person_not_to_the_loudest_part_of_the_picture(self):
        result = plan_reframe(self.project, 'tall', self.root, sheet=self.root / 'crops.jpg')
        talk, pair = result['shots']
        self.assertEqual((talk['faces'], result['limitations']), (1, []))
        self.assertLess(abs(talk['centre'] - 145 / 960), .03)
        self.assertIn('2 people do not fit', pair['look'])
        fixed = plan_reframe(self.project, 'tall', self.root, {'c-pair': [.8]})
        self.assertTrue(fixed['shots'][1]['fixed'])

    def test_without_the_detector_the_crop_still_comes_and_says_what_is_missing(self):
        bare = self.root / 'python'
        bare.write_text("#!/bin/sh\necho \"ModuleNotFoundError: No module named 'onnxruntime'\" >&2\nexit 1\n")
        os.chmod(bare, 0o755)
        result = plan_reframe(self.project, 'tall', self.root, python=bare)
        self.assertNotIn('faces', result['shots'][0])
        self.assertIn('onnxruntime', result['limitations'][0])
        with self.assertRaises(FrameCutError):
            find_faces([scene()], bare)

    @unittest.skipUnless(has_filter('ass'), 'needs libass')
    def test_writing_across_a_face_is_named_and_writing_beside_it_is_not(self):
        text = {'start': 0, 'duration': 50, 'size': .07, 'color': '#FFFFFF', 'animation': 'none'}
        def covered(position, clip):
            seq = {**self.project['sequences'][0], 'texts': [{**text, 'id': 't', 'text': 'A YEAR IN ORBIT', 'position': position, 'start': clip}]}
            result = check_legibility({**self.project, 'sequences': [seq]}, self.root, 'wide')
            return [f for f in result['findings'] if 'covers' in f]
        big = {**self.project['assets']}
        scene((330, 80, 290)).save(self.root / 'close.png')
        big['pair'] = ingest(self.root, 'close.png', 'pair')
        self.project = {**self.project, 'assets': big}
        self.assertEqual([f['covers'] for f in covered('center', 50)], ['a face'])
        self.assertEqual(covered('bottom', 50), [])

    def test_pictures_come_from_the_asked_stretch(self):
        found = source_pictures(self.root, self.project['assets']['talk'], .5, 1, 4)
        self.assertEqual([at for at, _ in found], [0, .25, .5, .75])
        self.assertEqual(found[0][1].size, (640, 360))


if __name__ == '__main__':
    unittest.main()
