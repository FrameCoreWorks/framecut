"""Script-aware captions: alignment of a known script to timed speech, phrase-aware cue grouping and a caption-font glyph check.

Methods adapted from a review of MoneyPrinterTurbo (MIT): the script is the authority on spelling, speech recognition on timing,
and every guess is reported, never hidden."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
RUNTIME = PACKAGE / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from fc_core import FrameCutError, commit_revision, read_json
from fc_media import ffmpeg, ingest
from framecut import project_init

CLI = RUNTIME / 'framecut.py'


def heard(text, start=0.5, step=0.45, length=0.35):
    return [{'id': f'h{i:03d}', 'text': word, 'start': round(start + i * step, 3), 'end': round(start + i * step + length, 3)}
            for i, word in enumerate(text.split())]


class Alignment(unittest.TestCase):
    def test_script_spelling_with_speech_timing_and_gaps_interpolated(self):
        from fc_align import align_script
        script = 'Pan Kowalski mieszka w Łodzi i lubi ćwiczyć.'
        words = heard('pan kowalsky mieszka w lodzi lubi cwiczyc')   # "i" was not heard; diacritics and a name misrecognised
        result = align_script(words, script)
        self.assertEqual([w['text'] for w in result['words']], script.split())
        self.assertGreaterEqual(result['report']['coverage'], 0.85)
        self.assertEqual(result['report']['unaligned'], [])
        starts = [w['start'] for w in result['words']]
        self.assertEqual(starts, sorted(starts))
        by_text = {w['text']: w for w in result['words']}
        self.assertEqual(by_text['Kowalski']['start'], words[1]['start'])
        self.assertEqual(by_text['Kowalski']['verbatim'], 'kowalsky')
        interpolated = by_text['i']
        self.assertEqual(interpolated['alignment'], 'interpolated')
        self.assertGreater(interpolated['start'], by_text['Łodzi']['end'] - 1e-9)
        self.assertLess(interpolated['end'], by_text['lubi']['start'] + 1e-9)

    def test_words_that_cannot_be_anchored_are_reported_not_guessed(self):
        from fc_align import align_script
        words = heard('dzień dobry państwu')
        result = align_script(words, 'Szanowni zebrani, dzień dobry państwu.')
        edge = result['words'][0]
        self.assertIsNone(edge['start'])
        self.assertEqual([x['text'] for x in result['report']['unaligned']][:1], ['Szanowni'])
        self.assertLess(result['report']['coverage'], 1.0)

    def test_a_script_that_does_not_match_the_speech_is_refused(self):
        from fc_align import align_script
        with self.assertRaises(FrameCutError) as caught:
            align_script(heard('zupełnie inna wypowiedź o pogodzie'), 'Dzisiaj omawiamy budżet na kolejny kwartał w naszym dziale.', minimum=0.6)
        self.assertEqual(caught.exception.code, 'qa_failed')
        self.assertIn('matched', str(caught.exception))

    def test_repeated_phrases_stay_in_order(self):
        from fc_align import align_script
        script = 'raz dwa trzy raz dwa trzy raz dwa trzy'
        result = align_script(heard(script), script)
        starts = [w['start'] for w in result['words']]
        self.assertEqual(starts, sorted(starts))
        self.assertEqual(result['report']['coverage'], 1.0)


class Command(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = tempfile.TemporaryDirectory()
        cls.source = Path(cls.fixtures.name) / 'source.mp4'
        ffmpeg(['-f', 'lavfi', '-i', 'color=gray:s=320x180:r=30:d=6', '-f', 'lavfi', '-i', 'sine=frequency=300:sample_rate=48000:duration=6',
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(cls.source)])

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def test_align_script_rewrites_the_analysis_with_the_scripts_spelling(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy2(self.source, root / 'source.mp4')
            project = project_init(root / 'project.json', 'speech')
            project['assets']['a'] = ingest(root, 'source.mp4', 'a')
            words = heard('dzien dobry wszystkim dzisiaj pokaze wam nowy magazyn')
            project['analyses']['a'] = {'source_hash': project['assets']['a']['sha256'], 'engine': 'test', 'timing': 'asr_word', 'language': 'pl',
                                        'words': [{**w, 'verbatim': w['text'], 'speaker': None, 'confidence': None} for w in words],
                                        'segments': [], 'limitations': []}
            commit_revision(root / 'project.json', project, 1, 'asr')
            (root / 'script.txt').write_text('Dzień dobry wszystkim! Dzisiaj pokażę wam nowy magazyn.', encoding='utf-8')
            done = subprocess.run([sys.executable, '-B', str(CLI), 'align-script', str(root / 'project.json'), '--asset', 'a',
                                   '--script', str(root / 'script.txt'), '--base-revision', '2'], capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr)
            report = json.loads(done.stdout)
            self.assertEqual(report['status'], 'aligned')
            self.assertGreaterEqual(report['coverage'], 0.9)
            saved = read_json(root / 'project.json')
            self.assertEqual(saved['revision'], 3)
            self.assertEqual([w['text'] for w in saved['analyses']['a']['words']][:3], ['Dzień', 'dobry', 'wszystkim!'])

    def test_align_script_needs_word_timing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy2(self.source, root / 'source.mp4')
            project = project_init(root / 'project.json', 'speech')
            project['assets']['a'] = ingest(root, 'source.mp4', 'a')
            project['analyses']['a'] = {'source_hash': project['assets']['a']['sha256'], 'engine': 'test', 'timing': 'segment', 'language': 'pl',
                                        'words': [], 'segments': [{'id': 's1', 'text': 'Dzień dobry', 'start': 0.5, 'end': 1.5}], 'limitations': []}
            commit_revision(root / 'project.json', project, 1, 'asr')
            (root / 'script.txt').write_text('Dzień dobry', encoding='utf-8')
            done = subprocess.run([sys.executable, '-B', str(CLI), 'align-script', str(root / 'project.json'), '--asset', 'a',
                                   '--script', str(root / 'script.txt'), '--base-revision', '2'], capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 2)
            self.assertIn('word timing', done.stderr)


class Grouping(unittest.TestCase):
    def groups(self, text, language='pl', max_words=4):
        from fc_captions import project_captions
        words = [{'id': f'w{i:03d}', 'text': w, 'start': round(i * 0.4, 3), 'end': round(i * 0.4 + 0.3, 3)} for i, w in enumerate(text.split())]
        project = {'revision': 1, 'brief': {'language': language}, 'assets': {'a': {'probe': {'time_base': '1/1000', 'clock': {'num': 1, 'den': 1000},
                   'start_pts': 0, 'duration': 30, 'has_audio': True}, 'sha256': 'a' * 64}},
                   'analyses': {'a': {'source_hash': 'a' * 64, 'timing': 'aligned', 'words': words}}}
        seq = {'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': 600, 'captions': {'enabled': True, 'max_words': max_words},
               'clips': [{'id': 'c1', 'asset': 'a', 'start': 0, 'duration': 600, 'source_in': 0}]}
        return [[w['text'] for w in group] for group in project_captions(project, seq)['groups']]

    def test_a_cue_never_ends_on_a_polish_one_letter_word(self):
        groups = self.groups('Rozmawiałem z kierownikiem w magazynie i okazało się że wszystko działa')
        for group in groups[:-1]:
            self.assertNotIn(group[-1].lower(), {'w', 'z', 'i', 'a', 'o', 'u'}, groups)

    def test_a_cue_breaks_at_the_comma_when_it_has_to_break(self):
        groups = self.groups('Najpierw przyjmujemy towar, potem go kontrolujemy i składujemy na półkach', max_words=5)
        self.assertTrue(any(group[-1].endswith(',') for group in groups), groups)

    def joined(self, words, cuts, asset=lambda i: 'a'):
        """Cues of an edit that keeps `cuts` ((source start, source end) in seconds) back to back."""
        from fc_captions import project_captions
        words = [{'id': f'w{i}', 'text': t, 'start': a, 'end': b} for i, (t, a, b) in enumerate(words)]
        one = {'probe': {'time_base': '1/1000', 'clock': {'num': 1, 'den': 1000}, 'start_pts': 0, 'duration': 30, 'has_audio': True}, 'sha256': 'a' * 64}
        said = {'source_hash': 'a' * 64, 'timing': 'aligned', 'words': words}
        clips, at = [], 0
        for i, (a, b) in enumerate(cuts):
            clips.append({'id': f'c{i}', 'asset': asset(i), 'start': at, 'duration': round((b - a) * 30), 'source_in': round(a * 1000)})
            at += round((b - a) * 30)
        project = {'revision': 1, 'brief': {'language': 'en'}, 'assets': {'a': one, 'b': one}, 'analyses': {'a': said, 'b': said}}
        seq = {'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': at, 'captions': {'enabled': True}, 'clips': clips}
        return [' '.join(w['text'] for w in group) for group in project_captions(project, seq)['groups']]

    SPOKEN = [('I', 1.0, 1.2), ('want', 1.2, 1.5), ('to', 1.5, 1.6), ('be', 1.6, 2.0), ('someone', 5.0, 5.5), ('here.', 5.5, 6.0), ('He', 9.0, 9.4), ('did', 9.4, 10.0)]

    def test_a_pause_cut_out_of_a_sentence_does_not_split_its_cue(self):
        self.assertEqual(self.joined(self.SPOKEN, [(1.0, 2.0), (5.0, 6.0), (9.0, 10.0)]), ['I want to be someone here.', 'He did'])

    def test_a_title_before_a_name_does_not_end_the_cue(self):
        self.assertEqual(self.groups('Remember me as Mr. Caruso. He did', 'en', 8), [['Remember', 'me', 'as', 'Mr.', 'Caruso.'], ['He', 'did']])
        self.assertEqual(self.groups('Zapraszam do dr. Nowaka jutro', 'pl', 8), [['Zapraszam', 'do', 'dr.', 'Nowaka', 'jutro']])

    def test_a_one_word_answer_does_not_run_into_the_next_sentence(self):
        self.assertEqual(self.groups('No. He waited.', 'en', 8), [['No.'], ['He', 'waited.']])

    def test_short_sentence_end_keeps_its_instruction_across_a_brief_hesitation(self):
        words = [('Keep', 0, .4), ('the', .4, .5), ('soil', .5, .8), ('wet.', 1.4, 1.52), ('Wait.', 1.52, 2)]
        self.assertEqual(self.joined(words, [(0, 2)]), ['Keep the soil wet.', 'Wait.'])
        self.assertEqual(self.joined([*words[:3], ('wet.', 3, 3.1)], [(0, 4)]), ['Keep the soil', 'wet.'])

    def test_two_speakers_in_one_recording_have_separate_cues(self):
        from fc_captions import project_captions
        words = [{'id': 'w1', 'text': 'really', 'speaker': 'A', 'start': .1, 'end': .8},
                 {'id': 'w2', 'text': 'yes', 'speaker': 'B', 'start': .9, 'end': 1.6}]
        project = {'revision': 1, 'assets': {'a': {'probe': {'time_base': '1/1000', 'start_pts': 0}}},
                   'analyses': {'a': {'words': words}}}
        seq = {'id': 'main', 'fps': {'num': 25, 'den': 1}, 'duration': 50,
               'clips': [{'id': 'c', 'asset': 'a', 'start': 0, 'duration': 50}]}
        self.assertEqual([g[0]['speaker'] for g in project_captions(project, seq)['groups']], ['A', 'B'])

    def test_a_cut_to_another_recording_or_backwards_still_starts_a_new_cue(self):
        self.assertEqual(self.joined(self.SPOKEN, [(1.0, 2.0), (5.0, 6.0)], lambda i: 'ab'[i]), ['I want to be', 'someone here.'])
        self.assertEqual(self.joined(self.SPOKEN, [(9.0, 10.0), (5.0, 6.0)]), ['He did', 'someone here.'])


class ReadingTime(unittest.TestCase):
    def project(self, timing='aligned', mode='sentence', duration=75, extra=(), overlays=()):
        from fc_captions import project_captions
        words = heard('a bee.', start=.2, step=.16, length=.16) + list(extra)
        p = {'revision': 1, 'brief': {'language': 'en'}, 'assets': {'a': {'probe': {'time_base': '1/1000', 'start_pts': 0}}},
             'analyses': {'a': {'words': words, 'timing': timing}}}
        seq = {'id': 'main', 'fps': {'num': 25, 'den': 1}, 'duration': duration,
               'captions': {'enabled': True, 'mode': mode}, 'overlays': overlays,
               'clips': [{'id': 'c', 'asset': 'a', 'start': 0, 'duration': duration}]}
        return p, seq, project_captions(p, seq)

    def test_a_short_sentence_uses_free_picture_time_without_retiming_words(self):
        from fc_board import panel_plan
        from fc_captions import ass_document, cue_end, sidecars
        p, seq, captions = self.project()
        group, = captions['groups']
        self.assertEqual((captions['words'][-1]['end'], group[-1]['end'], cue_end(group)), (13, 13, 26))
        self.assertNotIn('display_end', captions['words'][-1])
        self.assertEqual(captions['source_mapping_hash'], self.project(mode='kinetic')[2]['source_mapping_hash'])
        written = sidecars(captions)
        self.assertIn('00:00:00,200 --> 00:00:01,040', written['srt'])
        self.assertIn('00:00:01.040', written['vtt'])
        self.assertFalse(written['qa']['warnings'])
        delivery = {'width': 480, 'height': 270}
        self.assertIn('0:00:01.04,Caption', ass_document(p, seq, delivery, captions)[0])
        panels, _ = panel_plan({'sequence': seq, 'captions': captions, 'deliverable': delivery})
        self.assertIn((25, 'a bee.'), [(f['frame'], f['super']) for f in panels])

    def test_a_phrase_that_flashes_by_at_the_default_break_can_fit_as_one_cue(self):
        from fc_captions import project_captions, sidecars, ass_document
        p, seq, _ = self.project(timing='asr_word', duration=100)
        text = 'With her white paint and her scarlet smokestack,'
        ticks = [0, 3, 7, 9, 10, 18, 24, 42, 62]
        words = heard(text)
        for w, a, b in zip(words, ticks, ticks[1:]):
            w.update(start=a / 25, end=b / 25)
        p['analyses']['a']['words'] = words
        wide = {'sequence': 'main', 'width': 480, 'height': 270}
        p['deliverables'] = [wide]
        fixed = project_captions(p, seq)
        self.assertEqual([[w['text'] for w in g] for g in fixed['groups']], [text.split()])
        self.assertFalse(sidecars(fixed)['qa']['warnings'])
        self.assertFalse(ass_document(p, seq, wide, fixed)[1])
        for options in ({'max_words': 6}, {'mode': 'kinetic'}):
            original = project_captions(p, {**seq, 'captions': options})
            self.assertEqual([len(g) for g in original['groups']], [4, 4])
            self.assertEqual(fixed['words'], original['words'])
            self.assertTrue(any('50.0 characters' in w for w in sidecars(original)['qa']['warnings']))
        phone = {'sequence': 'main', 'width': 270, 'height': 480}
        p['deliverables'].append(phone)
        self.assertEqual(len(project_captions(p, seq)['groups']), 2)
        phone['captions'] = False
        self.assertEqual(project_captions(p, seq)['groups'], fixed['groups'])
        p['analyses']['a']['timing'] = 'manual'
        self.assertEqual(len(project_captions(p, seq)['groups']), 2)

    def test_only_join_when_readable_and_split_by_length_alone(self):
        from fc_captions import project_captions
        p, seq, _ = self.project()
        def count(words):
            p['analyses']['a']['words'] = words
            return len(project_captions(p, seq)['groups'])
        # Even all together there is too little room.
        self.assertEqual(count(heard('Then one morning I heard a bee.', start=0, step=.08, length=.08)), 2)
        words = heard('Then one morning I heard a bee.', start=0, step=.20, length=.20)
        self.assertEqual(count(words), 1)
        words[5]['text'] = 'A'
        words[4]['text'] = 'heard.'
        self.assertEqual(count(words), 2)
        words[4]['text'] = 'heard'
        words[5]['speaker'] = words[6]['speaker'] = 'respondent'
        self.assertEqual(count(words), 2)

    def test_leave_a_cue_inside_the_reading_speed_tolerance_alone(self):
        from fc_captions import project_captions, sidecars
        p, seq, _ = self.project(duration=100)
        p['brief']['language'] = 'pl'
        words = heard('Na dworzec weszły jeszcze dwie osoby z małymi dziećmi')
        ticks = [0, 6, 16, 22, 36, 44, 53, 55, 64, 77]
        for w, a, b in zip(words, ticks, ticks[1:]):
            w.update(start=a / 25, end=b / 25)
        p['analyses']['a']['words'] = words
        captions = project_captions(p, seq)
        self.assertEqual([len(g) for g in captions['groups']], [5, 4])
        self.assertFalse(sidecars(captions)['qa']['warnings'])

    def test_stop_at_picture_and_speaker_changes_or_the_end_of_the_edit(self):
        from fc_captions import cue_end
        insert = {'id': 'flower', 'anchor': {'clip': 'c', 'offset': 20}, 'rect': [0, 0, 1, 1], 'duration': 30}
        answer = {'id': 'next', 'speaker': 'B', 'text': 'Yes.', 'start': .76, 'end': 1.6}
        for args, end in [({'timing': 'asr_word', 'overlays': [insert]}, 18), ({'extra': [answer]}, 17),
                          ({'duration': 19}, 19), ({'timing': 'manual'}, 13), ({'mode': 'kinetic'}, 13)]:
            with self.subTest(**args):
                self.assertEqual(cue_end(self.project(**args)[2]['groups'][0]), end)

    def test_bottom_title_blocks_only_over_visible_text_and_limits_added_reading_time(self):
        from fc_captions import ass_document, project_captions, cue_end
        p, seq, _ = self.project()
        title = {'id': 'next', 'text': 'Next week', 'start': 22, 'duration': 5, 'position': 'bottom'}
        seq['texts'] = [title]
        delivery = {'width': 480, 'height': 270}

        def collisions(**options):
            captions = project_captions(p, seq)
            _, warnings = ass_document(p, seq, {**delivery, **options}, captions)
            return [w['event'] for w in warnings if w['code'] == 'caption_text_collision']

        self.assertEqual(cue_end(project_captions(p, seq)['groups'][0]), 20)
        for at, expected in ((22, []), (13, []), (12, ['next']), (0, []), (1, ['next'])):
            title['start'] = at
            self.assertEqual(collisions(), expected, at)
            self.assertEqual(collisions(captions=False), [])


class Glyphs(unittest.TestCase):
    def test_missing_glyphs_are_found_and_polish_letters_are_not_flagged(self):
        from fc_captions import missing_glyphs
        from PIL import ImageFont
        path = subprocess.run(['fc-match', '-f', '%{file}', 'DejaVu Sans'], capture_output=True, text=True).stdout
        if not path or not Path(path).is_file():
            self.skipTest('DejaVu Sans is not installed')
        font = ImageFont.truetype(path, 40)
        self.assertEqual(missing_glyphs(font, 'Zażółć gęślą jaźń ĄĆĘŁŃÓŚŹŻ'), [])
        self.assertEqual(missing_glyphs(font, 'zażółć 漢'), ['漢'])


class BundledFont(unittest.TestCase):
    def test_the_bundled_bold_face_is_burned_in_without_an_installed_font(self):
        from fc_captions import CAPTION_FONT, ass_document, ass_filter
        seq = {'fps': {'num': 30, 'den': 1}, 'duration': 30, 'clips': [], 'captions': {'enabled': False, 'font': CAPTION_FONT},
               'texts': [{'id': 't', 'text': 'Zażółć gęślą', 'at': 0, 'start': 0, 'duration': 30, 'position': 'bottom', 'size': .031}]}
        document, layout = ass_document({'analyses': {}, 'assets': {}}, seq, {'width': 360, 'height': 640}, {'groups': [], 'language': 'pl'})
        self.assertIn('text_small_for_phone', [w['code'] for w in layout])
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'captions.ass').write_text(document, encoding='utf-8')
            (Path(tmp) / 'none.conf').write_text(f'<?xml version="1.0"?><fontconfig><cachedir>{tmp}/cache</cachedir></fontconfig>')
            log = subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-f', 'lavfi', '-i', 'color=gray:s=360x640:d=0.2', '-vf', ass_filter(tmp),
                                  '-f', 'null', '-'], cwd=tmp, capture_output=True, text=True,
                                 env={**os.environ, 'FONTCONFIG_FILE': f'{tmp}/none.conf'}).stderr
        self.assertRegex(log, r'fontselect: \(Inter, 700, 0\) -> Inter-?Bold')


class FontWarning(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = tempfile.TemporaryDirectory()
        cls.source = Path(cls.fixtures.name) / 'source.mp4'
        ffmpeg(['-f', 'lavfi', '-i', 'color=gray:s=320x180:r=30:d=3', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(cls.source)])

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def project(self, root, text):
        from fc_render import compile_project
        shutil.copy2(self.source, root / 'source.mp4')
        project = project_init(root / 'project.json', 'font')
        project['assets']['a'] = ingest(root, 'source.mp4', 'a')
        project['analyses']['a'] = {'source_hash': project['assets']['a']['sha256'], 'timing': 'aligned', 'words': [
            {'id': 'w1', 'text': text, 'start': 0.2, 'end': 1.2}]}
        project['sequences'] = [{'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': 60, 'captions': {'enabled': True},
                                 'clips': [{'id': 'c1', 'asset': 'a', 'start': 0, 'duration': 60, 'source_in': 0}]}]
        project['deliverables'] = [{'id': 'wide', 'sequence': 'main', 'width': 320, 'height': 180}]
        project['authorization'] = 'Authorized synthetic font test'
        return project, compile_project

    def test_a_caption_character_the_font_cannot_draw_is_reported_and_blocks_a_final(self):
        from fc_render import render
        if not shutil.which('fc-match'):
            self.skipTest('fontconfig is not installed')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project, compile_project = self.project(root, 'Zażółć漢')
            warnings = [w for w in compile_project(project, root, 'wide')['warnings'] if w['code'] == 'font_missing_glyphs']
            self.assertEqual([w['chars'] for w in warnings], [['漢']])
            with self.assertRaises(FrameCutError) as caught:
                render(project, root, 'wide', 'final-out', mode='final', max_disk_mb=128)
            self.assertIn('font_missing_glyphs', str(caught.exception))

    def test_polish_letters_in_the_default_font_pass(self):
        if not shutil.which('fc-match'):
            self.skipTest('fontconfig is not installed')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project, compile_project = self.project(root, 'Zażółć gęślą jaźń')
            codes = [w['code'] for w in compile_project(project, root, 'wide')['warnings']]
            self.assertNotIn('font_missing_glyphs', codes)


class TranscriptSanity(unittest.TestCase):
    """Warnings for transcripts that look like recognition failures (Open Design 0.26.0 review, 2026-10-22)."""
    ASSET = {'sha256': 'a' * 64}

    def imported(self, words=(), segments=()):
        from fc_media import transcript_import
        timing = 'asr_word' if words else 'segment'
        return transcript_import(self.ASSET, {'timing': timing, 'words': list(words), 'segments': list(segments)})

    def test_music_note_transcript_warns(self):
        result = self.imported(segments=[{'text': '♪ ♪ ♪', 'start': 0, 'end': 2}, {'text': 'hello there', 'start': 2, 'end': 3}])
        self.assertEqual(len(result['warnings']), 1)
        self.assertIn('music', result['warnings'][0])

    def test_micro_word_spans_warn(self):
        short = [{'text': f'w{i}', 'start': i, 'end': i + (0.02 if i < 6 else 0.3)} for i in range(10)]
        self.assertEqual(len(self.imported(words=short)['warnings']), 1)
        normal = [{'text': f'w{i}', 'start': i, 'end': i + 0.3} for i in range(10)]
        self.assertEqual(self.imported(words=normal)['warnings'], [])

    def test_three_identical_segments_warn(self):
        line = lambda i: {'text': 'Thank you.', 'start': i, 'end': i + 1}
        self.assertEqual(len(self.imported(segments=[line(0), line(1), line(2)])['warnings']), 1)
        self.assertEqual(self.imported(segments=[line(0), line(1), {'text': 'Bye', 'start': 2, 'end': 3}])['warnings'], [])

    def test_empty_transcript_has_no_warnings(self):
        self.assertEqual(self.imported()['warnings'], [])

    def test_clean_transcript_has_no_warnings_and_fingerprint_is_stable(self):
        segments = [{'text': 'Dzień dobry', 'start': 0, 'end': 1}, {'text': 'Zaczynamy', 'start': 1, 'end': 2}]
        first, second = self.imported(segments=segments), self.imported(segments=segments)
        self.assertEqual(first['warnings'], [])
        self.assertEqual(first['fingerprint'], second['fingerprint'])

    def test_english_only_model_with_polish_is_an_error_before_decoding(self):
        import fc_media
        with self.assertRaises(FrameCutError) as caught:
            fc_media.model_language_check(Path('ggml-base.en.bin'), 'pl')
        self.assertEqual(caught.exception.code, 'model_language_mismatch')
        self.assertIsInstance(fc_media.model_language_check(Path('ggml-base.en.bin'), 'auto'), str)
        self.assertIsNone(fc_media.model_language_check(Path('ggml-base.en.bin'), 'en'))
        self.assertIsNone(fc_media.model_language_check(Path('ggml-base.bin'), 'pl'))
        for quantized in ('ggml-base.en-q5_1.bin', 'ggml-tiny.en-q8_0.bin', 'ggml-small.en_q5.bin'):
            with self.assertRaises(FrameCutError):
                fc_media.model_language_check(Path(quantized), 'pl')
        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / 'ggml-base.en.bin'
            model.write_bytes(b'model')
            asset = {'probe': {'has_audio': True, 'audio_index': 1}, 'path': 'clip.wav', 'sha256': 'b' * 64}
            original = fc_media.ffmpeg
            fc_media.ffmpeg = lambda *a, **k: self.fail('decoding started before the language check')
            try:
                with self.assertRaises(FrameCutError) as caught:
                    fc_media.transcribe(tmp, asset, sys.executable, str(model), 'pl')
            finally:
                fc_media.ffmpeg = original
            self.assertEqual(caught.exception.code, 'model_language_mismatch')


if __name__ == '__main__':
    unittest.main()
