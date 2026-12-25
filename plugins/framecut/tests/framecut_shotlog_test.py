"""What was seen in the footage is written down once and found again by description, together with what was said there."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ENGINE = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(ENGINE))
from fc_core import FrameCutError  # noqa: E402
from fc_shotlog import find_shots, moment, to_describe, write_notes  # noqa: E402

A, B = 'a' * 64, 'b' * 64


def project():
    probe = {'kind': 'video', 'start_pts': 0, 'time_base': '1/1000', 'duration': 100}
    words = [('We', 21.0), ('built', 21.4), ('the', 21.8), ('first', 22.0), ('engine', 22.4), ('here', 23.0)]
    return {'id': 'p', 'assets': {'cam': {'kind': 'video', 'sha256': A, 'probe': probe}, 'walk': {'kind': 'video', 'sha256': B, 'probe': probe}},
            'analyses': {'cam': {'words': [{'id': f'w{i}', 'text': t, 'start': s, 'end': s + .3} for i, (t, s) in enumerate(words)]}},
            'sequences': [{'id': 'main', 'fps': {'num': 25, 'den': 1}, 'duration': 50, 'clips': [{'id': 'c', 'asset': 'cam', 'start': 0, 'duration': 50, 'source_in': 1000}]}]}


def analysis(source, *ends):
    shots, start = [], 0
    for n, end in enumerate(ends, 1):
        shots.append({'shot': n, 'start': start, 'end': end, 'seconds': end - start, 'motion': 1})
        start = end
    return {'source_hash': source, 'shots': shots, 'analyzed_seconds': 100, 'sheets': [{'file': 'sheet-01.jpg', 'cells': [{'shot': s['shot'], 'source_seconds': s['start']} for s in shots]}]}


ANALYSES = {'cam': analysis(A, 10, 20, 60), 'walk': analysis(B, 30, 100)}
NOTES = {'cam': {'1': 'wide: two people shake hands in front of a red car, night', '2': 'close: an old man laughs *', '3': 'medium: she talks at a desk, looks left',
                 '0:41.2-0:44': 'she wipes a tear, long pause *'},
         'walk': {'1': 'szeroki: kobieta idzie z psem po plaży', '2': 'dron nad samochodami na autostradzie'}}


class ShotLog(unittest.TestCase):
    def setUp(self):
        self.project = project()
        self.log = write_notes(self.project, ANALYSES, NOTES, None)

    def find(self, *queries, **more):
        return find_shots(self.project, self.log, queries, **more)['shots']

    def test_a_shot_is_found_by_what_was_seen(self):
        best = self.find('handshake by a red car')[0]
        self.assertEqual((best['asset'], best['shot'], best['start'], best['end']), ('cam', 1, 0, 10))
        self.assertIn('red', best['matched'])

    def test_other_endings_and_missing_accents_still_match(self):
        self.assertEqual(self.find('kobiety z psami na plazy')[0]['note'], NOTES['walk']['1'])
        self.assertEqual(self.find('samochód')[0]['note'], NOTES['walk']['2'])

    def test_what_was_said_in_a_shot_counts_too(self):
        best = self.find('first engine')[0]
        self.assertEqual((best['asset'], best['shot']), ('cam', 3))
        self.assertIn('first engine', best['said'])

    def test_a_moment_inside_a_long_shot_has_its_own_place(self):
        best = self.find('tear')[0]
        self.assertEqual((best['shot'], best['start'], best['end'], best['best']), (3, 41.2, 44, True))

    def test_several_wordings_are_one_question(self):
        found = self.find('hound', 'dog', 'pies', 'psem')
        self.assertEqual((found[0]['asset'], found[0]['shot']), ('walk', 1))

    def test_empty_words_of_a_question_do_not_count(self):
        self.assertEqual(self.find('ujęcie: ktoś idzie z psem')[0]['score'], 1)
        self.assertEqual(self.find('a shot of somebody who talks')[0]['score'], 1)

    def test_nothing_fitting_gives_nothing(self):
        self.assertEqual(self.find('submarine'), [])
        self.assertEqual(self.find('the', 'a'), [])

    def test_it_says_which_shots_the_film_already_uses(self):
        self.assertEqual(self.find('red car')[0]['used_in'], ['main:c'])
        self.assertEqual(self.find('dron')[0]['used_in'], [])
        self.assertEqual([s['asset'] for s in self.find('car samochod', unused=True)], ['walk'])

    def test_shots_without_a_note_are_listed_with_their_sheet(self):
        log = write_notes(self.project, ANALYSES, {'cam': {'1': 'a car'}}, None)
        todo = to_describe(self.project, ANALYSES, log)
        self.assertEqual([(t['asset'], t['shot'], t['sheet']) for t in todo], [('cam', 2, 'sheet-01.jpg'), ('cam', 3, 'sheet-01.jpg'), ('walk', 1, 'sheet-01.jpg'), ('walk', 2, 'sheet-01.jpg')])
        self.assertIn('4 of 5', find_shots(self.project, log, ['car'])['limitations'][0])

    def test_notes_are_added_and_corrected_without_losing_the_rest(self):
        log = write_notes(self.project, ANALYSES, {'cam': {'2': 'close: an old woman laughs'}}, self.log)
        self.assertEqual(find_shots(self.project, log, ['old woman'])['shots'][0]['shot'], 2)
        self.assertEqual(find_shots(self.project, log, ['autostrada'])['shots'][0]['asset'], 'walk')

    def test_notes_of_another_file_are_not_used(self):
        self.project['assets']['walk']['sha256'] = 'c' * 64
        result = find_shots(self.project, self.log, ['dron'])
        self.assertEqual(result['shots'], [])
        self.assertTrue(any('walk' in line for line in result['limitations']))

    def test_a_note_for_a_shot_that_is_not_there_is_refused(self):
        for bad in ({'cam': {'9': 'x'}}, {'nobody': {'1': 'x'}}, {'cam': {'0:50-0:40': 'x'}}, {'cam': {'1': ' '}}, {'cam': {'95-130': 'x'}}):
            with self.subTest(bad), self.assertRaises(FrameCutError):
                write_notes(self.project, ANALYSES, bad, None)

    def test_short_notes_leave_earlier_and_later_speech_searchable(self):
        analyses = {'cam': analysis(A, 6)}
        self.project['analyses']['cam']['words'] = [
            {'text': 'Opening', 'start': .1, 'end': .5}, {'text': 'Zebra.', 'start': 5, 'end': 5.4}]
        self.log = write_notes(self.project, analyses, {'cam': {'0-1': 'first second'}}, None)
        self.assertEqual(len(self.find('Opening')), 1)
        hit, = self.find('Zebra')
        self.assertEqual((hit['start'], hit['end'], hit['said'], hit['note']), (1, 6, 'Zebra.', ''))
        self.assertEqual(self.find('Zebra', unused=True), [])
        self.log = write_notes(self.project, analyses, {'cam': {'1-3': 'pan', '2-4': 'zoom'}}, self.log)
        self.assertEqual(self.find('Zebra', unused=True)[0]['start'], 4)
        self.assertEqual([(s['start'], s['end']) for s in to_describe(self.project, analyses, self.log)], [(4, 6)])

    def test_a_note_can_cross_a_shot_boundary(self):
        analyses = {'cam': analysis(A, 22, 30)}
        self.log = write_notes(self.project, analyses, {'cam': {'21-22.3': 'pan'}}, None)
        self.assertEqual([(s['shot'], s['start'], s['end']) for s in to_describe(self.project, analyses, self.log)],
                         [(1, 0, 21), (2, 22.3, 30)])
        hit, = self.find('engine')
        self.assertEqual((hit['shot'], hit['start']), (2, 22.3))

    def test_times_are_read_as_people_write_them(self):
        self.assertEqual([moment(t) for t in ('41.2', '0:41.2', '1:02:03')], [41.2, 41.2, 3723])


class Commands(unittest.TestCase):
    def test_log_and_find_from_the_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for name, colour in (('red', 'red'), ('blue', 'blue')):
                subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'testsrc2=s=160x90:r=25:d=2,colorize=hue={0 if name == "red" else 230}', '-c:v', 'libx264', str(root / f'{name}.mp4')], check=True)

            def cli(*args, code=0):
                done = subprocess.run([sys.executable, str(ENGINE / 'framecut.py'), args[0], str(root / 'project.json'), *args[1:]], capture_output=True, text=True)
                self.assertEqual(done.returncode, code, done.stdout + done.stderr)
                return json.loads(done.stdout or done.stderr)
            cli('init', '--id', 'p')
            for n, name in enumerate(('red', 'blue')):
                cli('ingest', '--asset', name, '--media', f'{name}.mp4', '--base-revision', str(n + 1))
            cli('analyze', '--asset', 'all', '--out', 'an')
            todo = cli('log-shots', '--analysis', 'an')
            self.assertEqual(len(todo['to_describe']), 2)
            self.assertTrue((root / todo['to_describe'][0]['sheet']).is_file())
            (root / 'notes.json').write_text(json.dumps({'red': {'1': 'a red test card'}, 'blue': {'1': 'a blue test card'}}))
            self.assertEqual(cli('log-shots', '--analysis', 'an', '--notes', 'notes.json')['to_describe'], [])
            found = cli('find-shots', '--query', 'blue card', '--sheet', 'found.jpg')
            self.assertEqual(found['shots'][0]['asset'], 'blue')
            self.assertTrue((root / 'found.jpg').is_file())


if __name__ == '__main__':
    unittest.main()
