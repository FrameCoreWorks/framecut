"""An untouched clip leaves FrameCut with the brightness and colours it came with."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RUNTIME = Path(__file__).resolve().parents[1] / 'skills/framecut/assets/framecut'
sys.path.insert(0, str(RUNTIME))
from fc_media import ffmpeg, ingest  # noqa: E402
from fc_render import render  # noqa: E402
from framecut import project_init  # noqa: E402

W, H, BARS = 320, 180, 16


def planes(path, frame=5):
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', str(path), '-vf', f"select='eq(n,{frame})'", '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt',
                          'yuv420p', '-'], capture_output=True, check=True).stdout
    size = W * H
    return raw[:size], raw[size:size + size // 4], raw[size + size // 4:]


def bars(plane, width, height):
    """The middle of each bar, averaged."""
    step = width // BARS
    return [sum(plane[y * width + x] for y in range(height // 4, height // 2) for x in range(b * step + step // 4, (b + 1) * step - step // 4))
            / ((height // 2 - height // 4) * (step - 2 * (step // 4))) for b in range(BARS)]


class TruePictureTest(unittest.TestCase):
    def test_brightness_and_colour_pass_through(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        luma, cb, cr = bytearray(), bytearray(), bytearray()
        for y in range(H):
            luma += bytes(60 + 8 * (x * BARS // W) for x in range(W))
        for y in range(H // 2):
            cb += bytes(112 + 2 * (x * BARS // (W // 2)) for x in range(W // 2))
            cr += bytes(144 - 2 * (x * BARS // (W // 2)) for x in range(W // 2))
        (root / 'bars.yuv').write_bytes((bytes(luma) + bytes(cb) + bytes(cr)) * 12)
        ffmpeg(['-f', 'rawvideo', '-pix_fmt', 'yuv420p', '-s', f'{W}x{H}', '-r', '25', '-i', str(root / 'bars.yuv'), '-c:v', 'libx264', '-qp', '0',
                '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-color_range', 'tv', str(root / 'bars.mp4')])
        project = project_init(root / 'project.json', 'film')
        project['assets']['a'] = ingest(root, 'bars.mp4', 'a')
        project['sequences'] = [{'id': 'main', 'fps': {'num': 25, 'den': 1}, 'duration': 12, 'clips': [{'id': 'c', 'asset': 'a', 'start': 0, 'duration': 12, 'source_in': 0}]}]
        project['deliverables'] = [{'id': 'd', 'sequence': 'main', 'width': W, 'height': H}]
        render(project, root, 'd', 'out')
        tags = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v', '-show_entries', 'stream=color_primaries,color_transfer,color_space',
                               '-of', 'default=nk=1:nw=1', str(root / 'out/video.mp4')], capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(tags, ['bt709'] * 3)
        for name, (before, after), size in zip(('brightness', 'blue', 'red'), zip(planes(root / 'bars.mp4'), planes(root / 'out/video.mp4')),
                                               ((W, H), (W // 2, H // 2), (W // 2, H // 2))):
            with self.subTest(name):
                moved = [b - a for a, b in zip(bars(before, *size), bars(after, *size))]
                self.assertLess(abs(sum(moved) / BARS), .5, moved)
                self.assertLess(max(map(abs, moved)), 1.2, moved)


if __name__ == '__main__':
    unittest.main()
