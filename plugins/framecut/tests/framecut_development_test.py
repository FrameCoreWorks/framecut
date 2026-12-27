"""Concat-inspired FrameCut capabilities: original contracts and decoded-media checks."""
import copy
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from fractions import Fraction
from pathlib import Path

RUNTIME=Path(__file__).resolve().parents[1]/'skills/framecut/assets/framecut'
sys.path.insert(0,str(RUNTIME))
from fc_core import FrameCutError, apply_operations, atomic_json, commit_revision, file_hash, fingerprint, read_json, validate, ratio, span_seconds
from fc_time import parameters, source_offset, timeline_offset, trim_time
from fc_edit import timeline_read, change_impact
from fc_effects import check_fixtures, picture
from fc_media import has_filter, ffmpeg, ingest
from fc_render import compile_project, render
from fc_board import panel_plan, preview_frame, storyboard
from framecut import project_init

NEEDS_LIBASS = 'burned captions/titles need FFmpeg with libass (the ass filter)'


def project():
    return {'schema_version':1,'id':'test','revision':1,'assets':{'a':{'path':'a.mp4','sha256':'a'*64,'kind':'video',
            'probe':{'time_base':'1/1000','clock':{'num':1,'den':1000},'start_pts':0,'duration':20,'has_audio':True}}},
            'analyses':{},'sequences':[{'id':'main','fps':{'num':30,'den':1},'duration':120,'clips':[
                {'id':'one','asset':'a','start':0,'duration':60,'source_in':0},
                {'id':'two','asset':'a','start':60,'duration':60,'source_in':2000}]}],
            'deliverables':[{'id':'wide','sequence':'main','width':160,'height':90}],'locks':[]}


class Contracts(unittest.TestCase):
    def test_varispeed_matches_without_numpy_at_fractional_keys_and_opposite_peaks(self):
        import io
        import struct
        from unittest.mock import patch
        import numpy as np
        from fc_audio import _retime

        class Stereo(io.BytesIO):
            writeframesraw = io.BytesIO.write

        fps = Fraction(30000, 1001)
        keys = [(0, 1, 2), (1, 1, 2), (41, 4, 1), (95, 1, 4), (103, 2, 3), (149, 1, 1)]
        event = {'id': 'ramp', 'duration': 149, 'speed_curve': [
            {'frame': f, 'speed': {'num': n, 'den': d}} for f, n, d in keys]}
        samples = round(149 * 48000 / fps)
        low, high = -2147483648, 2147483647
        raw = struct.pack('<iiiiii', low, high, high, low, 105, -513) * samples

        def sound():
            written = Stereo()
            _retime(io.BytesIO(raw), written, event, fps, samples, len(raw) // 8)
            return written.getvalue()

        with patch.dict(sys.modules, {'numpy': None}):
            scalar = sound()
        self.assertEqual(len(scalar), samples * 8)
        self.assertEqual(struct.unpack_from('<iiiiii', scalar), (low, high, 0, 0, high, low))
        with patch.object(np, 'arange', wraps=np.arange) as blocks:
            self.assertTrue(sound() == scalar)
        self.assertTrue(blocks.called)
        self.assertLessEqual(max(c.args[1] - c.args[0] for c in blocks.call_args_list), 4096)

    def test_long_storyboard_keeps_all_shots_including_the_end(self):
        clips = [{'id': f's{i}', 'start': 75*i, 'duration': 75} for i in range(180)]
        plan = {'sequence': {'clips': clips, 'duration': 75*len(clips)}, 'deliverable': {}}
        panels, coverage = panel_plan(plan)
        self.assertEqual(len(panels), 540)
        self.assertEqual(set(coverage), {c['id'] for c in clips})
        self.assertEqual([p['frame'] for p in panels], [t for c in clips for t in coverage[c['id']]['frames']])
        self.assertIn('ending', panels[-1]['reasons'])

    def test_storyboard_labels_only_the_captions_burned_into_this_delivery(self):
        p = project()
        seq, delivery = p['sequences'][0], p['deliverables'][0]
        seq['texts'] = [{'id': 'title', 'text': 'April', 'start': 10, 'duration': 20}]
        cue = [{'text': 'Wait', 'start': 15, 'end': 25}]
        plan = {'sequence': seq, 'deliverable': delivery, 'captions': {'groups': [cue]}}
        for enabled, burned in ((False, True), (True, False), (True, True)):
            seq['captions'] = {'enabled': enabled}
            delivery['captions'] = burned
            panels, _ = panel_plan(plan, [{'id': 'beat', 'frame': 17}])
            frames = [p['frame'] for p in panels if 'caption' in p['reasons']]
            self.assertEqual(frames, [15, 24] if enabled and burned else [])
            self.assertEqual(next(p['super'] for p in panels if p['frame'] == 17),
                             'April | Wait' if enabled and burned else 'April')

    def test_split_preserves_source_fraction_and_animation_clock(self):
        p=project();c=p['sequences'][0]['clips'][0]
        c['speed_curve']=[{'frame':0,'speed':{'num':1,'den':2}},{'frame':60,'speed':{'num':2,'den':1}}]
        c['keyframes']={'x':[{'frame':0,'value':-.2,'easing':'smooth'},{'frame':60,'value':.2}]}
        result,_=apply_operations(p,[{'op':'split_clip','sequence':'main','id':'one','value':{'frame':23,'right_id':'right'}}])
        left,right=result['sequences'][0]['clips'][:2]
        source,_=span_seconds(p['assets']['a'],right,Fraction(30))
        self.assertEqual(source,source_offset(c,23,Fraction(30)))
        for n in range(right['duration']):
            self.assertEqual(parameters(c,n+23),parameters(right,n))
            self.assertEqual(source+source_offset(right,n,Fraction(30)),source_offset(c,n+23,Fraction(30)))
        self.assertEqual(c['duration'],60)

    def test_ducking_uses_anchored_dialogue_even_if_subtitles_choose_another_clip(self):
        from fc_render import audio_events, dialogue_spans, speech_intervals
        p = project()
        seq = p['sequences'][0]
        for clip in seq['clips']:
            clip['mute'] = True
        seq['audio'] = [{'id': 'rec', 'asset': 'a', 'anchor': {'clip': 'one', 'offset': 15},
                         'duration': 90, 'source_in': 2000, 'bus': 'dialogue'}]
        events = audio_events(p, seq)
        analysis = p['analyses']['a'] = {'words': [{'id': 'w', 'text': 'Yes', 'start': 3, 'end': 3.2}]}
        for sources in ([], ['one'], ['rec']):
            seq['captions'] = {'sources': sources}
            start, end = dialogue_spans(p, seq, events)[0]
            self.assertAlmostEqual(start, 1.35)
            self.assertAlmostEqual(end, 2.1)
        seq['audio'][0]['source_in'] = 5000
        self.assertEqual(dialogue_spans(p, seq, events), [])  # timed, outside the spoken phrase
        analysis['words'][0].update(start=None, end=None)
        self.assertEqual(dialogue_spans(p, seq, events), [(.5, 3.5)])
        analysis.clear()
        self.assertEqual(dialogue_spans(p, seq, events), [(.5, 3.5)])
        seq['audio'][0]['bus'] = 'music'
        self.assertEqual(speech_intervals(p, seq), {})

    def test_inverse_curve_projects_real_words(self):
        from fc_captions import project_captions
        p=project();seq=p['sequences'][0];c=seq['clips'][0]
        c['speed_curve']=[{'frame':0,'speed':{'num':1,'den':1}},{'frame':60,'speed':{'num':2,'den':1}}]
        p['analyses']={'a':{'timing':'manual','words':[{'id':'w','start':1,'end':1.2,'text':'word'}]}}
        seq['clips']=[c]
        words=project_captions(p,seq)['words']
        expected=round(30*(-2+math.sqrt(8)))
        self.assertEqual(words[0]['start'],expected)
        for n in (0,12,30,59,60):
            self.assertAlmostEqual(float(timeline_offset(c,source_offset(c,n,Fraction(30)),Fraction(30))),n,places=10)

    def test_ripple_trim_moves_all_lanes_and_keeps_anchor(self):
        p=project();s=p['sequences'][0]
        s['texts']=[{'id':'later','start':70,'duration':15,'text':'later'}, {'id':'inside','anchor':{'clip':'one','offset':20},'duration':5,'text':'inside'}]
        out,_=apply_operations(p,[{'op':'trim_clip','sequence':'main','id':'one','value':{'in':10,'out':50,'ripple':True}}])
        s=out['sequences'][0]
        self.assertEqual((s['duration'],s['clips'][1]['start'],s['texts'][0]['start']),(100,40,50))
        self.assertEqual(s['texts'][1]['anchor']['offset'],10)

    def test_conflicting_ripple_is_atomic(self):
        p=project();p['sequences'][0]['texts']=[{'id':'cross','start':50,'duration':20,'text':'cross'}]
        before=fingerprint(p)
        with self.assertRaises(FrameCutError):
            apply_operations(p,[{'op':'remove_clip','sequence':'main','id':'one','value':{'ripple':True}}])
        self.assertEqual(before,fingerprint(p))

    def test_move_locked_clip_and_unknown_ids_fail(self):
        for id_,locks in [('one',['one']),('missing',[])]:
            p=project();p['locks']=locks
            with self.assertRaises(FrameCutError):
                apply_operations(p,[{'op':'move_clip','sequence':'main','id':id_,'value':{'start':65}}])

    def test_caption_sources_affect_every_format_of_just_that_sequence(self):
        before = project()
        before['sequences'].append({**before['sequences'][0], 'id': 'other'})
        wide = before['deliverables'][0]
        before['deliverables'] += [{**wide, 'id': 'tall', 'width': 90, 'height': 160},
                                   {**wide, 'id': 'unrelated', 'sequence': 'other'}]
        after, _ = apply_operations(before, [{'op': 'set_captions', 'sequence': 'main', 'value': {'sources': ['one']}}])
        impact = change_impact(before, after)
        self.assertEqual(impact['events'], [])
        self.assertEqual(impact['deliverables'], ['tall', 'wide'])
        self.assertEqual(impact['caption_sequences'], ['main'])
        self.assertEqual(change_impact(after, after)['deliverables'], [])
        self.assertEqual(change_impact(after, before)['deliverables'], ['tall', 'wide'])

    def test_remove_anchor_policy_and_caption_sources(self):
        p=project();s=p['sequences'][0];s['texts']=[{'id':'caption','anchor':{'clip':'one','offset':0},'duration':20,'text':'x'}]
        s['captions']={'sources':['one','two']}
        with self.assertRaises(FrameCutError):apply_operations(p,[{'op':'remove_clip','sequence':'main','id':'one','value':{}}])
        out,_=apply_operations(p,[{'op':'remove_clip','sequence':'main','id':'one','value':{'dependents':'remove','ripple':True}}])
        self.assertEqual(out['sequences'][0]['texts'],[])
        self.assertEqual(out['sequences'][0]['captions']['sources'],['two'])

    def test_freeze_inserts_hold_and_shifts_tail(self):
        p=project()
        p['deliverables'][0]['framing']={'one':{'keyframes':{'zoom':[{'frame':0,'value':1},{'frame':60,'value':2}]}}}
        out,_=apply_operations(p,[{'op':'freeze_frame','sequence':'main','id':'one','value':{'frame':30,'duration':15,'hold_id':'hold','right_id':'tail'}}])
        s=out['sequences'][0]
        self.assertEqual([c['start'] for c in s['clips']],[0,30,45,75])
        self.assertEqual(s['duration'],135)
        self.assertTrue(s['clips'][1]['freeze']);self.assertTrue(s['clips'][1]['mute'])
        self.assertEqual(source_offset(s['clips'][1],10,Fraction(30)),0)
        from fc_picture import effective_event
        held=effective_event(s['clips'][1],out['deliverables'][0])
        self.assertEqual(parameters(held,0)['zoom'],1.5)
        self.assertEqual(parameters(held,14)['zoom'],1.5)

    def test_curve_and_effect_validation(self):
        variants=[{'speed_curve':[{'frame':0,'speed':{'num':1,'den':1}},{'frame':60,'speed':{'num':0,'den':1}}]},
                  {'effects':[{'id':'missing','version':1}]}, {'keyframes':{'x':[{'frame':0,'value':9}]}},
                  {'keyframes':{'x':[{'frame':1,'value':0},{'frame':1,'value':.1}]}},
                  {'freeze':True,'speed_curve':[{'frame':0,'speed':{'num':1,'den':1}},{'frame':60,'speed':{'num':2,'den':1}}]}]
        for data in variants:
            p=project();p['sequences'][0]['clips'][0].update(data)
            with self.assertRaises(FrameCutError):validate(p)

    def test_framing_and_compact_timeline_are_scoped(self):
        p=project()
        out,_=apply_operations(p,[{'op':'set_framing','sequence':'main','value':{'deliverable':'wide','framing':{'one':{'crop':[.25,0,.5,1]}}}}])
        self.assertNotIn('framing',p['deliverables'][0])
        self.assertEqual(timeline_read(out)['sequences'][0]['lanes']['clips'][0]['id'],'one')
        out['deliverables'][0]['framing']['unknown']={}
        with self.assertRaises(FrameCutError):validate(out)

    def test_effects_change_pixels_and_preserve_alpha(self):
        from PIL import Image
        self.assertEqual(check_fixtures()['status'],'PASS')
        a=Image.new('RGBA',(8,8),(40,80,120,127))
        b=picture(a,[{'id':'brightness','version':1,'params':{'amount':2}}])
        self.assertEqual(b.getpixel((3,3)),(80,160,240,127))
        with self.assertRaises(FrameCutError):picture(a,[{'id':'brightness','version':9}])


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg unavailable')
class Media(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared=tempfile.TemporaryDirectory();cls.source=Path(cls.shared.name)/'source.mp4'
        ffmpeg(['-f','lavfi','-i','testsrc2=s=160x90:r=30:d=5','-f','lavfi','-i','sine=frequency=440:sample_rate=48000:duration=5',
                '-c:v','libx264','-pix_fmt','yuv420p','-c:a','aac',str(cls.source)])

    @classmethod
    def tearDownClass(cls):cls.shared.cleanup()

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        shutil.copy2(self.source,self.root/'source.mp4')
        self.p=project_init(self.root/'project.json','test')
        self.p['assets']['a']=ingest(self.root,'source.mp4','a')
        self.p['sequences']=[{'id':'main','fps':{'num':30,'den':1},'duration':45,'clips':[{'id':'clip','asset':'a','start':0,'duration':45,'source_in':0}]}]
        self.p['deliverables']=[{'id':'wide','sequence':'main','width':160,'height':90}]
        self.p['authorization']='Synthetic local regression render'

    def tearDown(self):self.tmp.cleanup()

    def test_crop_fade_and_unused_font_rebuild_only_the_affected_stages(self):
        def movie(name):
            result = render(self.p, self.root, 'wide', name)
            return set(result['cache_built']), set(result['cache_hits'])
        seq = self.p['sequences'][0]
        clip = seq['clips'][0]
        movie('original')
        clip['crop'] = [0, 0, .8, .8]
        built, hits = movie('cropped')
        self.assertIn('visual', built)
        self.assertIn('mix', hits)
        clip['fade'] = .1
        built, hits = movie('faded')
        self.assertIn('mix', built)
        self.assertIn('visual', hits)
        seq['captions'] = {'enabled': False, 'font': 'DejaVu Serif'}
        built, hits = movie('unused-font')
        self.assertEqual(built, set())
        self.assertTrue({'visual', 'mix'} <= hits)

    def test_ffmpeg_without_libass_renders_text_free_edits_and_names_the_gap(self):
        # Homebrew FFmpeg has no libass; only burned captions/titles need it (audit 2026-11-29).
        import fc_media, fc_render
        real_caps, real_filters = fc_render.capabilities, dict(fc_media._FILTERS)
        def no_libass():
            caps = real_caps(); caps['filters'] = dict(caps['filters'], ass=False); return caps
        fc_render.capabilities = no_libass
        fc_media._FILTERS['ass'] = False
        try:
            result = render(self.p, self.root, 'wide', 'plain')
            self.assertEqual(result['status'], 'render_complete')
            preview_frame(self.p, self.root, 'wide', 10, 'plain.png')
            self.assertTrue((self.root/'plain.png').is_file())
            self.p['sequences'][0]['texts'] = [{'id':'title','start':0,'duration':30,'text':'Title','position':'top'}]
            for attempt in (lambda: render(self.p, self.root, 'wide', 'titled'),
                            lambda: preview_frame(self.p, self.root, 'wide', 10, 'titled.png')):
                with self.assertRaises(FrameCutError) as e: attempt()
                self.assertEqual(e.exception.code, 'missing_capability')
                self.assertIn('libass', str(e.exception))
            self.assertFalse((self.root/'titled').exists())
        finally:
            fc_render.capabilities = real_caps
            fc_media._FILTERS.clear(); fc_media._FILTERS.update(real_filters)

    def test_bundle_cannot_answer_a_transcription_request(self):
        from fc_result import task_result
        request = {'contract': 'framecore-task-request/1', 'task_id': 't', 'origin': 'studio',
                   'requester': {'plugin': 'framecore-work-creative-studio'},
                   'provider': {'plugin': 'framecut', 'capability': 'framecut', 'operation': 'transcribe'}}
        with self.assertRaisesRegex(FrameCutError, 'render bundle only'):
            task_result(self.p, self.root, 'cut', request)

    def test_task_result_answers_the_request_with_hashed_outputs(self):
        schema = json.loads((Path(__file__).resolve().parents[1]/'contracts/framecore-task.schema.json').read_text())
        def problems(value, node, where='$'):
            if '$ref' in node: return problems(value, schema['$defs'][node['$ref'].split('/')[-1]], where)
            if 'anyOf' in node: return [] if any(not problems(value, n, where) for n in node['anyOf']) else [where]
            out = []
            kinds = node.get('type'); kinds = [kinds] if isinstance(kinds, str) else kinds
            names = {'object': dict, 'array': list, 'string': str, 'integer': int, 'number': (int, float), 'null': type(None), 'boolean': bool}
            if kinds and not any(isinstance(value, names[k]) and not (k in ('integer', 'number') and isinstance(value, bool)) for k in kinds):
                return [f'{where}: type']
            if 'const' in node and value != node['const']: out.append(f'{where}: const')
            if 'enum' in node and value not in node['enum']: out.append(f'{where}: enum')
            if isinstance(value, dict):
                out += [f'{where}.{k}: missing' for k in node.get('required', []) if k not in value]
                for k, sub in node.get('properties', {}).items():
                    if k in value: out += problems(value[k], sub, f'{where}.{k}')
            if isinstance(value, list) and 'items' in node:
                for i, item in enumerate(value): out += problems(item, node['items'], f'{where}[{i}]')
            return out
        self.p = commit_revision(self.root/'project.json', self.p, self.p['revision'], 'assemble')
        render(self.p, self.root, 'wide', 'cut', mode='final')
        source = self.root/'source.mp4'
        request = {'contract': 'framecore-task-request/1', 'task_id': 'edit-1', 'origin': 'studio',
                   'requester': {'plugin': 'framecore-work-creative-studio'},
                   'provider': {'plugin': 'framecut', 'capability': 'framecut', 'operation': 'render', 'command': None},
                   'inputs': [{'path': str(source), 'sha256': file_hash(source)}]}
        atomic_json(self.root/'request.json', request)
        cli = Path(__file__).resolve().parents[1]/'skills/framecut/assets/framecut/framecut.py'
        run = subprocess.run([sys.executable, '-B', str(cli), 'task-result', str(self.root/'project.json'), '--bundle', 'cut',
                              '--out', 'result.json', '--request', str(self.root/'request.json')], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        result = read_json(self.root/'result.json')
        self.assertEqual(problems(result, schema['$defs']['result']), [])
        self.assertEqual((result['task_id'], result['origin'], result['provider']['operation']), ('edit-1', 'studio', 'render'))
        self.assertEqual(result['provider']['version'], json.loads((Path(__file__).resolve().parents[1]/'plugin.json').read_text())['version'])
        # An unreviewed film is never "succeeded": the review is listed as not run.
        self.assertEqual(result['status'], 'partial')
        self.assertIn('visual_audio_review', [c['check'] for c in result['unexecuted_checks']])
        self.assertIn((str(source.resolve()), file_hash(source)), {(i['path'], i['sha256']) for i in result['inputs']})
        video = next(o for o in result['outputs'] if o['role'] == 'deliverable')
        self.assertEqual(video['sha256'], file_hash(self.root/'cut/video.mp4'))
        for o in result['outputs']: self.assertEqual(o['sha256'], file_hash(o['path']))

    def test_decoder_preserves_count_and_selected_pixels_on_supported_ffmpeg(self):
        from fc_picture import clip_frame, decode_command, transform
        from PIL import Image
        asset = self.p['assets']['a']
        for fps, extra in ((Fraction(30), {}), (Fraction(30000, 1001), {}), (Fraction(30), {'freeze': True}),
                           (Fraction(30), {'speed': {'num': 2, 'den': 1}})):
            with self.subTest(fps=str(fps), extra=extra):
                event = dict(self.p['sequences'][0]['clips'][0], duration=12, **extra)
                full = subprocess.run(decode_command(self.root, asset, event, fps), capture_output=True)
                self.assertEqual(full.returncode, 0, full.stderr.decode())
                size = 160 * 90 * 4
                self.assertEqual(len(full.stdout), 12 * size)
                selected = subprocess.run(decode_command(self.root, asset, event, fps, frame=7), capture_output=True)
                self.assertEqual(selected.returncode, 0, selected.stderr.decode())
                self.assertEqual(selected.stdout, full.stdout[7 * size:8 * size])
                if extra.get('freeze'):
                    self.assertEqual(full.stdout[:size], selected.stdout)
                else:
                    self.assertNotEqual(full.stdout[:size], selected.stdout)
                path = self.root / 'selected.png'
                if path.exists(): path.unlink()
                still = subprocess.run(decode_command(self.root, asset, event, fps, frame=7, output=path), capture_output=True)
                self.assertEqual(still.returncode, 0, still.stderr.decode())
                with Image.open(path) as image:
                    self.assertEqual(image.convert('RGBA').tobytes(), selected.stdout)
                    expected = transform(image, event, self.p['deliverables'][0], 7)
                actual = clip_frame(self.root, asset, event, self.p['deliverables'][0], fps, 7, 30)
                self.assertEqual(actual.tobytes(), expected.tobytes())

    @unittest.skipUnless(has_filter('ass'), NEEDS_LIBASS)
    def test_titled_still_matches_the_lossless_png_handoff(self):
        from fc_board import composed_frame
        from fc_captions import ass_filter
        from PIL import Image
        self.p['sequences'][0]['texts'] = [{'id': 'title', 'text': 'Czytam', 'start': 10, 'duration': 24}]
        plan = compile_project(self.p, self.root, 'wide')
        bare = composed_frame(self.p, self.root, {**plan, 'ass': ''}, 15)
        bare.save(self.root / 'bare.png')
        (self.root / 'captions.ass').write_text(plan['ass'], encoding='utf-8')
        ffmpeg(['-i', 'bare.png', '-vf', f'settb=AVTB,setpts=0.5/TB,{ass_filter(self.root)},format=rgb24',
                '-frames:v', '1', '-threads', '1', 'control.png'], cwd=self.root)
        with Image.open(self.root / 'control.png') as control:
            self.assertNotEqual(bare.tobytes(), control.tobytes())
            self.assertEqual(composed_frame(self.p, self.root, plan, 15).tobytes(), control.tobytes())

    def test_keyframes_variant_effect_preview_matches_decoded_video(self):
        from PIL import Image,ImageChops,ImageStat
        c=self.p['sequences'][0]['clips'][0]
        c['keyframes']={'rotation':[{'frame':0,'value':0},{'frame':44,'value':12}], 'opacity':[{'frame':0,'value':.6},{'frame':44,'value':1}]}
        c['effects']=[{'id':'brightness','version':1,'params':{'amount':1.1}}]
        self.p['deliverables'][0]['framing']={'clip':{'keyframes':{'zoom':[{'frame':0,'value':1},{'frame':44,'value':1.4}]}}}
        render(self.p,self.root,'wide','movie')
        preview_frame(self.p,self.root,'wide',20,'still.png')
        ffmpeg(['-i',str(self.root/'movie/video.mp4'),'-vf',"select='eq(n,20)'",'-frames:v','1',str(self.root/'decoded.png')])
        with Image.open(self.root/'still.png') as a,Image.open(self.root/'decoded.png') as b:
            # H.264 4:2:0 loses high-frequency chroma: compare luma and half-resolution colour separately.
            luma=ImageStat.Stat(ImageChops.difference(a.convert('L'),b.convert('L'))).mean[0]
            colour=sum(ImageStat.Stat(ImageChops.difference(a.convert('RGB').resize((80,45)),b.convert('RGB').resize((80,45)))).mean)/3
        self.assertLess(luma,5)
        self.assertLess(colour,6)

    @unittest.skipUnless(has_filter('ass'), NEEDS_LIBASS)
    def test_transition_alpha_overlay_and_keyed_text_match_still(self):
        from PIL import Image, ImageChops, ImageStat
        Image.new('RGBA',(40,30),(230,60,20,128)).save(self.root/'overlay.png')
        self.p['assets']['overlay']=ingest(self.root,'overlay.png','overlay')
        s=self.p['sequences'][0]
        s['clips']=[{'id':'clip','asset':'a','start':0,'duration':30,'source_in':0},
                    {'id':'next','asset':'a','start':15,'duration':30,'source_in':15360,'transition':15}]
        s['overlays']=[{'id':'badge','asset':'overlay','start':10,'duration':25,'rect':[.2,.2,.5,.5],'alpha':'straight'}]
        s['texts']=[{'id':'title','start':10,'duration':25,'text':'TEST','keyframes':{'x':[{'frame':0,'value':-.1},{'frame':24,'value':.1}]}}]
        render(self.p,self.root,'wide','composite')
        preview_frame(self.p,self.root,'wide',22,'still.png')
        ffmpeg(['-i',str(self.root/'composite/video.mp4'),'-vf',"select='eq(n,22)'",'-frames:v','1',str(self.root/'decoded.png')])
        with Image.open(self.root/'still.png') as a,Image.open(self.root/'decoded.png') as b:
            luma=ImageStat.Stat(ImageChops.difference(a.convert('L'),b.convert('L'))).mean[0]
            colour=sum(ImageStat.Stat(ImageChops.difference(a.convert('RGB').resize((80,45)),b.convert('RGB').resize((80,45)))).mean)/3
        self.assertLess(luma,5)
        self.assertLess(colour,6)

    def test_a_late_ramp_seeks_only_in_known_pcm_and_preserves_every_sample(self):
        from unittest.mock import patch
        from fc_audio import audio_input, varispeed
        from fc_render import Cache
        ffmpeg(['-f', 'lavfi', '-i', 'anoisesrc=sample_rate=44100:seed=44:duration=12',
                '-c:a', 'pcm_s16le', str(self.root/'live.wav')])
        asset = ingest(self.root, 'live.wav', 'live')
        event = {'id': 'tail', 'source_in': 373831, 'duration': 60,
                 'speed_curve': [{'frame': 0, 'speed': {'num': 1, 'den': 2}},
                                 {'frame': 60, 'speed': {'num': 2, 'den': 1}}]}

        def hear(name):
            cache = Cache(self.root, name, {}, 60)
            with patch('fc_media.ffmpeg', wraps=ffmpeg) as read:
                path = varispeed(self.root, asset, event, Fraction(30000, 1001), cache)
            return file_hash(path), '-ss' in read.call_args.args[0]

        with patch('fc_picture.SEEK_AFTER', 100):
            reference, sought = hear('whole')
        self.assertFalse(sought)
        self.assertEqual(hear('excerpt'), (reference, True))
        for other in (self.p['assets']['a'], {**asset, 'voice': {'path': 'live.wav'}},
                      {**asset, 'probe': {**asset['probe'], 'streams': []}}):
            opened, _, _ = audio_input(self.root, other, 8, 1, 48000, seek_pcm_only=True)
            self.assertNotIn('-ss', opened)

    @unittest.skipUnless(has_filter('ass'), NEEDS_LIBASS)
    def test_speed_ramp_renders_audio_and_maps_captions(self):
        c=self.p['sequences'][0]['clips'][0]
        c['speed_curve']=[{'frame':0,'speed':{'num':1,'den':2}},{'frame':45,'speed':{'num':2,'den':1}}]
        self.p['analyses']['a']={'source_hash':self.p['assets']['a']['sha256'],'timing':'manual','words':[{'id':'w','start':.2,'end':.4,'text':'test'}]}
        self.p['sequences'][0]['captions']={'enabled':True,'mode':'kinetic'}
        result=render(self.p,self.root,'wide','ramp',mode='final')
        receipt=read_json(self.root/'ramp/receipt.json')
        self.assertEqual(receipt['technical']['decoded_frames'],45)
        self.assertIn('varispeed',result['cache_built'])
        self.assertNotEqual(receipt['technical']['loudness']['input_i'],'-inf')
        self.assertIsNotNone(read_json(self.root/'ramp/source-map.json')[0]['speed_curve'])

    def test_freeze_decoded_frames_are_held(self):
        from PIL import Image,ImageChops,ImageStat
        self.p,_=apply_operations(self.p,[{'op':'freeze_frame','sequence':'main','id':'clip','value':{'frame':15,'duration':12,'hold_id':'hold','right_id':'tail'}}])
        render(self.p,self.root,'wide','frozen')
        for n in (16,25):ffmpeg(['-i',str(self.root/'frozen/video.mp4'),'-vf',f"select='eq(n,{n})'",'-frames:v','1',str(self.root/f'{n}.png')])
        with Image.open(self.root/'16.png') as a,Image.open(self.root/'25.png') as b:
            self.assertLess(sum(ImageStat.Stat(ImageChops.difference(a,b)).mean)/3,1)

    @unittest.skipUnless(has_filter('ass'), NEEDS_LIBASS)
    def test_storyboard_covers_end_all_events_and_authored_moments(self):
        self.p['sequences'][0]['texts']=[{'id':'title','start':6,'duration':12,'text':'Exact copy','animation':'none'}]
        result=storyboard(self.p,self.root,'wide','board',[{'id':'beat','frame':11,'action':'Authored moment'}])
        receipt=read_json(self.root/'board/receipt.json')
        self.assertEqual(receipt['status'],'awaiting_user_review')
        self.assertFalse(receipt['full_video_rendered'])
        self.assertIn('title',receipt['coverage'])
        self.assertEqual(receipt['panels'][-1]['frame'],44)
        self.assertTrue(any(p['id']=='beat' for p in receipt['panels']))
        self.assertTrue(any(x.endswith('.pdf') for x in result['sheets']))
        self.assertEqual(list((self.root/'board').rglob('*.mp4')),[])

    def test_large_storyboard_has_numbered_parts_and_one_complete_receipt(self):
        from unittest.mock import patch
        with patch('fc_board.SINGLE_BOARD', 4), patch('fc_board.PART_PANELS', 3):
            result = storyboard(self.p, self.root, 'wide', 'out/book', [{'id': 'a', 'frame': 5}, {'id': 'b', 'frame': 24}])
        folder = self.root/'out/book'
        receipt = read_json(folder/'receipt.json')
        parts = [read_json(folder/f'board-{i:03d}.json') for i in [1, 2]]
        self.assertEqual([len(b['panels']) for b in parts], [3, 2])
        self.assertIn('Part 2 of 2', parts[1]['subtitle'])
        self.assertEqual([p for b in parts for p in b['panels']], receipt['panels'])
        self.assertEqual(receipt['panels'], read_json(folder/'board.json')['panels'])
        self.assertEqual(result['sheets'], [f'out/book/sheets/board-{i:03d}{suffix}' for i in [1, 2] for suffix in ('-p1.png', '.pdf')])
        for sheet in result['sheets']:
            self.assertEqual(file_hash(self.root/sheet), receipt['files'][str((self.root/sheet).relative_to(folder))])

    def test_a_held_source_decodes_once_but_each_panel_has_its_own_zoom(self):
        from unittest.mock import patch
        from PIL import Image
        from fc_board import composed_frame
        from fc_media import run
        clip = self.p['sequences'][0]['clips'][0]
        clip.update(freeze=True, keyframes={'zoom': [{'frame': 0, 'value': 1}, {'frame': 44, 'value': 1.3}]})
        with patch('fc_media.run', wraps=run) as calls:
            storyboard(self.p, self.root, 'wide', 'zoom')
            self.assertEqual(sum('rawvideo' in call.args[0] for call in calls.call_args_list), 1)
        panels = read_json(self.root/'zoom/board.json')['panels']
        self.assertEqual(len({p['sha256'] for p in panels}), 3)
        plan = compile_project(self.p, self.root, 'wide')
        for panel in panels:
            with Image.open(self.root/'zoom'/panel['image']) as picture:
                self.assertEqual(picture.tobytes(), composed_frame(self.p, self.root, plan, panel['frame']).tobytes())
        # A different source time needs a different picture even when all other settings match.
        cache = {}
        a = composed_frame(self.p, self.root, plan, 0, still_cache=cache)
        plan['sequence']['clips'][0]['source_in'] = self.p['assets']['a']['probe']['clock']['den']
        b = composed_frame(self.p, self.root, plan, 0, still_cache=cache)
        self.assertNotEqual(a.tobytes(), b.tobytes())
        self.assertEqual(len(cache), 1)

    def test_board_revision_reuses_only_unchanged_pictures_and_rebuilds_notes(self):
        from unittest.mock import patch
        from fc_board import composed_frame
        seq = self.p['sequences'][0]
        seq['clips'][0]['duration'] = 25
        seq['clips'].append({'id': 'other', 'asset': 'a', 'start': 25, 'duration': 20, 'source_in': 24000})
        storyboard(self.p, self.root, 'wide', 'old', [{'id': 'beat', 'frame': 8, 'action': 'Can she see it?'}])
        self.p['revision'] += 1
        self.p['deliverables'][0]['framing'] = {'other': {'crop': [.25, .25, .5, .5]}}
        notes = [{'id': 'beat', 'frame': 8, 'action': 'She sees it.'}]
        with patch('fc_board.composed_frame', wraps=composed_frame) as draw:
            changed = storyboard(self.p, self.root, 'wide', 'new', notes, reuse='old')
            self.assertEqual(changed['reused_panels'], 4)
            self.assertEqual([call.args[3] for call in draw.call_args_list], [25, 34, 44])
        storyboard(self.p, self.root, 'wide', 'fresh', notes)
        for name in ['board.json', 'sheets/board-p1.png']:
            self.assertEqual((self.root/'new'/name).read_bytes(), (self.root/'fresh'/name).read_bytes())
        self.assertIn('She sees it.', (self.root/'new/board.json').read_text())
        self.assertIn('Can she see it?', (self.root/'old/board.json').read_text())
        self.assertFalse(os.path.samefile(self.root/'new/frames/beat.png', self.root/'old/frames/beat.png'))

    def test_reused_board_does_not_trust_damaged_files_or_aliases(self):
        storyboard(self.p, self.root, 'wide', 'old')
        receipt = read_json(self.root/'old/receipt.json')
        paths = [self.root/'old'/p['image'] for p in receipt['panels']]
        paths[0].write_bytes(b'damaged')
        paths[1].unlink()
        changed = storyboard(self.p, self.root, 'wide', 'new', reuse='old')
        self.assertEqual(changed['reused_panels'], 1)
        self.assertEqual(read_json(self.root/'new/receipt.json')['panels'], receipt['panels'])
        self.assertEqual(paths[0].read_bytes(), b'damaged')
        paths[1].symlink_to(self.root/'new'/receipt['panels'][1]['image'])
        with self.assertRaisesRegex(FrameCutError, 'escapes'):
            storyboard(self.p, self.root, 'wide', 'attempt', reuse='old')
        paths[1].unlink()
        paths[1].symlink_to(paths[2])
        with self.assertRaisesRegex(FrameCutError, 'Symlink'):
            storyboard(self.p, self.root, 'wide', 'attempt', reuse='old')
        self.assertFalse((self.root/'attempt').exists())
        (self.root/'source.mp4').write_bytes(b'replaced')
        with self.assertRaises(FrameCutError) as error:
            storyboard(self.p, self.root, 'wide', 'attempt', reuse='new')
        self.assertEqual(error.exception.code, 'stale_source')

    @unittest.skipUnless(has_filter('ass'), NEEDS_LIBASS)
    def test_board_keys_cover_layers_fonts_clocks_and_tools(self):
        from unittest.mock import patch
        from fc_board import picture_keys
        seq = self.p['sequences'][0]
        seq.update(captions={'enabled': False, 'font': 'Inter'}, texts=[{'id': 'title', 'start': 1, 'duration': 20, 'text': 'Early'}])
        seq['overlays'] = [{'id': 'ov', 'asset': 'a', 'start': 0, 'duration': 5, 'rect': [.1, .1, .4, .4], 'source_in': 0}]
        plan = compile_project(self.p, self.root, 'wide')

        def keys_for(q):
            return picture_keys(self.p, q, [{'frame': 3}, {'frame': 27}])

        with patch('fc_media.analysis_tools', return_value='first'):
            old = keys_for(plan)
            self.assertEqual(set(old), {3, 27})
            changed = copy.deepcopy(plan)
            changed['sequence']['overlays'][0]['rect'][0] = .3
            new = keys_for(changed)
            self.assertNotEqual(old[3], new[3])
            self.assertEqual(old[27], new[27])
            changed['sequence']['captions']['font'] = 'External'
            self.assertEqual(keys_for(changed), {})
            changed['sequence']['captions']['font'] = 'Inter'
            changed['sequence']['texts'][0]['text'] = '漢字'
            self.assertEqual(keys_for(changed), {})
            for change in (dict(ass=plan['ass'].replace('Early', 'Late')), dict(sequence={**plan['sequence'], 'fps': {'num': 25, 'den': 1}})):
                self.assertNotEqual(keys_for({**plan, **change}), old)
            self.p['assets']['a']['sha256'] = 'b'*64
            self.assertNotEqual(keys_for(plan), old)
            self.p['assets']['a']['sha256'] = file_hash(self.root/'source.mp4')
        with patch('fc_media.analysis_tools', return_value='other'):
            self.assertNotEqual(keys_for(plan), old)

    def test_job_cancel_resume_and_completed_state_survive_processes(self):
        from fc_jobs import start,cancel,status,resume
        self.p=commit_revision(self.root/'project.json',self.p,1,'fixture')
        job=start(self.root/'project.json',{'kind':'render','deliverable':'wide','out':'job-output','mode':'preview'})
        cancel(self.root,'test',job['id'])
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            state=status(self.root,'test',job['id'])
            if state['status'] not in ('queued','running'):break
            time.sleep(.1)
        self.assertEqual(state['status'],'cancelled',state)
        self.assertFalse((self.root/'job-output').exists())
        resumed=resume(self.root/'project.json',job['id'])
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            state=status(self.root,'test',resumed['id'])
            if state['status'] not in ('queued','running'):break
            time.sleep(.1)
        self.assertEqual(state['status'],'completed',state)
        self.assertEqual(state['resumes'],job['id'])
        self.assertTrue((self.root/'job-output/receipt.json').exists())

    def test_split_ramp_preserves_decoded_picture(self):
        from PIL import Image, ImageChops, ImageStat
        c=self.p['sequences'][0]['clips'][0]
        c['speed_curve']=[{'frame':0,'speed':{'num':1,'den':2}},{'frame':45,'speed':{'num':2,'den':1}}]
        c['mute']=True
        original=copy.deepcopy(self.p)
        split_project,_=apply_operations(self.p,[{'op':'split_clip','sequence':'main','id':'clip','value':{'frame':23,'right_id':'tail'}}])
        preview_frame(original,self.root,'wide',23,'before.png')
        preview_frame(split_project,self.root,'wide',23,'after.png')
        with Image.open(self.root/'before.png') as a,Image.open(self.root/'after.png') as b:
            self.assertLess(sum(ImageStat.Stat(ImageChops.difference(a,b)).mean)/3,1)

    def test_audio_effects_and_gain_envelope_reach_actual_mix(self):
        self.p['sequences'][0]['clips'][0]['mute']=True
        self.p['sequences'][0]['audio']=[{'id':'voice','asset':'a','start':0,'duration':45,
            'effects':[{'id':'highpass','version':1,'params':{'amount':100}}],
            'keyframes':{'gain_db':[{'frame':0,'value':-60},{'frame':44,'value':0}]}}]
        render(self.p,self.root,'wide','gain')
        import array
        ffmpeg(['-i',str(self.root/'gain/video.mp4'),'-vn','-ac','1','-ar','48000','-f','s16le',str(self.root/'audio.pcm')])
        samples=array.array('h',(self.root/'audio.pcm').read_bytes())
        rms=lambda values:math.sqrt(sum(v*v for v in values)/len(values))
        self.assertGreater(rms(samples[-10000:]),rms(samples[:10000])*10)

    def test_loudness_target_records_loudnorm_mode(self):
        from fc_render import loudnorm_mode
        self.assertEqual(loudnorm_mode('x\n{\n "input_i" : "-20",\n "normalization_type" : "dynamic"\n}\n'),'dynamic')
        self.assertIsNone(loudnorm_mode('no json'))
        self.p['deliverables'][0]['lufs']=-14
        render(self.p,self.root,'wide','loud')
        receipt=read_json(self.root/'loud/receipt.json')
        mode=receipt['technical']['loudnorm_mode']
        self.assertIn(mode,('linear','limited','dynamic'))
        self.assertEqual(mode=='dynamic','loudness_dynamic' in {w['code'] for w in receipt['warnings']})

    def test_master_keeps_quiet_music_below_peaky_speech(self):
        from fc_render import master,measure_loudness
        # Voice, ten seconds of quiet music alone, voice again; the voice's peaks leave no room for the gain.
        source,out,piece=(self.root/n for n in ('mix.wav','mastered.wav','piece.wav'))
        ffmpeg(['-f','lavfi','-i','sine=200:r=48000:d=30','-af',
            "volume='if(between(t,10,20),0.2,if(lt(mod(t,1),0.004),4,0.8))':eval=frame,pan=stereo|c0=c0|c1=c0",'-c:a','pcm_s24le',str(source)])
        info=master(source,out,-14,30*48000,60)
        self.assertEqual(info['normalization_type'],'limited',info)
        whole=measure_loudness(out,60)
        self.assertAlmostEqual(float(whole['input_i']),-14,delta=1)
        self.assertLessEqual(float(whole['input_tp']),-1)
        def step(path):
            levels=[]
            for start in (1,12):
                ffmpeg(['-y','-ss',str(start),'-t','6','-i',str(path),str(piece)]);levels.append(float(measure_loudness(piece,60)['input_i']))
            return levels[0]-levels[1]
        self.assertAlmostEqual(step(out),step(source),delta=1.5)

    def test_interrupted_job_recovery_is_guarded_by_snapshot(self):
        from fc_jobs import start,status,resume,folder
        self.p=commit_revision(self.root/'project.json',self.p,1,'fixture')
        job='job-dead';directory=folder(self.root,'test',job);directory.mkdir(parents=True)
        state={'id':job,'status':'running','pid':2147483647,'process_token':'absent','host':__import__('socket').gethostname(),
               'project_hash':fingerprint(self.p),'request':{'kind':'render','deliverable':'wide','out':'resumed'}}
        atomic_json(directory/'state.json',state)
        self.assertEqual(status(self.root,'test',job)['status'],'interrupted')
        changed=copy.deepcopy(self.p);changed['brief']={'changed':True}
        commit_revision(self.root/'project.json',changed,2,'change')
        with self.assertRaises(FrameCutError):resume(self.root/'project.json',job)

    def test_dry_run_does_not_create_revision(self):
        self.p=commit_revision(self.root/'project.json',self.p,1,'fixture')
        atomic_json(self.root/'ops.json',[{'op':'split_clip','sequence':'main','id':'clip','value':{'frame':15,'right_id':'tail'}}])
        before=(self.root/'project.json').read_bytes()
        result=subprocess.run([sys.executable,str(RUNTIME/'framecut.py'),'apply',str(self.root/'project.json'),'--base-revision','2','--reason','fixture','--ops',str(self.root/'ops.json'),'--dry-run'],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)['status'],'dry_run')
        self.assertEqual((self.root/'project.json').read_bytes(),before)

if __name__=='__main__':unittest.main(verbosity=2)
