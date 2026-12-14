"""qa-frames in bounded memory: boards split to a memory limit, density thinned only with a report, peak memory recorded."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from fc_core import FrameCutError, apply_operations, commit_revision  # noqa: E402
from fc_media import ffmpeg, ingest  # noqa: E402
from fc_qa import MAX_FRAMES, frame_plan, memory_plan, qa_frames  # noqa: E402
from fc_render import render  # noqa: E402
from framecut import project_init  # noqa: E402


def sequence(clips, frames_each):
    return {'id': 'main', 'fps': {'num': 25, 'den': 1}, 'duration': clips * frames_each,
            'clips': [{'id': f'c{n}', 'asset': 'a', 'start': n * frames_each, 'duration': frames_each} for n in range(clips)]}


class MemoryPlan(unittest.TestCase):
    def test_limit_below_the_decoding_need_is_refused_with_the_need(self):
        with self.assertRaises(FrameCutError) as e:
            memory_plan(3840, 2160, 64)
        self.assertEqual(e.exception.code, 'resource_limit')
        self.assertIn('MB', str(e.exception))

    def test_a_smaller_limit_gives_smaller_board_parts(self):
        small, large = memory_plan(1080, 1920, 120), memory_plan(1080, 1920, 1024)
        self.assertLess(small['panels_per_board'], large['panels_per_board'])
        self.assertLessEqual(large['panels_per_board'], 120)
        self.assertLessEqual(small['estimated_peak_mb'], 120)
        self.assertEqual(small['limit_source'], 'explicit')

    def test_default_limit_follows_available_memory(self):
        plan = memory_plan(1080, 1920)
        self.assertEqual(plan['limit_source'], 'available memory')
        self.assertLessEqual(plan['memory_limit_mb'], 1024)


class Density(unittest.TestCase):
    def test_a_long_film_is_thinned_with_a_report_instead_of_refused(self):
        seq = sequence(400, 250)  # 400 cuts, 66 minutes: more than MAX_FRAMES at the default density
        with self.assertRaises(FrameCutError):
            frame_plan(seq)
        plan = frame_plan(seq, fit=True)
        self.assertLessEqual(len(plan['frames']), MAX_FRAMES)
        self.assertTrue(plan['density']['reduced'])
        self.assertEqual(plan['density']['requested'], {'every_seconds': 0.5, 'step_frames': 1})
        self.assertGreater(plan['density']['actual']['step_frames'], 1)

    def test_a_short_film_keeps_the_asked_density(self):
        plan = frame_plan(sequence(3, 50), fit=True)
        self.assertFalse(plan['density']['reduced'])
        self.assertIsNone(plan['density']['reason'])


class BoundedRun(unittest.TestCase):
    def test_boards_split_into_parts_and_every_frame_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ffmpeg(['-f', 'lavfi', '-i', 'testsrc2=s=160x90:r=25:d=10', '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=10',
                    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(root / 'src.mp4')])
            p = project_init(root / 'project.json', 'qa')
            p['assets']['a'] = ingest(root, 'src.mp4', 'a')
            p = apply_operations(p, [{'op': 'add_sequence', 'value': sequence(2, 125)},
                                     {'op': 'set_deliverables', 'value': [{'id': 'wide', 'sequence': 'main', 'width': 160, 'height': 90}]}])[0]
            p = commit_revision(root / 'project.json', p, 1, 'assembly')
            render(p, root, 'wide', 'r1', max_disk_mb=128)
            result = qa_frames(p, root, 'r1', 'qa', every=0.25, max_memory_mb=50)
            manifest = json.loads((root / 'qa/qa-frames.json').read_text())
            self.assertEqual(manifest['resources']['panels_per_board'], 12)
            self.assertGreater(len(manifest['grid']['sheets']), 3)  # 41 grid frames in parts of 12
            self.assertTrue(all((root / 'qa' / s).is_file() for s in manifest['grid']['sheets']))
            self.assertEqual(len(list((root / 'qa/frames').glob('*.jpg'))), manifest['frame_count'])
            self.assertGreater(manifest['resources']['measured_peak_child_mb'], 0)
            self.assertFalse(manifest['density']['reduced'])
            self.assertEqual(result['warnings'], [])
            self.assertEqual(sorted(json.loads((root / 'qa/boards/grid-01.json').read_text())['panels'][0]), ['action', 'id', 'image', 'time'])


if __name__ == '__main__':
    unittest.main()
