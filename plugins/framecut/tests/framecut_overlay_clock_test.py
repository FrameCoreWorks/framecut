"""Decoded source IDs must occupy exactly the requested half-open frame interval."""
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'))
from fc_media import ffmpeg
from fc_render import Cache, lay, lay_many


class OverlayClock(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.size = {'width': 64, 'height': 32}
        self.marker = self.root / 'marker.mov'

    def source(self, fps):
        # A prepared alpha stage, deliberately longer than the event. Every frame has a different grey.
        ffmpeg(['-y', '-f', 'lavfi', '-i', f'color=black:s=64x32:r={fps},geq=lum=60+N:cb=128:cr=128',
                '-frames:v', '125', '-c:v', 'qtrle', '-pix_fmt', 'argb', str(self.marker)])
        self.seq = {'fps': {'num': fps.numerator, 'den': fps.denominator}, 'duration': 120}
        return self.grey(['-i', str(self.marker)])

    def grey(self, args):
        raw = subprocess.check_output(['ffmpeg', '-v', 'error', *args, '-pix_fmt', 'gray', '-fps_mode', 'passthrough', '-f', 'rawvideo', '-'])
        return list(raw[::64 * 32])

    def test_starts_ends_and_chunk_origins(self):
        for rate in (25, 50, 60, '30000/1001', '60000/1001'):
            fps = Fraction(rate)
            ids = self.source(fps)
            self.assertEqual(len(set(ids)), 125)
            for start, length, origin in ((0, 1, 0), (1, 118, 0), (2, 1, 0), (59, 2, 0), (60, 60, 0), (1, 98, 57)):
                with self.subTest(rate=rate, start=start, length=length, origin=origin):
                    event = {'start': start, 'duration': length, 'rect': [0, 0, 1, 1]}
                    args = ['-f', 'lavfi', '-i', f'color=black:s=64x32:r={fps},format=rgba']
                    graph = []
                    last = lay([(event, self.marker)], 1, args, graph, '0:v', self.seq, self.size, origin)
                    got = self.grey([*args, '-filter_complex', ';'.join(graph), '-map', f'[{last}]', '-frames:v', str(120-origin)])
                    expected = [0] * 120
                    expected[start:start+length] = ids[:length]
                    self.assertEqual(got, expected[origin:])

    def test_overlays_on_both_sides_of_batch_joins(self):
        self.source(Fraction(60))
        base = self.root / 'base.mp4'
        ffmpeg(['-f', 'lavfi', '-i', 'color=black:s=64x32:r=60:d=2', '-c:v', 'libx264', str(base)])
        layers = [({'start': 1, 'duration': 118, 'rect': [0, 0, 1, 1]}, self.marker)]
        layers += [({'start': 3*i, 'duration': 1, 'rect': [0, 0, 1, 1]}, self.marker) for i in range(1, 34)]
        film = lay_many(base, layers, self.seq, self.size, Cache(self.root, 'batch', {}, 120))
        values = self.grey(['-i', str(film)])
        self.assertEqual(len(values), 120)
        self.assertEqual([i for i, grey in enumerate(values) if grey < 20], [0, 119])
        for join in (48, 96):
            self.assertLess(values[join], values[join - 1] - 30)
            self.assertAlmostEqual(values[join + 1], values[join - 1], delta=6)


if __name__ == '__main__':
    unittest.main()
