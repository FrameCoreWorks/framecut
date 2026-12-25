"""Adaptive render budget: a time estimate per step, a stall watchdog, and long renders started as background jobs."""
import contextlib
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
import fc_render  # noqa: E402
import framecut  # noqa: E402
from fc_core import FrameCutError, apply_operations, commit_revision  # noqa: E402
from fc_media import ffmpeg, ingest, run  # noqa: E402
from fc_render import estimate_render_time  # noqa: E402


def film(clips, frames_each, fps=25):
    return {'id': 'main', 'fps': {'num': fps, 'den': 1}, 'duration': clips * frames_each,
            'clips': [{'id': f'c{n}', 'asset': 'a', 'start': n * frames_each, 'duration': frames_each} for n in range(clips)]}


class Estimate(unittest.TestCase):
    assets = {'a': {'probe': {'width': 1080, 'height': 1920}}}
    reel = {'id': 'v', 'width': 1080, 'height': 1920}

    def test_review_stills_keep_the_ending_and_both_sides_of_sampled_cuts(self):
        self.assertEqual(fc_render.review_stills(film(2, 10)), [0, 5, 9, 10, 15, 19])
        self.assertEqual(fc_render.review_stills(film(80, 1)), list(range(80)))
        seq = film(100, 30)
        seq['texts'] = [{'id': 'credits', 'start': 2990, 'duration': 10}]
        frames = fc_render.review_stills(seq)
        self.assertLessEqual(len(frames), 100)
        self.assertEqual(frames, sorted(set(frames)))
        self.assertTrue({0, 2989, 2990, 2999} <= set(frames))
        self.assertTrue(any(1400 < n < 1600 for n in frames))
        for n in frames:
            if n and n % 30 == 0:
                self.assertIn(n - 1, frames)

    def test_short_reel_stays_in_the_foreground_with_the_floor_budget(self):
        e = estimate_render_time(film(5, 75), self.reel, 'final', self.assets)  # 15 s
        self.assertFalse(e['background_job_recommended'])
        self.assertEqual(e['step_timeout_seconds'], fc_render.MIN_STEP_SECONDS)

    def test_long_final_goes_to_a_job_with_a_budget_above_the_old_default(self):
        e = estimate_render_time(film(17, 231), self.reel, 'final', self.assets)  # about 2:37, 17 shots, as in production
        self.assertTrue(e['background_job_recommended'])
        self.assertGreater(e['step_timeout_seconds'], 600)
        self.assertLessEqual(e['step_timeout_seconds'], fc_render.MAX_STEP_SECONDS)
        self.assertEqual(e['longest_step'], 'encode')
        preview = estimate_render_time(film(17, 231), self.reel, 'preview', self.assets)
        self.assertLess(preview['typical_seconds'], e['typical_seconds'])

    def test_budget_grows_with_resolution_and_is_capped(self):
        small = estimate_render_time(film(1, 25 * 600), {'id': 'v', 'width': 640, 'height': 360}, 'final', {'a': {'probe': {'width': 640, 'height': 360}}})
        huge = estimate_render_time(film(1, 25 * 3600), {'id': 'v', 'width': 3840, 'height': 2160}, 'final', {'a': {'probe': {'width': 3840, 'height': 2160}}})
        self.assertLess(small['step_timeout_seconds'], huge['step_timeout_seconds'])
        self.assertEqual(huge['step_timeout_seconds'], fc_render.MAX_STEP_SECONDS)


class Watchdog(unittest.TestCase):
    def test_a_child_without_progress_is_stopped_as_stalled_before_its_budget(self):
        with tempfile.NamedTemporaryFile(suffix='.txt') as progress:
            began = time.monotonic()
            with self.assertRaises(FrameCutError) as e:
                run([sys.executable, '-c', 'import time; time.sleep(30)'], 60, progress=progress.name, stall=1)
            self.assertEqual(e.exception.code, 'stalled')
            self.assertLess(time.monotonic() - began, 10)

    def test_a_progressing_child_is_not_stalled(self):
        with tempfile.TemporaryDirectory() as tmp:
            progress = Path(tmp) / 'progress.txt'
            script = (f"import time\nf=open({str(progress)!r},'a')\nfor n in range(12):\n"
                      "    f.write(f'frame={n}\\nprogress=continue\\n'); f.flush(); time.sleep(.25)\n")
            run([sys.executable, '-c', script], 60, progress=str(progress), stall=1)

    def test_budget_message_points_to_a_background_job(self):
        with self.assertRaises(FrameCutError) as e:
            run([sys.executable, '-c', 'import time; time.sleep(5)'], .3)
        self.assertEqual(e.exception.code, 'resource_limit')
        self.assertIn('job', str(e.exception))

    def test_ffmpeg_reports_progress_and_finishes(self):
        ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=64x64:r=25:d=2', '-f', 'null', '-'], 60, stall=2)


class LongRenderJob(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=25:d=2', '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=2',
                '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(self.root / 'src.mp4')])
        p = framecut.project_init(self.root / 'project.json', 'job')
        p['assets']['a'] = ingest(self.root, 'src.mp4', 'a')
        p = apply_operations(p, [{'op': 'add_sequence', 'value': film(2, 25)},
                                 {'op': 'set_deliverables', 'value': [{'id': 'wide', 'sequence': 'main', 'width': 160, 'height': 90}]}])[0]
        self.p = commit_revision(self.root / 'project.json', p, 1, 'assembly')

    def tearDown(self):
        fc_render.JOB_THRESHOLD_SECONDS = 300
        self.tmp.cleanup()

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = framecut.main([argv[0], str(self.root / 'project.json'), *argv[1:]])
        return code, json.loads(out.getvalue() or err.getvalue())

    def test_estimate_only_renders_nothing(self):
        code, result = self.cli('render', '--deliverable', 'wide', '--out', 'r1', '--estimate')
        self.assertEqual((code, result['status']), (0, 'estimate'))
        self.assertFalse((self.root / 'r1').exists())

    def test_long_estimate_starts_a_job_that_completes_with_timing_in_the_receipt(self):
        fc_render.JOB_THRESHOLD_SECONDS = 0
        code, result = self.cli('render', '--deliverable', 'wide', '--out', 'r1')
        self.assertEqual((code, result['status']), (0, 'job_started'))
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            _, state = self.cli('job-status', '--job', result['job'])
            if state['status'] not in ('queued', 'running'):
                break
            time.sleep(.5)
        self.assertEqual(state['status'], 'completed', state.get('error'))
        receipt = json.loads((self.root / 'r1/receipt.json').read_text())
        self.assertEqual(receipt['timing']['timeout_source'], 'estimate')
        self.assertIn('picture', receipt['timing']['stages'])
        self.assertTrue(sorted(p.name for p in (self.root / 'r1/review').glob('frame-*.jpg')))

    def test_a_final_without_authorization_is_refused_before_any_job(self):
        fc_render.JOB_THRESHOLD_SECONDS = 0
        code, result = self.cli('render', '--deliverable', 'wide', '--out', 'r1', '--mode', 'final')
        self.assertEqual((code, result['error']['code']), (2, 'authorization_missing'))
        self.assertFalse((self.root / '.framecut/job/jobs').exists())

    def test_foreground_and_explicit_timeout_are_kept(self):
        fc_render.JOB_THRESHOLD_SECONDS = 0
        code, result = self.cli('render', '--deliverable', 'wide', '--out', 'r1', '--foreground', '--timeout', '900')
        self.assertEqual((code, result['status']), (0, 'render_complete'))
        self.assertEqual((result['timing']['timeout_source'], result['timing']['step_timeout_seconds']), ('explicit', 900))
        stills = sorted(p.name for p in (self.root / 'r1/review').glob('frame-*.jpg'))
        self.assertEqual(stills[0], 'frame-00000000.jpg')
        self.assertIn('frame-00000025.jpg', stills)  # both sides of the cut at frame 25


if __name__ == '__main__':
    unittest.main()
