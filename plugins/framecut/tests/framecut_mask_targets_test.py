"""Mask edits must preserve other targets in the project and in the finished pictures."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from framecut_mask_test import Image, detail, noise
from fc_core import FrameCutError, apply_operations, fingerprint, validate
from fc_edit import timeline_read
from fc_mask import plan_mask
from fc_media import ingest
from fc_picture import clip_frame
from fc_render import compile_project, delivery_readiness, render, render_preflight
from framecut import project_init

LEFT, RIGHT = [.15, .35, .175, .3], [.675, .35, .175, .3]
NUDGE = [.17, .35, .175, .3]
RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'


def select(plan, action='retry'):
    return dict(action=action, target_id=plan['target_id'], target_revision=plan['target_revision'])


def effects(project):
    return project['sequences'][0]['clips'][0]['effects']


class Targets(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / 'project.json'
        self.base = project_init(self.path, 'film')
        noise(320, 180, 7, 3).save(self.root / 'still.png')
        self.base['assets']['cam'] = ingest(self.root, 'still.png', 'cam')
        self.clip = {'id': 'a', 'asset': 'cam', 'start': 0, 'duration': 18}
        self.seq = {'id': 'main', 'fps': {'num': 30, 'den': 1}, 'duration': 18, 'clips': [self.clip]}
        self.base.update(sequences=[self.seq], authorization={'final': 'synthetic test'},
                         deliverables=[{'id': 'wide', 'sequence': 'main', 'width': 320, 'height': 180}])

    def plan(self, project, on=LEFT, effect='blur', clip='a', follow=False, **options):
        return plan_mask(project, 'main', clip, self.root, self.root / 'masks', on, effect, shape='box', follow=follow, **options)

    def change(self, project, *args, **options):
        plan = self.plan(project, *args, **options)
        return apply_operations(project, json.loads(json.dumps(plan['operations'])))[0], plan

    def test_distant_add_retry_and_replace_in_place(self):
        for name in ('blur', 'pixelate'):
            with self.subTest(name=name):
                a, first = self.change(self.base, LEFT, name)
                ab, second = self.change(a, RIGHT, name)
                self.assertEqual(second['action'], 'add')
                self.assertNotEqual(first['target_id'], second['target_id'])
                with self.assertRaisesRegex(FrameCutError, 'timeline-read'):
                    self.plan(ab, LEFT, name)
                again, retry = self.change(ab, NUDGE, name, **select(first))
                self.assertEqual(first['target_id'], retry['target_id'])
                self.assertNotEqual(first['target_revision'], retry['target_revision'])
                self.assertEqual(effects(again)[1:], [second['effect']])
                self.assertEqual(effects(again)[0]['mask']['retained'], [first['effect']['mask']['rect']])
                corrected, moved = self.change(again, RIGHT, name, **select(retry, 'replace'))
                self.assertEqual(moved['target_id'], first['target_id'])
                self.assertEqual(effects(corrected), [moved['effect'], second['effect']])
                self.assertNotIn('retained', moved['effect']['mask'])
                with self.assertRaisesRegex(FrameCutError, 'Mask changed'):
                    self.plan(corrected, LEFT, name, **select(first, 'replace'))

    def test_implicit_retry_keeps_the_old_edge_in_pixels(self):
        a, one = self.change(self.base, feather=0)
        b, two = self.change(a, NUDGE, feather=0)
        self.assertEqual((two['action'], two['target_id']), ('retry', one['target_id']))
        def left_edge(p):
            image = clip_frame(self.root, p['assets']['cam'], p['sequences'][0]['clips'][0], p['deliverables'][0], 30, 0, 60)
            return image.crop((48, 66, 52, 114)).convert('RGB').tobytes()
        self.assertNotEqual(left_edge(self.base), left_edge(a))
        self.assertEqual(left_edge(a), left_edge(b))
        with self.assertRaises(FrameCutError):
            self.plan(b, RIGHT, **select(two))
        with self.assertRaises(FrameCutError):
            self.plan(b, LEFT, params={'amount': 1}, **select(two))

    def test_identical_targets_at_capacity_and_disabled_siblings(self):
        self.clip['effects'] = [{'id': 'contrast', 'version': 1}] * 12
        a, first = self.change(self.base)
        effects(a).append(dict(first['effect'], enabled=False, mask=dict(first['effect']['mask'], target_id='off')))
        b, _ = self.change(a, outside=True)
        c, other = self.change(b, action='add')
        self.assertNotEqual(first['target_id'], other['target_id'])
        self.assertEqual(len(effects(c)), 16)
        with self.assertRaisesRegex(FrameCutError, '16'):
            self.plan(c, RIGHT, action='add')
        after, _ = self.change(c, NUDGE, **select(first))
        self.assertEqual(len(effects(after)), 16)
        self.assertEqual(effects(after)[13:], effects(c)[13:])
        with self.assertRaises(FrameCutError):
            self.plan(c, RIGHT, outside=True, **select(first, 'replace'))
        with self.assertRaises(FrameCutError):
            self.plan(c, RIGHT, 'pixelate', **select(first, 'replace'))

    def test_stale_operation_cannot_be_rebased_or_batched(self):
        a, first = self.change(self.base)
        queued = self.plan(a, NUDGE, **select(first))['operations']
        b, _ = self.change(a, RIGHT)
        for p in (b, dict(a, revision=2), dict(a, id='different')):
            before = fingerprint(p)
            with self.assertRaises(FrameCutError) as failure:
                apply_operations(p, queued)
            self.assertEqual(failure.exception.code, 'stale_revision')
            self.assertEqual(before, fingerprint(p))
        with self.assertRaises(FrameCutError):
            apply_operations(a, queued * 2)
        with self.assertRaisesRegex(FrameCutError, 'Protected clip'):
            self.plan(dict(a, locks=['a']), LEFT, **select(first))
        effects(a)[0]['params']['amount'] = 11
        with self.assertRaisesRegex(FrameCutError, 'Mask changed'):
            self.plan(a, LEFT, **select(first))

    def test_legacy_duplicates_and_stale_whole_list_writes(self):
        old = {'id': 'blur', 'version': 1, 'mask': {'shape': 'box', 'rect': LEFT}, 'params': {'amount': 8}}
        self.clip['effects'] = [old, copy.deepcopy(old)]
        row = timeline_read(self.base)['sequences'][0]['lanes']['clips'][0]
        a, b = row['mask_targets']
        self.assertNotEqual(a['target_id'], b['target_id'])
        changed, updated = self.change(self.base, RIGHT, **select(b, 'replace'))
        self.assertEqual(effects(changed), [old, updated['effect']])
        for op, value in [('set_effects', [old]), ('replace_clip', self.clip), ('set_sequence', self.seq)]:
            with self.assertRaisesRegex(FrameCutError, 'hiding mask'):
                apply_operations(changed, [{'op': op, 'sequence': 'main', 'id': 'a', 'value': value}])
        with self.assertRaises(FrameCutError):
            self.plan(changed, RIGHT, **select(a, 'replace'))
        # Adding an unrelated grade through set_effects is still supported.
        apply_operations(changed, [{'op': 'set_effects', 'sequence': 'main', 'id': 'a',
                                    'value': [*effects(changed), {'id': 'grade', 'version': 1}]}])

    def test_overlay_and_split_scope(self):
        self.seq['overlays'] = [dict(self.clip, id='pip', rect=[0, 0, .5, .5])]
        a, first = self.change(self.base)
        b, _ = self.change(a, RIGHT, clip='pip')
        with self.assertRaises(FrameCutError):
            self.plan(b, RIGHT, clip='pip', **select(first, 'replace'))
        with self.assertRaises(FrameCutError):
            apply_operations(b, [{'op': 'set_overlays', 'sequence': 'main', 'value': self.seq['overlays']}])
        c = apply_operations(b, [{'op': 'split_clip', 'sequence': 'main', 'id': 'a', 'value': {'frame': 8, 'right_id': 'tail'}}])[0]
        with self.assertRaises(FrameCutError):
            self.plan(c, LEFT, clip='tail', **select(first))
        tail = timeline_read(c)['sequences'][0]['lanes']['clips'][1]['mask_targets'][0]
        changed, _ = self.change(c, NUDGE, clip='tail', **select(tail))
        self.assertEqual(effects(changed), effects(c))
        self.assertEqual(changed['sequences'][0]['overlays'], b['sequences'][0]['overlays'])

    def test_bad_identity_revision_and_no_op_hiding(self):
        a, first = self.change(self.base)
        for mask in ({'revision': True}, {'revision': 0}, {'target_id': ''}, {'target_id': 'bad.id'}, {'retained': [LEFT] * 16}):
            bad = copy.deepcopy(a)
            effects(bad)[0]['mask'].update(mask)
            with self.assertRaises(FrameCutError):
                validate(bad)
        for args in (dict(action='retry', target_id=first['target_id']), dict(action='add', target_id='x'),
                     dict(target_revision=first['target_revision']), dict(**select(first), params={'amount': 0})):
            with self.assertRaises(FrameCutError):
                self.plan(a, **args)
        with self.assertRaises(FrameCutError):
            self.plan(a, LEFT, 'pixelate', params={'block': 1})
        effects(a).append(first['effect'])
        with self.assertRaisesRegex(FrameCutError, 'Duplicate'):
            validate(a)

    def test_retargeted_operation_and_return_to_old_shape_are_stale(self):
        a, first = self.change(self.base)
        b, other = self.change(a, action='add')
        ops = self.plan(b, RIGHT, **select(first, 'replace'))['operations']
        ops[0]['value']['target_id'] = other['target_id']
        with self.assertRaisesRegex(FrameCutError, 'Mask changed'):
            apply_operations(b, ops)
        c, moved = self.change(b, RIGHT, **select(first, 'replace'))
        d, back = self.change(c, LEFT, **select(moved, 'replace'))
        self.assertNotEqual(first['target_revision'], back['target_revision'])
        with self.assertRaisesRegex(FrameCutError, 'Mask changed'):
            self.plan(d, LEFT, **select(first))
        removal = {'op': 'set_effects', 'sequence': 'main', 'id': 'a', 'value': [], 'replace_masks_at': fingerprint(b)}
        with self.assertRaisesRegex(FrameCutError, 'current timeline'):
            apply_operations(d, [removal])
        removal['replace_masks_at'] = fingerprint(d)
        self.assertEqual(effects(apply_operations(d, [removal])[0]), [])

    def test_cli_round_trip_and_refusal_without_output(self):
        self.path.write_text(json.dumps(self.base))
        def cli(command, *args, status=0):
            done = subprocess.run([sys.executable, str(RUNTIME / 'framecut.py'), command, str(self.path), *args],
                                  text=True, capture_output=True)
            self.assertEqual(done.returncode, status, done.stdout + done.stderr)
            return json.loads(done.stderr if status else done.stdout)
        def plan(prefix, *args, status=0):
            return cli('plan-mask', '--sequence', 'main', '--clip', 'a', '--on', '.15,.35,.175,.3', '--effect', 'blur',
                       '--stay', '--out', prefix+'.json', '--ops-out', prefix+'-ops.json', *args, status=status)
        def apply(prefix, rev, status=0):
            return cli('apply', '--base-revision', str(rev), '--ops', str(self.root / (prefix+'-ops.json')), '--reason', 'mask', status=status)
        first = plan('a')
        apply('a', 1)
        plan('b', '--add')
        apply('b', 2)
        target = cli('timeline-read')['sequences'][0]['lanes']['clips'][0]['mask_targets'][0]
        self.assertEqual(target['target_revision'], first['target_revision'])
        args = [target['target_id'], '--target-revision', target['target_revision']]
        plan('retry', '--retry', *args)
        plan('replace', '--replace', *args)
        apply('retry', 3)
        before = self.path.read_bytes()
        self.assertEqual(apply('replace', 4, status=2)['error']['code'], 'stale_revision')
        self.assertEqual(plan('stale', '--replace', *args, status=2)['error']['code'], 'stale_revision')
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse((self.root / 'stale-ops.json').exists())

    def recording(self):
        # One textured badge disappears behind an opaque surface and returns. The second stays in view.
        frames = []
        for n in range(40):
            image = Image.new('RGB', (320, 180), (120, 120, 120))
            if not 5 <= n < 9:
                image.paste(noise(56, 54, 7, 4), (48, 63))
            image.paste(noise(56, 54, 17, 4), (216, 63))
            frames.append(image.tobytes())
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', '320x180', '-r', '30',
                        '-i', '-', '-c:v', 'libx264', '-crf', '10', '-pix_fmt', 'yuv420p', str(self.root / 'cam.mp4')],
                       input=b''.join(frames), check=True)
        self.base['assets']['cam'] = ingest(self.root, 'cam.mp4', 'cam')

    def test_short_absence_of_one_face_is_a_gap_even_while_another_stays(self):
        self.recording()
        a = {'box': LEFT, 'eyes': [.24, .5]}
        b = {'box': RIGHT, 'eyes': [.76, .5]}
        seen = [[a, b]] * 18
        seen[9] = [b]
        with patch('fc_faces.find_faces', return_value=seen):
            changed, plan = self.change(self.base, 'faces', follow=True)
        self.assertEqual(plan['people'], 2)
        self.assertEqual(plan['lost'], [{'from': .3, 'to': .33}])
        with self.assertRaisesRegex(FrameCutError, 'mask_gap'):
            render_preflight(changed, self.root, 'wide', 'unsafe', 'final')

    def test_unmasked_overlay_reusing_protected_frames_holds_delivery(self):
        self.recording()
        a, _ = self.change(self.base)
        seq = a['sequences'][0]
        pip = dict(self.clip, id='pip', rect=[0, 0, .5, .5])
        seq['overlays'] = [pip]
        warnings = compile_project(a, self.root, 'wide')['warnings']
        self.assertEqual([w['clip'] for w in warnings if w['code'] == 'mask_reuse'], ['pip'])
        receipt = {'mode': 'final', 'warnings': warnings}
        review = dict(reviewer='fixture', scope='all', observations='test', outcome='pass',
                      coverage='full', picture_watched=True, audio_heard=True)
        self.assertEqual(delivery_readiness(review, receipt)['status'], 'REVIEW_REQUIRED')
        self.assertEqual(delivery_readiness(dict(review, mask_reuse_checked=True), receipt)['status'], 'READY')
        # The source interval after the protected frames is independent, even for a freeze.
        tick = Fraction(a['assets']['cam']['probe']['time_base'])
        pip.update(source_in=int(Fraction(18, 30) / tick), freeze=True)
        self.assertFalse(any(w['code'] == 'mask_reuse' for w in compile_project(a, self.root, 'wide')['warnings']))

    def test_face_hiding_catches_a_single_frame_across_decode_batches(self):
        self.recording()
        faces = [[{'box': RIGHT if i == 7 else LEFT}] for i in range(18)]
        with patch('fc_mask.FACE_BATCH', 7), patch('fc_faces.find_faces', side_effect=[faces[:7], faces[7:14], faces[14:]]):
            changed, plan = self.change(self.base, 'faces', follow=True)
        path = self.root / plan['effect']['mask']['path']['path']
        self.assertEqual([i for i, boxes in enumerate(json.loads(path.read_text())['areas']) if boxes[0][0] > .5], [7])
        render_preflight(changed, self.root, 'wide', 'tracked', 'final')

    def test_unfreezing_does_not_extend_a_mask_from_a_single_frame(self):
        self.recording()
        self.clip.update(freeze=True, source_in=512)
        a, _ = self.change(self.base, follow=True)
        render_preflight(a, self.root, 'wide', 'held', 'final')
        a['sequences'][0]['clips'][0].pop('freeze')
        with self.assertRaises(FrameCutError):
            render_preflight(a, self.root, 'wide', 'moving', 'final')

    def test_lost_or_retimed_path_blocks_final_even_after_another_mask(self):
        self.recording()
        with patch('fc_mask.follow_box', return_value=([[LEFT]] * 18, [(5, 8)])):
            a, first = self.change(self.base, follow=True)
        b, _ = self.change(a, RIGHT, action='add')
        warnings = render_preflight(b, self.root, 'wide', 'preview')[0]['warnings']
        gaps = [w for w in warnings if w['code'] == 'mask_gap']
        self.assertEqual([(g['target_id'], g['local_frame']) for g in gaps], [(first['target_id'], 5)])
        for frame in range(4, 10):
            image = clip_frame(self.root, b['assets']['cam'], b['sequences'][0]['clips'][0], b['deliverables'][0], 30, frame, 60)
            self.assertEqual(image.convert('RGB').getbbox() is None, 5 <= frame <= 8, frame)
        for mode in ('final', 'master'):
            with self.assertRaisesRegex(FrameCutError, 'mask_gap'):
                render_preflight(b, self.root, 'wide', 'blocked', mode)
            self.assertEqual(delivery_readiness({}, {'mode': mode, 'warnings': warnings})['status'], 'BLOCKED')
        tail = apply_operations(b, [{'op': 'trim_clip', 'sequence': 'main', 'id': 'a', 'value': {'in': 9, 'out': 18}}])[0]
        render_preflight(tail, self.root, 'wide', 'tail', 'final')
        tail['sequences'][0]['clips'][0].update(duration=4, speed={'num': 2, 'den': 1})
        with self.assertRaisesRegex(FrameCutError, 'mask_gap'):
            render_preflight(tail, self.root, 'wide', 'retimed', 'final')
        with self.assertRaises(FrameCutError):
            self.plan(b, 'faces', follow=False)
        path = self.root / first['effect']['mask']['path']['path']
        path.write_text('{}')
        with self.assertRaisesRegex(FrameCutError, 'changed'):
            compile_project(b, self.root, 'wide')
        with patch('fc_mask.follow_box', return_value=([[LEFT]] * 18, [(5, 8)])):
            with self.assertRaisesRegex(FrameCutError, 'changed'):
                self.plan(self.base, follow=True)

    def test_every_encoded_frame_after_occlusion_dissolve_crop_speed_and_format_change(self):
        self.recording()
        self.seq.update(duration=31)
        tick = Fraction(self.base['assets']['cam']['probe']['time_base'])
        self.seq['clips'].append(dict(self.clip, id='b', start=13, source_in=int(Fraction(1, 3) / tick),
                                      transition=5, speed={'num': 3, 'den': 2}))
        changed = self.base
        for name in ('a', 'b'):
            changed, first = self.change(changed, LEFT, clip=name)
            changed, second = self.change(changed, RIGHT, clip=name)
            changed, _ = self.change(changed, NUDGE, clip=name, **select(first))
            changed, _ = self.change(changed, RIGHT, clip=name, params={'amount': 14}, **select(second, 'replace'))
        portrait = {'id': 'tall', 'sequence': 'main', 'width': 180, 'height': 320,
                    'framing': {name: {'crop': [.05, .05, .9, .9]} for name in ('a', 'b')}}
        for project in (self.base, changed):
            project['deliverables'].append(portrait)
        for delivery, width, height, centers in [('wide', 320, 180, (76, 244)), ('tall', 180, 320, (37, 143))]:
            for protected, project in [(False, self.base), (True, changed)]:
                folder = delivery + ('-hidden' if protected else '-control')
                render(project, self.root, delivery, folder, 'final')
                video = self.root / folder / 'video.mp4'
                raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(video), '-f', 'rawvideo', '-pix_fmt', 'gray', '-'])
                pixels = width * height
                self.assertEqual(len(raw), 31 * pixels)
                for n in range(31):
                    image = Image.frombytes('L', (width, height), raw[n*pixels:(n+1)*pixels])
                    for x in centers:
                        y = height // 2
                        fine = detail(image.crop((x-14, y-14, x+14, y+14)))
                        if protected or (x == centers[0] and 5 <= n < 9):
                            self.assertLess(fine, 2, (folder, x, n))
                        else:
                            self.assertGreater(fine, 8, (folder, x, n))


if __name__ == '__main__':
    unittest.main()
