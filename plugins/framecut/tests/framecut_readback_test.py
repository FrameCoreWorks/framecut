"""An editor's changed timeline comes back: the same cut without a change, every change taken over and told in words."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
import unicodedata
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from fc_core import FrameCutError, apply_operations, atomic_json  # noqa: E402
from fc_media import ffmpeg, ingest  # noqa: E402
from fc_picture import clip_frame  # noqa: E402
from fc_readback import read_edit  # noqa: E402
from framecut import export_edit, project_init  # noqa: E402


def items(xml, kind, name=None):
    return [(t, i) for t in xml.findall(f'./sequence/media/{kind}/track') for i in t.findall('clipitem') if name in (None, i.findtext('name'))]


def put(item, **values):
    for tag, value in values.items():
        item.find(tag).text = str(value)


def trim(item, head=0, tail=0):
    """Take frames off a clip as an editor does, the clock of its source included."""
    put(item, start=int(item.findtext('start')) + head, end=int(item.findtext('end')) - tail, **{'in': int(item.findtext('in')) + head, 'out': int(item.findtext('out')) - tail})
    for tag in ('pproTicksIn', 'pproTicksOut'):
        if item.find(tag) is not None:
            item.remove(item.find(tag))


def slide(item, by):
    put(item, start=int(item.findtext('start')) + by, end=int(item.findtext('end')) + by)


def parameter(item, name):
    return next(p for p in item.iter('parameter') if p.findtext('parameterid') == name)


class Readback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        cls.base = project_init(cls.root / 'project.json', 'film')
        ffmpeg(['-f', 'lavfi', '-i', 'color=c=black:s=640x360:r=30:d=12', '-f', 'lavfi', '-i', 'sine=f=300:r=48000:d=12', '-vf', 'drawbox=x=470:y=110:w=20:h=20:color=white:t=fill',
                '-ac', '2', '-shortest', '-pix_fmt', 'yuv420p', str(cls.root / 'talk ąb.mp4')])
        ffmpeg(['-f', 'lavfi', '-i', 'sine=f=900:r=48000:d=12', '-ac', '1', str(cls.root / 'song.wav')])
        for file, name in (('talk ąb.mp4', 'talk'), ('song.wav', 'song')):
            cls.base['assets'][name] = ingest(cls.root, file, name)
        cls.count = 0

    def film(self, **more):
        """Four shots with a dissolve, a zoom, a held frame, a speed change, a small picture, music under words and a title."""
        project = copy.deepcopy(self.base)
        project['analyses']['talk'] = {'source_hash': project['assets']['talk']['sha256'], 'words': [{'id': 'w1', 'text': 'Hello.', 'start': 1.2, 'end': 1.8}, {'id': 'w2', 'text': 'Bye.', 'start': 5.2, 'end': 5.8}]}
        project['sequences'] = [{
            'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': 240,
            'clips': [{'id': 'a', 'asset': 'talk', 'start': 0, 'duration': 60, 'source_in': 15360, 'gain_db': 2, 'keyframes': {'zoom': [{'frame': 0, 'value': 1, 'easing': 'smooth'}, {'frame': 59, 'value': 1.5}]}},
                      {'id': 'b', 'asset': 'talk', 'start': 48, 'duration': 72, 'source_in': 76800, 'transition': 12, 'transition_style': 'dip_black', 'effects': [{'id': 'contrast', 'version': 1, 'params': {}}]},
                      {'id': 'held', 'asset': 'talk', 'start': 120, 'duration': 30, 'source_in': 15360, 'freeze': True},
                      {'id': 'fast', 'asset': 'talk', 'start': 150, 'duration': 90, 'source_in': 15360, 'speed': {'num': 3, 'den': 2}, 'mute': True}],
            'overlays': [{'id': 'small', 'asset': 'talk', 'anchor': {'clip': 'b', 'offset': 20}, 'duration': 30, 'source_in': 0, 'rect': [.5, .5, .25, .5], 'fit': 'cover', 'mute': True}],
            'audio': [{'id': 'music', 'asset': 'song', 'start': 0, 'duration': 240, 'source_in': 0, 'bus': 'music', 'gain_db': -6, 'duck_db': -12, 'fade': 1}],
            'texts': [{'id': 'name', 'text': 'Ola', 'start': 160, 'duration': 20}], **more}]
        project['deliverables'] = [{'id': 'wide', 'sequence': 'main', 'width': 640, 'height': 360}]
        return project

    def sent(self, project, name='timeline.xml'):
        type(self).count += 1
        out = f'out{self.count}'
        export_edit(project, self.root, 'main', out)
        self.file = f'{out}/{name}'
        return ET.parse(self.root / self.file).getroot() if name.endswith('xml') else json.loads((self.root / self.file).read_text())

    def back(self, project, changed, **options):
        path = self.root / self.file
        path.write_text(json.dumps(changed) if isinstance(changed, dict) else ET.tostring(changed, encoding='unicode'), encoding='utf-8')
        self.result = read_edit(project, self.root, 'main', self.file, **options)
        if not self.result['operations']:
            return None
        self.after, _ = apply_operations(project, self.result['operations'])
        self.seq = next(s for s in self.after['sequences'] if s['id'] == 'main-editor')
        return {e['id']: e for lane in ('clips', 'overlays', 'audio', 'texts') for e in self.seq.get(lane, [])}

    def told(self, event=None):
        return ' | '.join(c['text'] for c in self.result['changes'] if event in (None, c['id']))

    def test_an_untouched_timeline_is_the_same_edit(self):
        project = self.film()
        for name in ('timeline.xml', 'timeline.otio'):
            with self.subTest(name):
                self.assertIsNone(self.back(project, self.sent(project, name)))
                self.assertEqual((self.result['changes'], self.result['not_taken']), ([], []))

    def test_a_trim_a_removal_and_the_ripple_behind_them(self):
        project = self.film()
        xml = self.sent(project)
        for kind in ('video', 'audio'):
            for track, item in items(xml, kind):
                name = item.findtext('name')
                if name == 'held':
                    track.remove(item)
                elif name == 'b':                         # 10 frames shorter at its end
                    put(item, end=int(item.findtext('end')) - 10, out=int(item.findtext('out')) - 10)
                elif name == 'fast':
                    slide(item, -40)
                elif name == 'music':
                    trim(item, tail=40)
        got = self.back(project, xml)
        self.assertEqual([(c['id'], c['start'], c['duration']) for c in self.seq['clips']], [('a', 0, 60), ('b', 48, 62), ('fast', 110, 90)])
        self.assertEqual(self.seq['duration'], 200)
        # What the timeline file cannot carry is still there.
        self.assertEqual(got['b']['transition_style'], 'dip_black')
        self.assertEqual(got['b']['effects'], [{'id': 'contrast', 'version': 1, 'params': {}}])
        self.assertEqual(got['small']['anchor'], {'clip': 'b', 'offset': 20})
        self.assertEqual((got['music']['duration'], got['music']['duck_db'], got['music']['fade']), (200, -12, 1))
        self.assertEqual(got['name']['start'], 120)                                                       # the title stays on its shot
        self.assertEqual({c['id'] for c in self.result['changes']}, {'b', 'held', 'music'})               # shots that only moved up are not a change
        self.assertIn('10 frames', self.told('b'))
        self.assertIn('removed', self.told('held'))
        self.assertEqual(project['sequences'][0], self.after['sequences'][0])
        self.assertEqual([d['sequence'] for d in self.after['deliverables']], ['main', 'main-editor'])
        self.assertEqual(self.result['not_taken'], [])

    def test_a_shot_cut_in_two_and_a_new_order(self):
        project = self.film()
        project['sequences'][0].update(overlays=[], texts=[], audio=[])
        xml = self.sent(project)
        for kind in ('video', 'audio'):
            for track, item in items(xml, kind, 'fast'):           # frames 30..60 thrown away, the end first
                second = copy.deepcopy(item)
                track.insert(list(track).index(item) + 1, second)
                put(item, start=180, end=210)
                put(item, out=int(item.findtext('in')) + 30)
                put(second, start=150, end=180, **{'in': int(second.findtext('in')) + 60})
        got = self.back(project, xml)
        self.assertEqual([(c['id'], c['start'], c['duration'], c['source_in']) for c in self.seq['clips']][-2:], [('fast', 150, 30, 15360 + 46080), ('fast-2', 180, 30, 15360)])
        self.assertTrue(got['fast-2']['mute'])
        self.assertIn('two', self.told('fast'))
        self.assertEqual(self.seq['duration'], 210)

    def test_levels_the_editor_set(self):
        project = self.film()
        xml = self.sent(project)
        for _, item in items(xml, 'audio', 'a'):
            for v in parameter(item, 'level').findall('value'):
                v.text = str(float(v.text) / 2)
        for _, item in items(xml, 'audio', 'music'):               # a curve of the editor's own
            level = parameter(item, 'level')
            for key in level.findall('keyframe'):
                level.remove(key)
            for when, value in ((0, 0.1), (100, 0.1), (110, 1), (239, 1)):
                key = ET.SubElement(level, 'keyframe')
                ET.SubElement(key, 'when').text, ET.SubElement(key, 'value').text = str(when), str(value)
        got = self.back(project, xml)
        self.assertAlmostEqual(got['a']['gain_db'], 2 - 6.02, places=1)
        self.assertEqual((got['music']['duck_db'], got['music'].get('fade', 0)), (0, 0))
        from fc_time import value_at
        curve = got['music']['keyframes']['gain_db']
        for frame, db in ((50, -20), (105, 20 * __import__('math').log10(.55)), (200, 0)):
            self.assertAlmostEqual(got['music'].get('gain_db', 0) + value_at(curve, frame, 0), db, delta=.5)
        self.assertIn('6 dB', self.told('a'))
        self.assertEqual(self.result['not_taken'], [])

    def test_framing_the_editor_set_is_drawn_the_same(self):
        project = self.film()
        xml = self.sent(project)
        item = items(xml, 'video', 'b')[0][1]
        parameter(item, 'scale').find('value').text = '200'
        put(parameter(item, 'center').find('value'), horiz=-.25, vert=.1)
        got = self.back(project, xml)
        # The dot at (480, 120) of 640x360, twice as large, moved by -160 and +36.
        picture = clip_frame(self.root, self.after['assets']['talk'], {**got['b'], 'effects': []}, self.after['deliverables'][1], Fraction(30), 5, 60).convert('L').point(lambda v: 255 * (v > 128))
        x0, y0, x1, y1 = picture.getbbox()
        self.assertAlmostEqual((x0 + x1) / 2, 320 + 320 - 160, delta=1.5)
        self.assertAlmostEqual((y0 + y1) / 2, 180 - 120 + 36, delta=1.5)
        self.assertIn('framing', self.told('b'))
        self.assertEqual(got['a'], project['sequences'][0]['clips'][0])
        self.assertEqual(self.result['not_taken'], [])
        # Only the cut, when the program wrote its framing in a way of its own.
        self.assertIsNone(self.back(project, xml, only='cuts'))

    def test_a_small_picture_moved_by_hand(self):
        project = self.film()
        xml = self.sent(project)
        item = items(xml, 'video', 'small')[0][1]
        centre = parameter(item, 'center').find('value')
        put(centre, horiz=float(centre.findtext('horiz')) - .4)                                          # 256 px to the left
        got = self.back(project, xml)
        self.assertEqual(self.result['not_taken'], [])
        self.assertIn('framing', self.told('small'))
        from fc_interchange import shape
        x, y, w, h = got['small']['rect']
        _, row = shape(self.after['assets']['talk'], got['small'], self.after['deliverables'][1], (x * 640, y * 360, w * 640, h * 360))[0]
        self.assertAlmostEqual(320 + row[1] * 640, 144, delta=.5)
        self.assertAlmostEqual(row[5], 25, delta=.1)                                                      # still cut on both sides

    def test_sound_that_runs_under_the_next_shot(self):
        project = self.film()
        xml = self.sent(project)
        for _, item in items(xml, 'audio', 'b'):                   # the words of b go on for 15 frames over the held frame
            put(item, end=int(item.findtext('end')) + 15, out=int(item.findtext('out')) + 15)
        got = self.back(project, xml)
        self.assertTrue(got['b']['mute'])
        sound = got['b-sound']
        self.assertEqual((sound['start'], sound['duration'], sound['source_in'], sound.get('bus', 'dialogue')), (48, 87, 76800, 'dialogue'))
        self.assertIn('sound', self.told('b'))
        self.assertEqual(self.result['not_taken'], [])

    def test_detached_sound_only_remaps_an_explicit_caption_selection(self):
        from fc_captions import project_captions
        for style in ({'enabled': True}, {'sources': ['b']}, {'sources': []}):
            project = self.film(captions=style)
            xml = self.sent(project)
            for _, item in items(xml, 'audio', 'b'):
                trim(item, tail=3)
            self.back(project, xml)
            self.assertEqual('sources' in self.seq['captions'], 'sources' in style)
            expected = ['a', 'b-sound'] if 'sources' not in style else ['b-sound'] if style['sources'] else []
            self.assertEqual([w['clip'] for w in project_captions(self.after, self.seq)['words']], expected)

    def test_fades_from_and_to_nothing(self):
        project = self.film()
        xml = self.sent(project)
        track = items(xml, 'video', 'a')[0][0]
        change = copy.deepcopy(track.find('transitionitem'))
        put(change, start=0, end=20, alignment='start-black')
        track.insert(0, change)
        got = self.back(project, xml)
        from fc_time import parameters
        self.assertAlmostEqual(parameters(got['a'], 10)['opacity'], .5, delta=.03)
        self.assertEqual(parameters(got['a'], 30)['opacity'], 1)
        self.assertEqual(got['a']['keyframes']['zoom'], project['sequences'][0]['clips'][0]['keyframes']['zoom'])
        self.assertIn('fade', self.told('a'))

    def test_the_way_resolve_writes_a_dissolve(self):
        project = self.film()
        xml = self.sent(project)
        # Resolve counts `out` from junction to junction and may leave the ticks out.
        for kind in ('video', 'audio'):
            for _, item in items(xml, kind):
                for tag in ('pproTicksIn', 'pproTicksOut'):
                    if item.find(tag) is not None:
                        item.remove(item.find(tag))
                if item.findtext('name') in ('a', 'b'):
                    put(item, out=int(item.findtext('out')) - 6)
        self.assertIsNone(self.back(project, xml))

    def test_a_shot_switched_off_a_remark_and_a_strange_file(self):
        project = self.film()
        xml = self.sent(project)
        items(xml, 'video', 'fast')[0][1].find('enabled').text = 'FALSE'
        track = items(xml, 'video', 'small')[0][0]
        extra = copy.deepcopy(items(xml, 'video', 'small')[0][1])
        put(extra, name='broll', start=0, end=30)
        file = extra.find('file')
        file.set('id', 'file-99')
        for child in list(file):
            file.remove(child)
        ET.SubElement(file, 'name').text = 'city.mov'
        ET.SubElement(file, 'pathurl').text = 'file://localhost/D%3A/Film/city.mov'
        track.insert(0, extra)
        mark = ET.SubElement(xml.find('sequence'), 'marker')
        for tag, text in (('comment', 'Use the other take here'), ('name', 'Marta'), ('in', '100'), ('out', '-1')):
            ET.SubElement(mark, tag).text = text
        got = self.back(project, xml)
        self.assertNotIn('fast', got)
        self.assertIn('switched off', self.told('fast'))
        self.assertEqual([(m['file'], m['frame'], m['frames']) for m in self.result['missing_media']], [('city.mov', 0, 30)])
        self.assertEqual([(r['text'], r['frame'], r['clip']) for r in self.result['remarks']], [('Marta: Use the other take here', 100, 'b')])

    def test_names_from_a_mac_and_a_project_that_was_not_asked(self):
        project = self.film()
        xml = self.sent(project)
        for url in xml.iter('pathurl'):
            from urllib.parse import quote, unquote
            url.text = quote(unicodedata.normalize('NFD', unquote(url.text)), safe=':/')
        for _, item in items(xml, 'video') + items(xml, 'audio'):
            if item.findtext('name') in ('a', 'b', 'fast', 'small'):
                put(item, name='talk ąb.mp4')                                                             # a program that names clips after files
        self.assertIsNone(self.back(project, xml))
        xml.find('sequence/rate/timebase').text = '25'
        with self.assertRaisesRegex(FrameCutError, '25'):
            self.back(project, xml)

    def test_a_protected_shot_stays_protected(self):
        project = self.film()
        project['locks'] = ['a']
        xml = self.sent(project)
        for kind in ('video', 'audio'):
            for _, item in items(xml, kind, 'fast'):
                trim(item, tail=5)
        got = self.back(project, xml)
        self.assertIn('a-editor', got)
        self.assertEqual({k: v for k, v in got['a-editor'].items() if k != 'id'}, {k: v for k, v in project['sequences'][0]['clips'][0].items() if k != 'id'})

    def test_otio_brings_the_cut(self):
        project = self.film()
        data = self.sent(project, 'timeline.otio')
        for track in data['tracks']['children']:
            children = track['children']
            for n, child in enumerate(children):
                if child['name'] == 'fast':
                    child['source_range']['duration']['value'] -= 30
        got = self.back(project, data)
        self.assertEqual((got['fast']['duration'], got['fast']['speed']), (60, {'num': 3, 'den': 2}))
        self.assertEqual({c['id'] for c in self.result['changes']}, {'fast'})

    def test_the_command(self):
        project = self.film()
        xml = self.sent(project)
        for kind in ('video', 'audio'):
            for _, item in items(xml, kind, 'fast'):
                trim(item, tail=5)
        (self.root / 'back.xml').write_text(ET.tostring(xml, encoding='unicode'), encoding='utf-8')
        atomic_json(self.root / 'cli.json', project)
        cli = [sys.executable, str(RUNTIME / 'framecut.py')]
        done = subprocess.run([*cli, 'read-edit', str(self.root / 'cli.json'), '--sequence', 'main', '--file', 'back.xml', '--out', 'back.json', '--ops-out', 'back-ops.json'], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)['sequence'], 'main-editor')
        done = subprocess.run([*cli, 'apply', str(self.root / 'cli.json'), '--ops', str(self.root / 'back-ops.json'), '--base-revision', str(project['revision']), '--reason', 'editor'], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == '__main__':
    unittest.main(verbosity=2)
