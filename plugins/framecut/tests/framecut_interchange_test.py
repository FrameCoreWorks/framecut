"""The whole edit for an editor's own program: cuts, dissolves, speed, framing and sound levels in timeline.xml and timeline.otio."""
import json
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from urllib.parse import unquote

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from fc_core import atomic_json, file_hash  # noqa: E402
from fc_media import ffmpeg, ingest  # noqa: E402
from fc_picture import clip_frame  # noqa: E402
from fc_time import source_offset  # noqa: E402
from framecut import export_edit, project_init  # noqa: E402


def value(parameter, when):
    """What an editor plays at `when`: straight lines between the keyframes, held outside them."""
    def read(node):
        v = node.find('value')
        return (float(v.find('horiz').text), float(v.find('vert').text)) if v.find('horiz') is not None else (float(v.text),)
    points = [(int(k.find('when').text), read(k)) for k in parameter.findall('keyframe')]
    if not points:
        return read(parameter)
    if when <= points[0][0]:
        return points[0][1]
    for (a, x), (b, y) in zip(points, points[1:]):
        if when <= b:
            return tuple(p + (q - p) * (when - a) / (b - a) for p, q in zip(x, y))
    return points[-1][1]


def parameter(item, effect, name):
    return next((p for e in item.iter('effect') if e.findtext('effectid') == effect for p in e.iter('parameter') if p.findtext('parameterid') == name), None)


def number(item, name):
    return int(item.findtext(name))


class Interchange(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.base = project_init(cls.root / 'project.json', 'film')
        # A white dot at (480, 120) of 640x360, and stereo sound.
        ffmpeg(['-f', 'lavfi', '-i', 'color=c=black:s=640x360:r=30:d=8', '-f', 'lavfi', '-i', 'sine=f=300:r=48000:d=8', '-vf', 'drawbox=x=470:y=110:w=20:h=20:color=white:t=fill',
                '-ac', '2', '-shortest', '-pix_fmt', 'yuv420p', str(cls.root / 'talk ąb.mp4')])
        ffmpeg(['-f', 'lavfi', '-i', 'sine=f=900:r=48000:d=8', '-ac', '1', str(cls.root / 'song.wav')])
        for file, name in (('talk ąb.mp4', 'talk'), ('song.wav', 'song')):
            cls.base['assets'][name] = ingest(cls.root, file, name)
        cls.count = 0

    def export(self, clips, duration, fps=None, size=(640, 360), framing=None, change=None, **more):
        project = json.loads(json.dumps(self.base))
        project['sequences'] = [{'id': 'main', 'fps': fps or {'num': 30, 'den': 1}, 'duration': duration, 'clips': [{'asset': 'talk', **c} for c in clips],
                                 **{k: v for k, v in more.items() if k != 'media_root'}}]
        project['deliverables'] = [{'id': 'd', 'sequence': 'main', 'width': size[0], 'height': size[1], 'framing': framing or {}}]
        if change:
            change(project)
        type(self).count += 1
        out = f'out{self.count}'
        result = export_edit(project, self.root, 'main', out, media_root=more.get('media_root'))
        self.project, self.folder = project, self.root / out
        self.xml = ET.parse(self.folder / 'timeline.xml').getroot()
        self.otio = json.loads((self.folder / 'timeline.otio').read_text())
        return result

    def tracks(self, kind):
        return self.xml.findall(f'./sequence/media/{kind}/track')

    def test_a_dissolve_keeps_the_frames_both_shots_need(self):
        self.export([{'id': 'one', 'start': 0, 'duration': 60, 'source_in': 0}, {'id': 'two', 'start': 48, 'duration': 60, 'source_in': 15360, 'transition': 12},
                     {'id': 'three', 'start': 120, 'duration': 30, 'source_in': 0}], 150)
        one, change, two, three = list(self.tracks('video')[0])[:4]
        self.assertEqual([number(one, k) for k in ('start', 'end', 'in', 'out')], [0, -1, 0, 60])
        self.assertEqual((change.tag, number(change, 'start'), number(change, 'end')), ('transitionitem', 48, 60))
        self.assertEqual([number(two, k) for k in ('start', 'end', 'in', 'out')], [-1, 108, 30, 90])
        self.assertEqual([number(three, k) for k in ('start', 'end')], [120, 150])
        # The same moment in OTIO: each shot stops at the middle of the change, which holds the frames beyond it.
        first, mix, second, gap, last = self.otio['tracks']['children'][0]['children']
        self.assertEqual([x['OTIO_SCHEMA'].split('.')[0] for x in (first, mix, second, gap, last)], ['Clip', 'Transition', 'Clip', 'Gap', 'Clip'])
        self.assertEqual((first['source_range']['duration']['value'], mix['in_offset']['value'], mix['out_offset']['value']), (54, 6, 6))
        self.assertEqual((second['source_range']['start_time']['value'], second['source_range']['duration']['value'], gap['source_range']['duration']['value']), (36, 54, 12))
        self.assertFalse((self.folder / 'picture.edl').exists())
        # The sound crosses with the picture, on both channels, and each shot is tied to its sound.
        self.assertEqual([len(t.findall('transitionitem')) for t in self.tracks('audio')], [1, 1])
        ids = {x.get('id') for x in self.xml.iter('clipitem')}
        self.assertEqual({x.text for x in one.iter('linkclipref')}, {one.get('id'), *(t.find('clipitem').get('id') for t in self.tracks('audio'))})
        self.assertTrue({x.text for x in self.xml.iter('linkclipref')} <= ids)

    def test_speed_keeps_the_length_and_the_moment(self):
        self.export([{'id': 'fast', 'start': 0, 'duration': 60, 'source_in': 15360, 'speed': {'num': 2, 'den': 1}}], 60)
        for item in (self.tracks('video')[0].find('clipitem'), self.tracks('audio')[0].find('clipitem')):
            self.assertEqual([number(item, k) for k in ('start', 'end', 'in', 'out')], [0, 60, 15, 75])       # in and out count sped-up frames
            self.assertEqual(value(parameter(item, 'timeremap', 'speed'), 0), (200,))
        clip = self.otio['tracks']['children'][0]['children'][0]
        self.assertEqual((clip['effects'][0]['time_scalar'], clip['source_range']['start_time']['value']), (2, 30))

    def test_a_speed_ramp_plays_the_same_source_frames(self):
        curve = [{'frame': 0, 'speed': {'num': 1, 'den': 1}}, {'frame': 30, 'speed': {'num': 3, 'den': 1}}, {'frame': 60, 'speed': {'num': 1, 'den': 2}}]
        result = self.export([{'id': 'ramp', 'start': 0, 'duration': 60, 'source_in': 15360, 'speed_curve': curve}], 60)
        item = self.tracks('video')[0].find('clipitem')
        graph = parameter(item, 'timeremap', 'graphdict')
        event = self.project['sequences'][0]['clips'][0]
        for frame in range(61):
            self.assertAlmostEqual(value(graph, number(item, 'in') + frame)[0], 30 + float(source_offset(event, frame, Fraction(30)) * 30), delta=.11)
        self.assertTrue(any('ramp' in x for x in result['losses']))

    def test_framing_puts_every_point_where_framecut_does(self):
        moves = {'zoom': [{'frame': 0, 'value': 1}, {'frame': 59, 'value': 2, 'easing': 'smooth'}], 'pan_x': [{'frame': 0, 'value': .5, 'easing': 'smooth'}, {'frame': 59, 'value': .9}],
                 'rotation': [{'frame': 0, 'value': 0}, {'frame': 59, 'value': 20}]}
        clip = {'id': 'c', 'start': 0, 'duration': 60, 'source_in': 7680, 'fit': 'cover', 'crop': [.45, 0, .5, 1], 'keyframes': moves}
        self.export([clip], 60, size=(360, 640))
        item = self.tracks('video')[0].find('clipitem')
        import math
        for frame in (0, 17, 40, 59):
            when = number(item, 'in') + frame
            scale, turn = value(parameter(item, 'basic', 'scale'), when)[0] / 100, math.radians(value(parameter(item, 'basic', 'rotation'), when)[0])
            x, y = value(parameter(item, 'basic', 'center'), when)
            dx, dy = (480 - 320) * scale, (120 - 180) * scale
            told = (180 + x * 640 + dx * math.cos(turn) - dy * math.sin(turn), 320 + y * 360 + dx * math.sin(turn) + dy * math.cos(turn))
            picture = clip_frame(self.root, self.project['assets']['talk'], self.project['sequences'][0]['clips'][0], self.project['deliverables'][0], Fraction(30), frame, 60).convert('L').point(lambda v: 255 * (v > 128))
            box = picture.getbbox()
            self.assertAlmostEqual(told[0], (box[0] + box[2]) / 2, delta=1.2, msg=f'frame {frame}')
            self.assertAlmostEqual(told[1], (box[1] + box[3]) / 2, delta=1.2, msg=f'frame {frame}')

    def test_a_small_picture_is_cut_and_placed_on_its_own_track(self):
        self.export([{'id': 'c', 'start': 0, 'duration': 60, 'source_in': 0}], 60,
                    overlays=[{'id': 'small', 'asset': 'talk', 'start': 10, 'duration': 30, 'source_in': 0, 'rect': [.5, .5, .25, .5], 'fit': 'cover', 'mute': True}])
        item = self.tracks('video')[1].find('clipitem')
        self.assertEqual([number(item, k) for k in ('start', 'end')], [10, 40])
        # 640x360 fills a 160x180 window: half size, a quarter lost on each side, its middle at (400, 270).
        self.assertAlmostEqual(value(parameter(item, 'basic', 'scale'), 0)[0], 50, places=3)
        self.assertAlmostEqual(value(parameter(item, 'crop', 'left'), 0)[0], 25, places=2)
        self.assertAlmostEqual(value(parameter(item, 'crop', 'right'), 0)[0], 25, places=2)
        x, y = value(parameter(item, 'basic', 'center'), 0)
        self.assertAlmostEqual(320 + x * 640, 400, places=1)
        self.assertAlmostEqual(180 + y * 360, 270, places=1)

    def test_music_steps_back_under_the_words_as_in_the_mix(self):
        def words(p):
            p['analyses']['talk'] = {'source_hash': p['assets']['talk']['sha256'], 'words': [{'id': 'w1', 'text': 'Hello.', 'start': 2.0, 'end': 3.0}]}
        self.export([{'id': 'c', 'start': 0, 'duration': 180, 'source_in': 0, 'gain_db': 3}], 180, change=words,
                    audio=[{'id': 'm', 'asset': 'song', 'start': 0, 'duration': 180, 'source_in': 0, 'bus': 'music', 'gain_db': -6, 'duck_db': -12, 'fade': 1}])
        talk, music = self.tracks('audio')[0].find('clipitem'), self.tracks('audio')[2].find('clipitem')
        self.assertAlmostEqual(value(parameter(talk, 'audiolevels', 'level'), 0)[0], 10 ** (3 / 20), places=3)
        level = parameter(music, 'audiolevels', 'level')
        full, low = 10 ** (-6 / 20), 10 ** (-18 / 20)
        for second, wanted in ((0, 0), (.5, full / 2), (1.5, full), (2.5, low), (4.5, full), (5.5, full / 2), (6, 0)):
            self.assertAlmostEqual(value(level, round(second * 30))[0], wanted, delta=.012, msg=second)
        self.assertLess(len(level.findall('keyframe')), 12)
        self.assertEqual(music.findtext('sourcetrack/trackindex'), '1')
        self.assertEqual([t.find('clipitem/sourcetrack/trackindex').text for t in self.tracks('audio')], ['1', '2', '1', '1'])      # one channel is heard on both sides

    def test_the_cleaned_voice_goes_along(self):
        ffmpeg(['-f', 'lavfi', '-i', 'sine=f=300:r=48000:d=8', '-ac', '1', str(self.root / 'clean.flac')])
        self.addCleanup((self.root / 'clean.flac').unlink)
        self.export([{'id': 'c', 'start': 0, 'duration': 60, 'source_in': 15360}], 60,
                    change=lambda p: p['assets']['talk'].update(voice={'path': 'clean.flac', 'sha256': file_hash(self.root / 'clean.flac')}))
        item = self.tracks('audio')[0].find('clipitem')
        self.assertTrue(item.findtext('file/pathurl').endswith('/clean.flac'))
        self.assertEqual(number(item, 'in'), 30)

    def test_a_held_frame_a_title_and_a_look_are_not_lost_silently(self):
        def look(p):
            p['assets']['talk']['camera'] = {'profile': 'slog3'}
        result = self.export([{'id': 'c', 'start': 0, 'duration': 60, 'source_in': 0, 'note': 'Too long?'},
                              {'id': 'held', 'start': 60, 'duration': 30, 'source_in': 15360, 'freeze': True}], 90, change=look,
                             texts=[{'id': 't', 'text': 'Zażółć', 'start': 5, 'duration': 20}])
        held = self.tracks('video')[0].findall('clipitem')[1]
        self.assertTrue((self.folder / 'media/held.png').is_file())
        self.assertTrue(held.findtext('file/pathurl').endswith('/media/held.png'))
        marks = {(m.findtext('name'), m.findtext('in')) for m in self.xml.findall('./sequence/marker')}
        self.assertIn(('Title: Zażółć', '5'), marks)
        self.assertTrue(any(m.findtext('comment') == 'Too long?' for m in self.xml.findall('./sequence/marker')))
        self.assertEqual(len(list((self.folder / 'looks').glob('*.cube'))), 1)
        self.assertTrue(any('.cube' in x for x in result['losses']))

    def test_rates_and_paths_an_editor_understands(self):
        self.export([{'id': 'c', 'start': 0, 'duration': 60, 'source_in': 0}], 60, fps={'num': 30000, 'den': 1001}, media_root='/Volumes/Codex&Claude/film')
        rate = self.xml.find('./sequence/rate')
        self.assertEqual((rate.findtext('timebase'), rate.findtext('ntsc')), ('30', 'TRUE'))
        path = self.xml.find('.//clipitem/file/pathurl').text
        self.assertEqual(unquote(path), 'file://localhost/Volumes/Codex&Claude/film/talk ąb.mp4')
        self.assertNotIn(' ', path)
        self.assertIn('<!DOCTYPE xmeml>', (self.folder / 'timeline.xml').read_text())
        reference = self.otio['tracks']['children'][0]['children'][0]['media_references']['DEFAULT_MEDIA']
        self.assertEqual(unquote(reference['target_url']), 'file:///Volumes/Codex&Claude/film/talk ąb.mp4')

    def test_the_command_takes_the_folder_on_the_other_computer(self):
        project = json.loads(json.dumps(self.base))
        project['sequences'] = [{'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': 30, 'clips': [{'id': 'c', 'asset': 'talk', 'start': 0, 'duration': 30, 'source_in': 0}]}]
        atomic_json(self.root / 'cli.json', project)
        done = subprocess.run([sys.executable, str(RUNTIME / 'framecut.py'), 'export', str(self.root / 'cli.json'), '--sequence', 'main', '--out', 'cli', '--media-root', 'D:\\Film'], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('file://localhost/D%3A/Film/talk', (self.root / 'cli/timeline.xml').read_text())


if __name__ == '__main__':
    unittest.main(verbosity=2)
