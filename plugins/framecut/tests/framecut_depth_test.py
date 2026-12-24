"""10-bit footage keeps its smooth tones: the step to 8 bits is spread over a fine pattern instead of drawing bands."""
import subprocess
import sys
import tempfile
import unittest
from array import array
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent / 'skills/framecut/assets/framecut'
sys.path[:0] = [str(ENGINE), str(HERE)]
from fc_media import probe  # noqa: E402
from fc_picture import decode_command  # noqa: E402

W, H, FPS = 256, 64, Fraction(25)


class Depth(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name).resolve()

    def source(self, bits):
        """A slow ramp: one 8-bit step takes 16 columns, a 10-bit step four."""
        shift = 10 - bits
        row = [(400 + x // 4) >> shift for x in range(W)]
        code = 'H' if bits > 8 else 'B'
        frame = array(code, row * H).tobytes() + array(code, [512 >> shift] * (W * H // 2)).tobytes()
        path = self.root / f'ramp{bits}.mkv'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'yuv420p10le' if bits > 8 else 'yuv420p', '-s', f'{W}x{H}', '-r', '25', '-i', '-',
                        '-c:v', 'ffv1', '-colorspace', 'bt709', '-color_range', 'tv', str(path)], input=frame * 6, check=True)
        return {'path': path.name, 'kind': 'video', 'probe': probe(path), 'id': 'a'}

    def frames(self, asset, **more):
        event = {'id': 'c', 'asset': 'a', 'start': 0, 'duration': 6, 'source_in': asset['probe']['start_pts'], 'speed': {'num': 1, 'den': 1}, 'keyframes': {}}
        raw = subprocess.run(decode_command(self.root, asset, event, FPS, **more), capture_output=True, check=True).stdout
        return [raw[i:i + W * H * 4] for i in range(0, len(raw), W * H * 4)]

    def test_a_10_bit_ramp_keeps_the_tones_between_two_levels(self):
        asset = self.source(10)
        frames = self.frames(asset)
        self.assertEqual(len(frames), 6)
        for left in range(0, W, 8):
            seen = [frames[2][(y * W + x) * 4] for y in range(H) for x in range(left, left + 8)]
            meant = [(400 + x // 4 - 64) / 876 * 255 for x in range(left, left + 8)]
            self.assertAlmostEqual(sum(seen) / len(seen), sum(meant) / 8, delta=.12)
        self.assertEqual(frames[0], frames[5])      # the pattern stands still, so it neither flickers nor costs data
        self.assertEqual(self.frames(asset, span=(3, 2)), frames[3:5])

    def test_8_bit_footage_is_left_as_it_is(self):
        first = self.frames(self.source(8))[0]
        self.assertEqual(first, first[:W * 4] * H)


if __name__ == '__main__':
    unittest.main()
