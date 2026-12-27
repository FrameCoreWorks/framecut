"""Seeking into a long source gives exactly the frames that decoding it from the start gives."""
import hashlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/framecut/assets/framecut"))
import fc_picture  # noqa: E402
from fc_media import ingest  # noqa: E402

SOURCES = {"long-gop.mp4": ["-g", "250", "-bf", "3"], "late-start.mp4": ["-output_ts_offset", "2"], "stream.ts": ["-g", "300", "-output_ts_offset", "37.5"],
           "variable.mkv": ["-vf", "select='not(eq(mod(n,7),3))'", "-fps_mode", "vfr"]}
EVENTS = [{}, {"speed": {"num": 2, "den": 1}}, {"freeze": True}, {"speed_curve": [{"frame": 0, "speed": {"num": 1, "den": 2}}, {"frame": 20, "speed": {"num": 3, "den": 1}}]}]


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is missing")
class Seek(unittest.TestCase):
    def test_review_frames_and_sections_keep_the_whole_clips_clock_at_rounding_ties(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=25:d=9",
                            "-video_track_timescale", "12800", "-c:v", "libx264", str(root / "moving.mp4")], check=True)
            asset = ingest(root, "moving.mp4", "cam")
            # 50 ms into a 25 Hz source on a 30 Hz timeline. Some pictures land exactly halfway between frames.
            event = {"id": "c", "duration": 240, "source_in": 640}
            def decode(span=None):
                command = fc_picture.decode_command(root, asset, event, Fraction(30), span=span)
                return subprocess.run(command, check=True, capture_output=True).stdout
            whole = decode()
            size = 160 * 90 * 4
            self.assertEqual(len(whole), 240 * size)
            for first, count in ((4, 1), (10, 24), (154, 24), (239, 1)):
                self.assertTrue(decode((first, count)) == whole[first*size:(first+count)*size], (first, count))

    def test_one_tick_per_frame_with_a_nonzero_cut(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            # Each lossless grey picture carries its source frame number in every pixel.
            pictures = b"".join(bytes([n]) * (64 * 36 * 3) for n in range(240))
            for fps in (Fraction(25), Fraction(30000, 1001)):
                name = f"clock-{fps.numerator}.avi"
                subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "64x36",
                                "-r", str(fps), "-i", "-", "-c:v", "ffv1", "-pix_fmt", "bgr0", str(root / name)],
                               input=pictures, check=True)
                asset = ingest(root, name, "cam")
                self.assertEqual(Fraction(asset["probe"]["time_base"]), 1 / fps)
                for step in (1, 2):
                    event = {"id": "c", "duration": 63, "source_in": 105, "speed": {"num": step, "den": 1}}
                    for start, count in ((0, 63), (31, 12), (62, 1)):
                        command = fc_picture.decode_command(root, asset, event, fps, span=(start, count))
                        raw = subprocess.run(command, check=True, capture_output=True).stdout
                        self.assertEqual(len(raw), count * 64 * 36 * 4)
                        self.assertEqual(list(raw[::64 * 36 * 4]), [105 + n * step for n in range(start, start + count)])

    def test_same_frames_as_from_the_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, sought = Path(tmp).resolve(), 0
            for name, options in SOURCES.items():
                subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30000/1001:d=20", *options, "-c:v", "libx264", "-pix_fmt", "yuv420p", str(root / name)], check=True)
                asset = ingest(root, name, "cam", "own", "test")
                for second, event in zip(("5.01", "9.3", "12.777", "14"), EVENTS):
                    event = {"id": "c", "duration": 20, "source_in": asset["probe"]["start_pts"] + int(Fraction(second) / Fraction(asset["probe"]["time_base"])), **event}
                    frames = []
                    for after in (10**6, 5):
                        with mock.patch.object(fc_picture, "SEEK_AFTER", after):
                            command = fc_picture.decode_command(root, asset, event, Fraction(25))
                        sought += "-ss" in command
                        frames.append(hashlib.md5(subprocess.run(command, capture_output=True, check=True).stdout).hexdigest())
                    self.assertEqual(frames[0], frames[1], (name, second))
            self.assertEqual(sought, 12)        # all but the transport stream


if __name__ == "__main__":
    unittest.main()
