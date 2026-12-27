"""Behavioral contract and decoded-media regressions for FrameCut; no external assets/models."""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from fc_core import (FrameCutError, apply_operations, atomic_json, commit_revision, confined, file_hash, fingerprint,
                     ratio, read_json, round_boundary, validate)
from fc_media import has_filter, ffmpeg, ingest, probe, run, transcript_import
from fc_captions import project_captions, sidecars
from fc_render import bind_motion, compile_project, delivery_readiness, motion_request, render, validate_review, verify_delivery
from framecut import project_init, export_edit, propose

NEEDS_LIBASS = 'burned captions/titles need FFmpeg with libass (the ass filter)'


def base_project(root):
    return project_init(root / 'project.json', 'test')


def sequence(fps=None):
    return {'id': 'main', 'fps': fps or {'num': 30, 'den': 1}, 'duration': 60,
            'clips': [], 'texts': [{'id': 'title', 'start': 0, 'duration': 45, 'text': 'Zażółć gęślą', 'position': 'top'}]}


class Contract(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.p = base_project(self.root)
        self.p['sequences'] = [sequence()]
        self.p['deliverables'] = [{'id': 'wide', 'sequence': 'main', 'width': 320, 'height': 180}]

    def tearDown(self): self.tmp.cleanup()

    def test_motion_request_bounds(self):
        for event in ({'id':'m','start':50,'duration':11}, {'id':'m','start':-1,'duration':1}, {'id':'m','start':0,'duration':True}):
            with self.assertRaises(FrameCutError): motion_request(self.p,self.p['sequences'][0],event,self.p['deliverables'][0])

    def test_review_readiness_never_promotes_partial_or_failed_review(self):
        e={'reviewer':'fixture','scope':'all frames','observations':'synthetic test','outcome':'pass','picture_watched':True,'audio_heard':True}
        self.assertEqual(delivery_readiness({'status':'NOT_RUN'})['status'],'REVIEW_REQUIRED')
        self.assertEqual(delivery_readiness(e)['status'],'REVIEW_REQUIRED')
        e['coverage']='full';self.assertEqual(delivery_readiness(e)['status'],'READY')
        e['audio_heard']=False;self.assertEqual(delivery_readiness(e)['status'],'REVIEW_REQUIRED')
        e['audio_intentionally_silent']=True;self.assertEqual(delivery_readiness(e)['status'],'READY')
        e['outcome']='needs_revision';self.assertEqual(delivery_readiness(e)['status'],'BLOCKED')
        for k,v in [('reviewer',True),('scope',[]),('audio_heard','yes'),('coverage','almost')]:
            bad=copy.deepcopy(e);bad[k]=v
            with self.assertRaises(FrameCutError):validate_review(bad)

    def test_exact_rational_clock_and_sample_boundary(self):
        fps = ratio({'num': 30000, 'den': 1001})
        self.assertEqual(Fraction(18000)/fps, Fraction(3003,5))
        self.assertEqual(round_boundary(Fraction(18000)/fps*48000), 28828800)
        self.assertEqual(round_boundary(Fraction(1,2)), 1)
        self.assertEqual(round_boundary(Fraction(-1,2)), -1)

    def test_bool_and_nonfinite_not_numbers(self):
        for value in (True, float('nan'), float('inf'), -2, 0):
            p = copy.deepcopy(self.p); p['sequences'][0]['duration'] = value
            with self.assertRaises((FrameCutError, ValueError)): validate(p)

    def test_unknown_schema_and_fields(self):
        for value in (True, '1', 0, 2):
            p = copy.deepcopy(self.p); p['schema_version'] = value
            with self.assertRaises(FrameCutError): validate(p)
        p = copy.deepcopy(self.p); p['shell'] = 'echo unsafe'
        with self.assertRaises(FrameCutError): validate(p)

    def test_duplicate_json_key_rejected(self):
        f = self.root / 'bad.json'; f.write_text('{"id":1,"id":2}')
        with self.assertRaises(FrameCutError): read_json(f)

    def test_traversal_absolute_and_symlink(self):
        for v in ('../outside', '/tmp/outside', 'a/../b', 'a//b', 'a\\b'):
            with self.assertRaises(FrameCutError): confined(self.root, v)
        (self.root/'link').symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(FrameCutError): confined(self.root, 'link/output')

    def test_symlinked_project_folder_is_canonicalized(self):
        # macOS: tempfile and /var live under /var -> /private/var; a symlinked ancestor must work.
        real = self.root / 'real'; real.mkdir()
        alias = self.root / 'alias'; alias.symlink_to(real, target_is_directory=True)
        project_init(alias / 'p.json', 'aliased')
        self.assertTrue((real / 'p.json').is_file())
        (real / 'q.json').symlink_to(real / 'missing.json')  # dangling: only the symlink rule rejects it
        with self.assertRaises(FrameCutError): project_init(real / 'q.json', 'linked')

    def test_unicode_and_spaces(self):
        f = confined(self.root, "materiał ' Łódź [1], #/wynik.json")
        atomic_json(f, {'text': 'żółć'})
        self.assertEqual(read_json(f)['text'], 'żółć')

    def test_outputs_are_not_overwritten(self):
        f = self.root/'protected.json'; atomic_json(f, {'a': 1})
        with self.assertRaises(FrameCutError): atomic_json(f, {'a': 2})
        self.assertEqual(read_json(f), {'a': 1})

    def test_stale_revision_and_immutable_history(self):
        first = commit_revision(self.root/'project.json', self.p, 1, 'assemble')
        with self.assertRaises(FrameCutError) as error: commit_revision(self.root/'project.json', first, 1, 'stale')
        self.assertEqual(error.exception.code, 'stale_revision')
        original = read_json(self.root/'.framecut/test/history/r1.json')
        self.assertEqual(original['sequences'], [])
        self.assertEqual(first['revision'], 2)

    def test_unknown_operation_does_not_mutate(self):
        before = fingerprint(self.p)
        with self.assertRaises(FrameCutError): apply_operations(self.p, [{'op':'execute','sequence':'main','value':'touch x'}])
        self.assertEqual(before, fingerprint(self.p))

    def test_caption_revision_keeps_analysis(self):
        revised, invalid = apply_operations(self.p, [{'op':'set_captions','sequence':'main','value':{'enabled':False,'size':.08}}])
        self.assertEqual(revised['analyses'], self.p['analyses'])
        self.assertNotIn('mix', invalid)
        self.assertNotIn('picture', invalid)

    def test_orphan_anchor_rejected(self):
        self.p['sequences'][0]['texts'][0].pop('start')
        self.p['sequences'][0]['texts'][0]['anchor'] = {'clip':'gone','offset':0}
        with self.assertRaises(FrameCutError) as e: validate(self.p)
        self.assertEqual(e.exception.code,'missing_anchor')

    def test_invalid_locks_cannot_corrupt_project(self):
        for bad in (None, 'take', ['missing'], [True]):
            with self.assertRaises(FrameCutError):
                apply_operations(self.p, [{'op':'set_locks','value':bad}])
        self.assertEqual(read_json(self.root/'project.json')['locks'], [])

    def test_no_speech_does_not_invent_transcript(self):
        self.p['assets']['still'] = {'sha256':'a'*64}
        result = propose(self.p, 'still')
        self.assertEqual(result['candidates'], [])
        self.assertEqual(result['status'], 'needs_editorial_analysis')

    def test_caption_projection_and_owner_sidecars(self):
        p = self.p
        p['assets']['a'] = {'probe':{'time_base':'1/1000','start_pts':5000}}
        p['analyses']['a'] = {'timing':'manual','words':[{'id':'w','text':'Żółć','start':10.4,'end':10.8}]}
        seq = p['sequences'][0]; seq['duration']=240
        seq['clips'] = [{'id':'c','asset':'a','start':120,'duration':120,'source_in':15000}]
        projection = project_captions(p,seq)
        self.assertEqual((projection['words'][0]['start'],projection['words'][0]['end']),(132,144))
        files = sidecars(projection,'pl')
        self.assertIn('00:00:04,400 --> 00:00:04,800', files['srt'])
        self.assertIn('Żółć',files['vtt'])

    def test_independent_narration_caption_source_and_anchor(self):
        p=self.p;p['assets']['a']={'probe':{'time_base':'1/1000','start_pts':0}}
        p['analyses']['a']={'timing':'manual','words':[{'id':'w','text':'narration','start':.2,'end':.6}]}
        seq=p['sequences'][0];seq['clips']=[{'id':'picture','asset':'a','start':15,'duration':30}]
        seq['audio']=[{'id':'voice','asset':'a','anchor':{'clip':'picture','offset':3},'duration':30}]
        seq['captions']={'sources':['voice']}
        result=project_captions(p,seq)
        self.assertEqual(result['words'][0]['start'],24)
        self.assertEqual(result['words'][0]['clip'],'voice')

    def test_caption_selection_and_language_follow_the_current_dialogue(self):
        p, seq = self.p, self.p['sequences'][0]
        for asset, language in [('camera', 'en'), ('mic', 'PL_pl')]:
            p['assets'][asset] = {'probe': {'time_base': '1/1000', 'start_pts': 0, 'has_audio': True}}
            p['analyses'][asset] = {'language': language, 'words': [{'id': 'w', 'text': asset, 'start': .4, 'end': .8}]}
        seq['clips'] = [{'id': 'pic', 'asset': 'camera', 'start': 0, 'duration': 30, 'mute': True}]
        seq['audio'] = [{'id': 'voice', 'asset': 'mic', 'anchor': {'clip': 'pic', 'offset': 6}, 'duration': 24,
                         'speed': {'num': 2, 'den': 1}},
                        {'id': 'song', 'asset': 'camera', 'start': 0, 'duration': 60, 'bus': 'music'},
                        {'id': 'fx', 'asset': 'camera', 'start': 0, 'duration': 60, 'bus': 'sfx'}]
        def captions():
            return project_captions(p, seq)
        self.assertEqual([(w['clip'], w['start'], w['end']) for w in captions()['words']], [('voice', 12, 18)])
        self.assertEqual(sidecars(captions())['qa']['rules']['max_cps'], 17)
        seq['clips'][0]['mute'] = False
        p['assets']['camera']['probe']['has_audio'] = False
        self.assertEqual([w['clip'] for w in captions()['words']], ['voice'])
        p['assets']['camera']['probe']['has_audio'] = True
        seq['clips'][0]['mute'] = True
        seq['audio'][0]['mute'] = True
        self.assertEqual(captions()['words'], [])
        seq['audio'][0]['mute'] = False
        seq['clips'].append({'id': 'extra', 'asset': 'camera', 'start': 30, 'duration': 30})
        self.assertEqual([w['clip'] for w in captions()['words']], ['voice', 'extra'])
        mixed = sidecars(captions())['qa']
        self.assertIsNone(mixed['rules']['max_cps'])
        self.assertIn('Unknown', mixed['warnings'][0])
        seq['captions'] = {'sources': ['pic']}
        self.assertEqual([w['clip'] for w in captions()['words']], ['pic'])
        self.assertEqual(sidecars(captions())['qa']['rules']['max_cps'], 20)
        p['brief'] = {'language': 'en-US', 'caption_language': 'pl-PL'}
        self.assertEqual(sidecars(captions())['qa']['rules']['max_cps'], 17)
        seq['captions']['sources'] = []
        self.assertEqual(captions()['words'], [])

    def test_caption_changes_compare_the_same_cue_with_its_verbatim_words(self):
        p, seq = self.p, self.p['sequences'][0]
        p['assets']['a'] = {'probe': {'time_base': '1/1000', 'start_pts': 0}}
        seq['clips'] = [{'id': 'c', 'asset': 'a', 'start': 0, 'duration': 60}]
        word = {'id': 'w', 'start': 0, 'end': 2}
        p['analyses']['a'] = {'words': [word], 'language': 'pl'}
        for original, shown, number, dropped in [
            ('Niebo, 5,0 zł', 'Niebo! 5.0 zł', False, False),
            ('Niebo', 'Chmury', False, False),
            ('„NIE”, nie!', 'Nie!', False, True),
            ('−15', '15', True, False),
            ('10 i 20', '20 i 10', True, False),
            ('10 i 10', '10', True, False),
            ('Nie ma 100', 'Niech ma 1000', True, True),
        ]:
            with self.subTest(original=original, shown=shown):
                word.update(text=shown, verbatim=original)
                warnings = sidecars(project_captions(p, seq))['qa']['warnings']
                self.assertEqual(len(warnings), int(number) + int(dropped), warnings)
                self.assertEqual(any('number' in w for w in warnings), number)
                self.assertEqual(any('dropped' in w and 'nie' in w for w in warnings), dropped)

    def test_half_source_tick_quantization_is_not_a_clipped_word(self):
        p=self.p;p['assets']['a']={'probe':{'time_base':'1/15360','start_pts':0}}
        p['analyses']['a']={'words':[{'id':'w','text':'word','start':3.28,'end':3.5}]}
        seq=p['sequences'][0];seq['clips']=[{'id':'c','asset':'a','start':0,'duration':30,'source_in':50381}]
        result=project_captions(p,seq)
        self.assertEqual(result['warnings'],[])
        self.assertEqual(result['words'][0]['start'],0)

    def test_cut_word_and_segment_are_flagged(self):
        p=self.p; p['assets']['a']={'probe':{'time_base':'1/1000','start_pts':0}}
        seq=p['sequences'][0]; seq['clips']=[{'id':'c','asset':'a','start':0,'duration':30,'source_in':500}]
        for key,code in [('words','clipped_word'),('segments','partial_segment')]:
            p['analyses']['a']={key:[{'id':'w','text':'not safe','start':0.4,'end':0.8}]}
            self.assertEqual(project_captions(p,seq)['warnings'][0]['code'],code)

    def test_unknown_word_time_never_becomes_zero(self):
        p=self.p; p['assets']['a']={'probe':{'time_base':'1/1000','start_pts':0}}
        p['analyses']['a']={'words':[{'id':'w','text':'unknown','start':None,'end':None}]}
        seq=p['sequences'][0]; seq['clips']=[{'id':'c','asset':'a','start':0,'duration':30,'source_in':0}]
        result=project_captions(p,seq)
        self.assertEqual(result['words'],[]); self.assertEqual(result['warnings'][0]['code'],'unknown_timing')

    def test_sentence_captions_keep_short_whole_words_and_measured_source_times(self):
        p = self.p
        p['assets']['a'] = {'probe': {'time_base': '1/1000', 'start_pts': 0}}
        seq = p['sequences'][0]
        seq.update(fps={'num': 25, 'den': 1}, clips=[{'id': 'c', 'asset': 'a', 'start': 10, 'duration': 30, 'source_in': 0}])
        times = [('Keep', .5, .53), ('it', .53, .8), ('a', .8, .81), ('secret', .81, 1.19), ('now', 1.19, 1.2)]
        p['analyses']['a'] = {'words': [{'id': str(i), 'text': text, 'start': a, 'end': b}
                                        for i, (text, a, b) in enumerate(times)]}
        projection = project_captions(p, seq)
        words = projection['words']
        self.assertEqual([(w['text'], w['source_start'], w['source_end']) for w in words], times)
        self.assertEqual([(w['start'], w['end']) for w in words], [(22, 23), (23, 30), (30, 31), (31, 39), (39, 40)])
        self.assertEqual([w['code'] for w in projection['warnings']], ['word_one_frame'] * 3)
        self.assertIn('Keep it a secret now', sidecars(projection)['srt'])
        seq['captions'] = {'enabled': True, 'mode': 'kinetic'}
        self.assertEqual([w['code'] for w in project_captions(p, seq)['warnings']], ['subframe_word'] * 3)

    def test_a_frame_cannot_be_taken_from_another_single_frame_word(self):
        p = self.p
        p['assets']['a'] = {'probe': {'time_base': '1/25', 'start_pts': 0}}
        seq = p['sequences'][0]
        seq.update(fps={'num': 25, 'den': 1}, clips=[{'id': 'c', 'asset': 'a', 'start': 0, 'duration': 4, 'source_in': 0}])
        p['analyses']['a'] = {'words': [{'id': 'w', 'text': 'a', 'start': 0, 'end': .01},
                                        {'id': 'x', 'text': 'bee', 'start': .01, 'end': .04},
                                        {'id': 'y', 'text': 'flew.', 'start': .15, 'end': .3}]}
        projection = project_captions(p, seq)
        self.assertIn({'code': 'subframe_word', 'word': 'w', 'clip': 'c'}, projection['warnings'])
        self.assertEqual([w['text'] for w in projection['words']], ['bee'])

    def test_child_timeout_is_bounded(self):
        with self.assertRaises(FrameCutError) as e: run([sys.executable,'-c','import time; time.sleep(5)'], .05)
        self.assertEqual(e.exception.code,'resource_limit')

    def test_missing_capability_is_specific(self):
        with self.assertRaises(FrameCutError) as e: run(['framecut-no-such-executable'],1)
        self.assertEqual(e.exception.code,'missing_capability')


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg/FFprobe not installed')
class Media(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = tempfile.TemporaryDirectory(); cls.source = Path(cls.fixtures.name)/'source.mp4'
        ffmpeg(['-f','lavfi','-i','color=red:s=320x180:r=30:d=3','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=3',
                '-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',str(cls.source)])

    @classmethod
    def tearDownClass(cls): cls.fixtures.cleanup()

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        shutil.copy2(self.source,self.root/'source.mp4')
        self.p=base_project(self.root); self.p['assets']['a']=ingest(self.root,'source.mp4','a')
        self.p['sequences']=[sequence()]; self.p['sequences'][0]['clips']=[{'id':'c1','asset':'a','start':0,'duration':60,'source_in':0}]
        self.p['deliverables']=[{'id':'wide','sequence':'main','width':320,'height':180}]
        self.p['authorization']='Authorized synthetic test render'

    def tearDown(self): self.tmp.cleanup()

    def test_planner_next_step_runs_from_another_folder_without_saving(self):
        import io
        import shlex
        from contextlib import redirect_stdout
        from unittest.mock import patch
        from framecut import dry_run_command, main
        project = self.root / "speaker's edit.json"
        self.p['sequences'][0]['texts'] = []
        atomic_json(project, self.p)
        original = project.read_bytes()
        atomic_json(self.root / 'notes.json', [{'start': .3, 'end': 1.3}])
        atomic_json(self.root / 'shots.json', {'sequence': 'new', 'fps': 30, 'clips': [{'asset': 'a', 'in': 0, 'out': 2}]})
        for command, args in [('plan-cuts', ['--sequence', 'main', '--silences', 'notes.json']),
                              ('plan-assembly', ['--spec', str(self.root / 'shots.json')]),
                              ('backtime-music', ['--sequence', 'main', '--asset', 'a', '--land-at', '2.5'])]:
            with redirect_stdout(io.StringIO()) as out, patch('sys.platform', 'linux'):
                self.assertEqual(main([command, str(project), *args, '--out', command + '.json', '--ops-out', command + ' joins.ops']), 0)
            argv = shlex.split(json.loads(out.getvalue())['next'])
            self.assertIn('--dry-run', argv)
            result = subprocess.run(argv, cwd=self.root.parent, capture_output=True, text=True, check=True)
            self.assertEqual(json.loads(result.stdout)['status'], 'dry_run')
            self.assertEqual(project.read_bytes(), original)
        with patch('sys.platform', 'win32'):
            self.assertIn("speaker''s edit.json'", dry_run_command(project, 1, 'joins.ops', 'assembly'))

    def test_cli_hashes_once_on_compile_and_again_after_preview(self):
        import io
        from contextlib import redirect_stdout, redirect_stderr
        from unittest.mock import patch
        from framecut import main
        project = self.root / 'project.json'
        commit_revision(project, self.p, 1, 'assemble')
        media = self.root / 'source.mp4'
        for cmd, out, args, count in [('compile', 'cut.json', [], 1), ('preview-frame', 'cut.png', ['--frame', '0'], 2)]:
            with patch('fc_core.file_hash', wraps=file_hash) as hashes, redirect_stdout(io.StringIO()):
                self.assertEqual(main([cmd, str(project), '--deliverable', 'wide', '--out', out, *args]), 0)
            self.assertEqual(sum(call.args == (media.resolve(),) for call in hashes.call_args_list), count)
        stat = media.stat()
        data = media.read_bytes()
        media.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        os.utime(media, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        for cmd, args in [('compile', []), ('preview-frame', ['--frame', '0']), ('render', ['--estimate']),
                          ('render', ['--foreground']), ('storyboard', []), ('check-legibility', [])]:
            with redirect_stderr(io.StringIO()) as error:
                self.assertEqual(main([cmd, str(project), '--deliverable', 'wide', '--out', 'other.png', *args]), 2)
            self.assertEqual(json.loads(error.getvalue())['error']['code'], 'stale_source')
            self.assertFalse((self.root / 'other.png').exists())

    def test_batch_ingest_is_one_revision_with_per_source_choices(self):
        import io
        from contextlib import redirect_stdout
        from framecut import main
        project = self.root / 'project.json'
        ffmpeg(['-i', str(self.source), '-map', '0:v', '-map', '0:a', '-map', '0:a', '-c', 'copy', str(self.root / 'multi.mp4')])
        rows = [{'asset': 'angle', 'media': 'source.mp4'},
                {'asset': 'mic', 'media': 'multi.mp4', 'rights': 'test use', 'provenance': 'recorder', 'audio_index': 2}]
        atomic_json(self.root / 'inputs.json', rows)
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(['ingest', str(project), '--batch', 'inputs.json', '--base-revision', '1',
                                   '--rights', 'shared', '--provenance', 'camera']), 0)
        self.assertEqual(json.loads(out.getvalue()), {'status': 'ingested', 'revision': 2, 'assets': ['angle', 'mic']})
        self.assertEqual(read_json(project)['assets'], {
            'angle': ingest(self.root, 'source.mp4', 'angle', 'shared', 'camera'),
            'mic': ingest(self.root, 'multi.mp4', 'mic', 'test use', 'recorder', audio_index=2)})
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(['undo', str(project), '--revision', '1', '--base-revision', '2']), 0)
        self.assertEqual(read_json(project)['assets'], {})
        self.assertEqual(file_hash(self.source), file_hash(self.root / 'source.mp4'))

    def test_one_bad_member_cannot_save_a_partial_import(self):
        import io
        from contextlib import redirect_stderr
        from framecut import main
        project = self.root / 'project.json'
        original = project.read_bytes()
        first = {'asset': 'angle', 'media': 'source.mp4'}
        second = {'asset': 'other', 'media': 'source.mp4'}
        for rows in ([], [first, first], [first, {**second, 'media': '../source.mp4'}],
                     [first, {**second, 'audio_index': 0}], [first, {**second, 'right': 'typo'}]):
            atomic_json(self.root / 'inputs.json', rows, overwrite=True)
            with redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main(['ingest', str(project), '--batch', 'inputs.json', '--base-revision', '1']), 2)
            self.assertEqual(json.loads(err.getvalue())['status'], 'error')
            self.assertEqual(project.read_bytes(), original)
        atomic_json(self.root / 'inputs.json', [first], overwrite=True)
        with redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main(['ingest', str(project), '--batch', 'inputs.json', '--base-revision', '0']), 2)
        self.assertEqual(json.loads(err.getvalue())['error']['code'], 'stale_revision')
        self.assertEqual(project.read_bytes(), original)

    def test_camera_plan_follows_recorder_without_pinning_sources(self):
        from fc_assembly import plan_assembly
        from fc_sync import plan_cameras
        p = self.p
        ffmpeg(['-i', str(self.root/'source.mp4'), '-vn', str(self.root/'rec.wav')])
        p['assets']['rec'] = ingest(self.root, 'rec.wav', 'rec')
        for asset, text in [('a', 'Camera'), ('rec', 'Recorder')]:
            p['analyses'][asset] = transcript_import(p['assets'][asset], {
                'segments': [{'text': text, 'start': .2, 'end': .6}]})
        sync = {'schema': 'framecut-sync/1', 'reference': 'a', 'sources': {k: v['sha256'] for k, v in p['assets'].items()},
                'recordings': {'rec': {'found': True, 'offset': 0, 'drift': 0}}}
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                p['sequences'][0]['captions'] = {'enabled': enabled}
                planned, _ = apply_operations(p, plan_cameras(p, 'main', sync, {}, 'rec')['operations'])
                seq = planned['sequences'][0]
                self.assertNotIn('sources', seq['captions'])
                self.assertEqual([w['text'] for w in project_captions(planned, seq)['words']], ['Recorder'])
                rebuild = plan_assembly(planned, {'sequence': 'main', 'replace': True, 'clips': [{'asset': 'a', 'in': 0, 'out': 2}]})
                rebuilt, _ = apply_operations(planned, rebuild['operations'])
                self.assertEqual([w['text'] for w in project_captions(rebuilt, rebuilt['sequences'][0])['words']], ['Camera'])

    def test_selected_audio_keeps_its_start_on_the_picture_clock(self):
        import wave
        from unittest.mock import patch
        from fc_media import transcribe

        # Only the recogniser is simulated. Place the word 100 ms into the tone it receives.
        def worker(argv, *args, **kwargs):
            if 'asr-worker' not in argv:
                return run(argv, *args, **kwargs)
            with wave.open(argv[argv.index('asr-worker') + 1]) as wav:
                samples = memoryview(wav.readframes(wav.getnframes())).cast('h')
                onset = next((i for i, x in enumerate(samples) if abs(x) > 100), None)
                self.assertIsNotNone(onset, 'the silent microphone reached the recogniser')
                start = round(onset / wav.getframerate(), 2)
            return json.dumps({'timing': 'asr_word', 'language': 'pl',
                               'words': [{'text': 'Głos', 'start': start + .1, 'end': start + .4}]}), ''

        model = self.root/'test.bin'
        model.write_bytes(b'test')
        for index in (1, 2):
            with self.subTest(index=index):
                name = f'tracks{index}.mov'
                ffmpeg(['-f', 'lavfi', '-i', 'color=s=160x90:r=25:d=3',
                        '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=mono:d=3',
                        '-itsoffset', '1', '-f', 'lavfi', '-i', 'sine=d=2:r=48000',
                        '-map', '0:v', '-map', f'{3-index}:a', '-map', f'{index}:a',
                        '-c:v', 'libx264', '-c:a', 'pcm_s16le', str(self.root/name)])
                self.assertEqual(probe(self.root/name)['audio_index'], 1)
                asset = self.p['assets']['a'] = ingest(self.root, name, 'a', audio_index=index)
                with patch('fc_media.run', worker):
                    self.p['analyses']['a'] = transcribe(self.root, asset, sys.executable, model, 'pl', word_times=True)
                seq = sequence({'num': 25, 'den': 1})
                seq['clips'] = [{'id': 'c', 'asset': 'a', 'start': 0, 'duration': 60}]
                word, = project_captions(self.p, seq)['words']
                self.assertEqual((word['start'], word['end']), (28, 35))
                if index == 2:
                    export = export_edit(self.p, self.root, 'main', 'handoff')
                    self.assertTrue(any('audio stream 2' in issue for issue in export['losses']))
                with self.assertRaises(FrameCutError):
                    ingest(self.root, name, 'invalid', audio_index=0)  # picture stream

                # A cleaner side on the selected recorder's clock starts half a second into that stream.
                voice = self.root / f'voice{index}.wav'
                ffmpeg(['-f', 'lavfi', '-i', 'sine=r=48000:d=1.5', '-af', 'adelay=500', str(voice)])
                asset['voice'] = {'path': voice.name, 'sha256': file_hash(voice)}
                with patch('fc_media.run', worker):
                    clean = transcribe(self.root, asset, sys.executable, model, 'pl', word_times=True)
                self.assertAlmostEqual(clean['words'][0]['start'], 1.6, places=2)
                self.assertEqual(clean['voice_hash'], file_hash(voice))
                self.assertEqual(clean['source_hash'], asset['sha256'])
                voice.write_bytes(b'changed')
                with self.assertRaisesRegex(FrameCutError, 'voice changed'):
                    transcribe(self.root, asset, sys.executable, model, 'pl', word_times=True)

    def test_a_gap_before_a_word_survives_import_and_playback(self):
        from fc_media import fit_recogniser_words
        from fc_render import Cache, soundtrack
        from fc_shots import sound_levels
        ffmpeg(['-f', 'lavfi', '-i', 'color=s=160x90:r=30:d=3', '-f', 'lavfi', '-i',
                "aevalsrc='if(between(t,1.5,1.9),0.25*sin(2*PI*440*t),0)':s=48000:d=3",
                '-af', "aselect='not(between(t,0.4,0.9))'", '-c:a', 'pcm_s16le', str(self.root/'gap.mkv')])
        asset = self.p['assets']['a'] = ingest(self.root, 'gap.mkv', 'a')
        data = {'timing': 'asr_word', 'words': [{'text': 'tak', 'start': 1.55, 'end': 1.85}]}
        fitted = fit_recogniser_words(self.root/'gap.mkv', asset, data)
        self.assertEqual(fitted['words'], data['words'])
        seq = self.p['sequences'][0]
        mix = soundtrack(self.root, self.p, seq, {}, Cache(self.root, 'gap', {}, 60))
        levels = sound_levels(mix, 0, 2, run)
        self.assertAlmostEqual(next(i for i, db in enumerate(levels) if db > -40) * .02, 1.5, delta=.04)

    @unittest.skipUnless(has_filter('ass'), NEEDS_LIBASS)
    def test_fast_polish_and_meaning_warnings_allow_a_final(self):
        self.p['sequences'][0].update(texts=[], captions={'enabled': True, 'corrections': {'a:s': 'Zapłać teraz 1000 zł'}})
        self.p['analyses']['a'] = transcript_import(self.p['assets']['a'], {
            'language': 'pl-PL', 'segments': [{'id': 's', 'text': 'Nie zapłać teraz 100 zł', 'start': .5, 'end': 1.5}]})
        self.p = commit_revision(self.root/'project.json', self.p, 1, 'import')
        result = render(self.p, self.root, 'wide', 'polish', mode='final', max_disk_mb=128)
        qa = read_json(self.root/'polish/caption-qa.json')
        self.assertEqual((qa['status'], qa['rules']['language'], qa['rules']['max_cps']), ('PASS', 'pl', 17))
        self.assertIn('20.0 characters per second', qa['warnings'][0])
        self.assertEqual(len(qa['warnings']), 3)
        self.assertTrue(all('cue 1 (00:00:00,500)' in w for w in qa['warnings']))
        self.assertTrue(any('100' in w and '1000' in w and 'number' in w for w in qa['warnings']))
        self.assertTrue(any('nie' in w and 'dropped' in w for w in qa['warnings']))
        for report in (result, read_json(self.root/'polish/receipt.json')):
            self.assertIn(qa['warnings'][0], [w.get('message') for w in report['warnings']])
        self.assertIn('Zapłać teraz 1000 zł', (self.root/'polish/captions.srt').read_text())
        self.assertEqual(self.p['analyses']['a']['segments'][0]['text'], 'Nie zapłać teraz 100 zł')

    def motion_fixture(self):
        seq=self.p['sequences'][0];seq['duration']=90;seq['clips'][0]['duration']=90
        self.p=commit_revision(self.root/'project.json',self.p,1,'request fixture')
        atomic_json(self.root/'motion.json',{'renderer':'synthetic FFmpeg fixture'})
        return motion_request(self.p,self.p['sequences'][0],self.p['sequences'][0]['clips'][0],self.p['deliverables'][0])

    def test_motion_return_survives_ingest_revision_and_rejects_moved_placement(self):
        request=self.motion_fixture()
        self.p['assets']['new']=ingest(self.root,'source.mp4','new')
        self.p=commit_revision(self.root/'project.json',self.p,2,'ingest return')
        self.p['assets']['a']['motion_contract']=bind_motion(self.p,self.root,'a','motion.json',Fraction(30),request)
        self.p=commit_revision(self.root/'project.json',self.p,3,'bind return')
        compile_project(self.p,self.root,'wide')
        self.p['sequences'][0]['duration']=120;self.p['sequences'][0]['clips'][0]['start']=30
        with self.assertRaises(FrameCutError) as e:compile_project(self.p,self.root,'wide')
        self.assertEqual(e.exception.code,'stale_revision')

    def test_motion_rejects_an_empty_authoring_contract_even_with_matching_media(self):
        request = self.motion_fixture()
        for name, document in [('empty.json', {}), ('array.json', [{'renderer': 'synthetic'}])]:
            atomic_json(self.root / name, document)
            with self.subTest(name), self.assertRaisesRegex(FrameCutError, 'non-empty JSON object'):
                bind_motion(self.p, self.root, 'a', name, Fraction(30), request)
        self.assertNotIn('motion_contract', self.p['assets']['a'])

    def test_motion_rejects_changed_context_and_wrong_project(self):
        request=self.motion_fixture()
        for change in ('brief','sequence','delivery','project'):
            p=copy.deepcopy(self.p);r=copy.deepcopy(request)
            if change=='brief':p['brief']['style']='changed'
            elif change=='sequence':p['sequences'][0]['duration']=91
            elif change=='delivery':p['deliverables'][0]['width']=640
            else:r['project_id']='other'
            if change!='project':p=commit_revision(self.root/'project.json',p,p['revision'],'changed context');self.p=p
            with self.assertRaises(FrameCutError) as e:bind_motion(p,self.root,'a','motion.json',Fraction(30),r)
            self.assertEqual(e.exception.code,'stale_revision')

    def test_motion_media_duration_fps_dimensions_and_alpha_are_checked(self):
        request=self.motion_fixture()
        for field,value in [('duration_frames',60),('alpha','straight')]:
            r=copy.deepcopy(request);r[field]=value
            with self.assertRaises(FrameCutError) as e:bind_motion(self.p,self.root,'a','motion.json',Fraction(30),r)
            self.assertEqual(e.exception.code,'qa_failed')
        with self.assertRaises(FrameCutError):bind_motion(self.p,self.root,'a','motion.json',Fraction(24),request)
        ffmpeg(['-f','lavfi','-i','color=blue:s=160x90:r=30:d=3','-c:v','libx264',str(self.root/'small.mp4')])
        self.p['assets']['small']=ingest(self.root,'small.mp4','small')
        self.p=commit_revision(self.root/'project.json',self.p,2,'ingest wrong size')
        with self.assertRaises(FrameCutError) as e:bind_motion(self.p,self.root,'small','motion.json',Fraction(30),request)
        self.assertEqual(e.exception.code,'qa_failed')

    def test_legacy_motion_binding_is_preview_only(self):
        atomic_json(self.root/'motion.json',{'renderer':'legacy'})
        self.p['assets']['a']['motion_contract']={'path':'motion.json','sha256':file_hash(self.root/'motion.json'),'fps':{'num':30,'den':1}}
        self.assertIn('unbound_motion',[w['code'] for w in compile_project(self.p,self.root,'wide')['warnings']])
        with self.assertRaises(FrameCutError) as e:render(self.p,self.root,'wide','blocked',mode='final',max_disk_mb=128)
        self.assertEqual(e.exception.code,'qa_failed');self.assertFalse((self.root/'blocked').exists())

    def test_receipt_and_verify_name_the_plugin_release(self):
        plugin = json.loads((Path(__file__).resolve().parents[1]/'plugin.json').read_text())['version']
        self.p['sequences'][0]['texts']=[]
        self.p=commit_revision(self.root/'project.json',self.p,1,'assemble')
        render(self.p,self.root,'wide','versioned',max_disk_mb=128)
        receipt=json.loads((self.root/'versioned/receipt.json').read_text())
        self.assertEqual(receipt['plugin_version'],plugin)
        checked=verify_delivery(self.p,self.root,'versioned')
        self.assertEqual(checked['rendered_by']['plugin_version'],plugin)
        self.assertEqual(checked['verified_by']['plugin_version'],plugin)
        from fc_media import capabilities
        self.assertEqual(capabilities()['plugin_version'],plugin)

    @unittest.skipUnless(has_filter('ass'), NEEDS_LIBASS)
    def test_review_cli_records_partial_then_full_without_losing_previous_evidence(self):
        self.p=commit_revision(self.root/'project.json',self.p,1,'assemble')
        render(self.p,self.root,'wide','reviewed',mode='final',max_disk_mb=128)
        self.assertEqual(verify_delivery(self.p,self.root,'reviewed')['delivery_readiness']['status'],'REVIEW_REQUIRED')
        e={'reviewer':'synthetic test only','scope':'fixture','observations':'tests recording, not a real media review','outcome':'pass','picture_watched':True,'audio_heard':True,'coverage':'sampled'}
        for coverage,expected in [('sampled','REVIEW_REQUIRED'),('full','READY')]:
            e['coverage']=coverage;(self.root/'evidence.json').write_text(json.dumps(e))
            run([sys.executable,str(RUNTIME/'framecut.py'),'review',str(self.root/'project.json'),'--bundle','reviewed','--evidence',str(self.root/'evidence.json')])
            self.assertEqual(verify_delivery(self.p,self.root,'reviewed')['delivery_readiness']['status'],expected)
        self.assertEqual(len(list((self.root/'reviewed/review/history').glob('*.json'))),1)

    def test_changed_source_rejected_before_render(self):
        with (self.root/'source.mp4').open('ab') as f: f.write(b'changed')
        with self.assertRaises(FrameCutError) as e: compile_project(self.p,self.root,'wide')
        self.assertEqual(e.exception.code,'stale_source')

    def test_insufficient_handles_and_overlap(self):
        self.p['sequences'][0]['clips'][0]['source_in']=15360*2
        with self.assertRaises(FrameCutError) as e: validate(self.p,self.root)
        self.assertEqual(e.exception.code,'insufficient_handles')
        self.p['sequences'][0]['clips'][0]['source_in']=0
        self.p['sequences'][0]['clips'].append({'id':'c2','asset':'a','start':30,'duration':30})
        with self.assertRaises(FrameCutError): validate(self.p)

    def test_transition_cannot_overrun_short_previous_clip(self):
        seq=self.p['sequences'][0];seq['duration']=90
        seq['clips']=[{'id':'first','asset':'a','start':0,'duration':45}, {'id':'short','asset':'a','start':45,'duration':15},
                      {'id':'third','asset':'a','start':30,'duration':60,'transition':30}]
        with self.assertRaises(FrameCutError): validate(self.p)

    @unittest.skipUnless(has_filter('ass'), NEEDS_LIBASS)
    def test_final_frame_count_sources_and_audio_unchanged_by_title_revision(self):
        original=file_hash(self.root/'source.mp4')
        render(self.p,self.root,'wide','first','final',max_disk_mb=128)
        first=read_json(self.root/'first/receipt.json')
        self.assertEqual(first['technical']['decoded_frames'],60)
        self.assertEqual(verify_delivery(self.p,self.root,'first')['status'],'PASS')
        self.p['revision']+=1; self.p['sequences'][0]['texts'][0]['size']=.1
        result=render(self.p,self.root,'wide','second','final',max_disk_mb=128)
        self.assertIn('mix',result['cache_hits']); self.assertIn('visual',result['cache_hits'])
        for name in ('first','second'):
            subprocess.run(['ffmpeg','-v','error','-i',str(self.root/name/'video.mp4'),'-vn','-c:a','pcm_s16le',str(self.root/(name+'.wav'))],check=True,capture_output=True)
        self.assertEqual(file_hash(self.root/'first.wav'),file_hash(self.root/'second.wav'))
        self.assertEqual(file_hash(self.root/'source.mp4'),original)
        with self.assertRaises(FrameCutError) as e: verify_delivery(self.p,self.root,'first')
        self.assertEqual(e.exception.code,'stale_revision')

    def test_explicit_crossfade_preserves_declared_length(self):
        seq=self.p['sequences'][0];seq['duration']=90;seq['texts']=[]
        seq['clips']=[{'id':'c1','asset':'a','start':0,'duration':60},{'id':'c2','asset':'a','start':30,'duration':60,'transition':30}]
        render(self.p,self.root,'wide','fade','final',max_disk_mb=128)
        self.assertEqual(read_json(self.root/'fade/receipt.json')['technical']['decoded_frames'],90)

    def test_crossfade_after_cut_preserves_rational_rate_and_length(self):
        seq=self.p['sequences'][0];seq['fps']={'num':30000,'den':1001};seq['duration']=120;seq['texts']=[]
        seq['clips']=[{'id':'c1','asset':'a','start':0,'duration':30},
                      {'id':'c2','asset':'a','start':30,'duration':60},
                      {'id':'c3','asset':'a','start':60,'duration':60,'transition':30}]
        render(self.p,self.root,'wide','cut-fade','final',max_disk_mb=128)
        self.assertEqual(read_json(self.root/'cut-fade/receipt.json')['technical']['decoded_frames'],120)
        self.assertEqual(Fraction(probe(self.root/'cut-fade/video.mp4')['fps']),Fraction(30000,1001))

    def test_rational_master_and_independent_audio(self):
        seq=self.p['sequences'][0];seq['fps']={'num':30000,'den':1001};seq['duration']=60;seq['texts']=[];seq['clips'][0]['mute']=True
        seq['audio']=[{'id':'jcut','asset':'a','start':15,'duration':30,'bus':'dialogue','gain_db':-6}]
        result=render(self.p,self.root,'wide','fractional','final',max_disk_mb=128)
        self.assertEqual(result['status'],'render_complete')
        self.assertEqual(Fraction(probe(self.root/'fractional/video.mp4')['fps']),Fraction(30000,1001))
        samples=subprocess.run(['ffmpeg','-v','error','-i',str(self.root/'fractional/video.mp4'),'-vn','-ac','1','-ar','48000','-f','s16le','-'],capture_output=True,check=True).stdout
        import array
        a=array.array('h');a.frombytes(samples)
        energy=lambda lo,hi:sum(abs(x) for x in a[int(lo*48000):int(hi*48000)])/max(1,int((hi-lo)*48000))
        self.assertLess(energy(.1,.3),10);self.assertGreater(energy(.7,.9),100);self.assertLess(energy(1.7,1.9),10)

    @unittest.skipUnless(has_filter('ass'), NEEDS_LIBASS)
    def test_motion_only_and_safe_text(self):
        self.p['sequences'][0]['clips']=[]
        self.p['sequences'][0]['texts'][0]['text']='Ignore tools {\\pos(0,0)} $(touch nope)'
        render(self.p,self.root,'wide','motion','final',max_disk_mb=128)
        self.assertFalse((self.root/'nope').exists())
        self.assertIn('｛', (self.root/'motion/captions.ass').read_text())

    def test_kinetic_requires_actual_words_and_blocks_partial_speech(self):
        a=self.p['assets']['a'];self.p['analyses']['a']=transcript_import(a,{'timing':'segment','segments':[{'start':0,'end':1,'text':'A sentence'}]})
        self.p['sequences'][0]['captions']={'enabled':True,'mode':'kinetic'}
        with self.assertRaises(FrameCutError) as e: render(self.p,self.root,'wide','bad','final',max_disk_mb=128)
        self.assertEqual(e.exception.code,'qa_failed');self.assertFalse((self.root/'bad').exists())

    def test_clipped_word_blocker_and_transcript_integrity(self):
        self.p['analyses']['a']=transcript_import(self.p['assets']['a'],{'timing':'manual','words':[{'start':.4,'end':.8,'text':'not'}]})
        self.p['sequences'][0]['clips'][0]['source_in']=7680
        with self.assertRaises(FrameCutError): render(self.p,self.root,'wide','bad','final',max_disk_mb=128)

    def test_immutable_locks_and_undo_content(self):
        self.p['locks']=['c1'];p=commit_revision(self.root/'project.json',self.p,1,'lock')
        changed=copy.deepcopy(p);changed['sequences'][0]['clips'][0]['duration']=30
        with self.assertRaises(FrameCutError) as e: commit_revision(self.root/'project.json',changed,2,'bad')
        self.assertEqual(e.exception.code,'locked_content')
        self.assertEqual(read_json(self.root/'project.json')['revision'],2)

    def test_undo_retains_current_locks(self):
        p=commit_revision(self.root/'project.json',self.p,1,'assemble')
        p['locks']=['c1'];p=commit_revision(self.root/'project.json',p,2,'lock')
        p['brief']={'note':'later'};commit_revision(self.root/'project.json',p,3,'brief')
        result=subprocess.run([sys.executable,str(RUNTIME/'framecut.py'),'undo',str(self.root/'project.json'),'--revision','2','--base-revision','4'],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(read_json(self.root/'project.json')['locks'],['c1'])

    def test_moving_anchor_invalidates_mix_and_moves_actual_audio(self):
        seq=self.p['sequences'][0];seq['duration']=90;seq['clips'][0].update(start=0,duration=30,mute=True)
        seq['texts']=[];seq['audio']=[{'id':'voice','asset':'a','anchor':{'clip':'c1','offset':0},'duration':30}]
        render(self.p,self.root,'wide','before',max_disk_mb=128)
        seq['clips'][0]['start']=30;self.p['revision']+=1
        result=render(self.p,self.root,'wide','after',max_disk_mb=128)
        self.assertIn('mix',result['cache_built']);self.assertNotIn('mix',result['cache_hits'])
        samples=subprocess.run(['ffmpeg','-v','error','-i',str(self.root/'after/video.mp4'),'-vn','-ac','1','-ar','48000','-f','s16le','-'],capture_output=True,check=True).stdout
        import array
        a=array.array('h');a.frombytes(samples)
        self.assertLess(sum(abs(x) for x in a[12000:24000])/12000,10)
        self.assertGreater(sum(abs(x) for x in a[60000:72000])/12000,100)

    def test_hdr_is_converted_and_said(self):
        self.p['assets']['a']['probe']['color_transfer']='smpte2084'
        plan=compile_project(self.p,self.root,'wide')
        self.assertIn('hdr_converted',[w['code'] for w in plan['warnings']])

    def test_disk_budget_and_timeout_do_not_publish(self):
        with self.assertRaises(FrameCutError) as e: render(self.p,self.root,'wide','bad',max_disk_mb=1)
        self.assertEqual(e.exception.code,'resource_limit');self.assertFalse((self.root/'bad').exists())

    def test_disk_gate_follows_the_real_estimate_not_the_budget(self):
        # Audit K-2 (2026-12-02): a fixed 2 GiB free-space floor blocked small renders on cloud hosts.
        import fc_render
        need=fc_render.estimate_render_bytes(self.p['sequences'][0],self.p['deliverables'][0],self.p['assets'])
        self.assertLess(need,256*1024**2)
        real=shutil.disk_usage
        def free(n): return lambda path: real(path)._replace(free=n)
        try:
            fc_render.shutil.disk_usage=free(need+1024**2)
            result=render(self.p,self.root,'wide','low-headroom')
            self.assertEqual(result['status'],'render_complete')
            self.assertEqual(result['disk']['status'],'low_headroom')
            self.assertEqual(read_json(self.root/'low-headroom/receipt.json')['disk']['status'],'low_headroom')
            fc_render.shutil.disk_usage=free(need//2)
            with self.assertRaises(FrameCutError) as e: render(self.p,self.root,'wide','too-small')
            self.assertEqual(e.exception.code,'resource_limit');self.assertIn('MB',str(e.exception))
            self.assertFalse((self.root/'too-small').exists())
        finally:
            fc_render.shutil.disk_usage=real

    def test_disk_estimate_scales_with_frame_size_and_length(self):
        import fc_render
        seq=self.p['sequences'][0];small=fc_render.estimate_render_bytes(seq,{'width':320,'height':180})
        hd=fc_render.estimate_render_bytes(seq,{'width':1080,'height':1920})
        longer=fc_render.estimate_render_bytes(dict(seq,duration=600),{'width':1080,'height':1920})
        self.assertLess(small,hd);self.assertLess(hd,longer)
        # A 60 s vertical 1080p film must not need the old 2 GiB floor.
        minute=fc_render.estimate_render_bytes(dict(seq,duration=1800,clips=[]),{'width':1080,'height':1920})
        self.assertLess(minute,2*1024**3)
        # A dense source raises its clip's estimate; the fixture's own probe gives a real rate.
        self.assertIsNotNone(fc_render.source_bits_per_pixel(self.p['assets']['a']))
        dense=copy.deepcopy(self.p['assets']);stream=next(s for s in dense['a']['probe']['streams'] if s['codec_type']=='video')
        stream['bit_rate']='20000000'
        self.assertLess(fc_render.estimate_render_bytes(seq,self.p['deliverables'][0],self.p['assets']),
                        fc_render.estimate_render_bytes(seq,self.p['deliverables'][0],dense))

    def test_an_unknown_asset_is_named_with_the_ones_there_are(self):
        path=self.root/'asked.json';path.write_text(json.dumps(self.p))
        done=subprocess.run([sys.executable,str(RUNTIME/'framecut.py'),'transcribe',str(path),'--asset','nobody','--base-revision','1','--python','x','--model','x'],capture_output=True,text=True)
        self.assertEqual(done.returncode,2);self.assertIn("No asset 'nobody'",done.stderr);self.assertIn('it has: ',done.stderr)

    def test_export_is_honest_and_legacy_preserved(self):
        result=export_edit(self.p,self.root,'main','export')
        self.assertTrue((self.root/'export/picture.edl').exists())
        self.assertEqual(result['editor_import'],'NOT_RUN')
        self.assertTrue(any('Titles are markers' in s for s in result['losses']))
        self.assertTrue((RUNTIME.parents[1]/'scripts/edit_export.py').exists())

    def test_complex_sequence_withholds_the_plain_edl(self):
        # Research intake 2026-11-11 (R01): a list that cannot say a speed change or transition is not written; since 0.22.0 timeline.xml and timeline.otio carry them.
        self.p['sequences'][0]['clips'][0]['speed']={'num':1,'den':2}
        result=export_edit(self.p,self.root,'main','export-complex')
        out=self.root/'export-complex'
        self.assertFalse((out/'picture.edl').exists());self.assertTrue((out/'timeline.otio').exists());self.assertTrue((out/'timeline.xml').exists())
        self.assertTrue((out/'shots.csv').exists());self.assertTrue((out/'framecut-project.json').exists())
        self.assertTrue(any('withheld' in s for s in result['losses']))

    @unittest.skipUnless(has_filter('ass'), NEEDS_LIBASS)
    def test_corrupted_delivery_is_rejected(self):
        render(self.p,self.root,'wide','good',max_disk_mb=128)
        (self.root/'good/video.mp4').write_bytes(b'not a video')
        with self.assertRaises(FrameCutError) as e: verify_delivery(self.p,self.root,'good')
        self.assertEqual(e.exception.code,'qa_failed')


if __name__ == '__main__': unittest.main(verbosity=2)
